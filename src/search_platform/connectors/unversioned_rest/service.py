"""Convergence engine for unordered trigger-only webhooks and REST reconciliation."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from search_platform.connectors.unversioned_rest.clients import Platform, RemoteError, Source
from search_platform.connectors.unversioned_rest.models import SourceItem, Webhook
from search_platform.connectors.unversioned_rest.store import Store, Work

REFRESH = {"REVISION_CONFLICT", "INCARNATION_CONFLICT", "SNAPSHOT_FENCE_CONFLICT"}


class IncompleteEnumeration(Exception):
    pass


def manifest_digest(items: list[dict[str, Any]]) -> str:
    normalized = sorted(items, key=lambda item: str(item["item_id"]))
    encoded = json.dumps(
        normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


class Connector:
    def __init__(
        self,
        tenant_id: str,
        source_id: str,
        source: Source,
        platform: Platform,
        store: Store,
    ) -> None:
        self.tenant_id = tenant_id
        self.source_id = source_id
        self.source = source
        self.platform = platform
        self.store = store

    def receive(self, webhook: Webhook) -> bool:
        return self.store.enqueue(self.tenant_id, webhook)

    def run_once(self, checkpoint: Callable[[str, Work], None] | None = None) -> str | None:
        work = self.store.claim(self.tenant_id)
        if work is None:
            return None
        try:
            if checkpoint:
                checkpoint("claimed", work)
            self.converge(work.item_id, work.event_id, checkpoint, work)
            if checkpoint:
                checkpoint("before_complete", work)
            if not self.store.complete(work):
                raise RemoteError(409, "LEASE_LOST", retryable=True)
            return "complete"
        except RemoteError as exc:
            self.store.fail(work, exc.code, exc.retryable or exc.code in REFRESH)
            return "retry" if exc.retryable or exc.code in REFRESH else "quarantined"
        except Exception as exc:
            self.store.fail(work, type(exc).__name__.upper(), True)
            return "retry"

    def converge(
        self,
        item_id: str,
        work_id: str,
        checkpoint: Callable[[str, Work], None] | None = None,
        work: Work | None = None,
    ) -> None:
        for refresh in range(8):
            source_item = self.source.get_item(item_id)
            if checkpoint and work:
                checkpoint("source_read", work)
            canonical = self.platform.entity(item_id)
            operation = self._desired(source_item, canonical)
            if operation is None:
                return
            payload = self._mutation(item_id, work_id, refresh, source_item, canonical, operation)
            if checkpoint and work:
                checkpoint("before_mutation", work)
            try:
                self.platform.mutate(payload)
            except RemoteError as exc:
                if exc.code in REFRESH:
                    continue
                raise
        raise RemoteError(409, "REFRESH_LIMIT_EXCEEDED")

    @staticmethod
    def _desired(source: SourceItem | None, canonical: dict[str, Any] | None) -> str | None:
        if source is None:
            return None if canonical is None or canonical["lifecycle"] == "tombstoned" else "delete"
        if canonical is None:
            return "create"
        if canonical["lifecycle"] == "tombstoned":
            return "recreate"
        current = canonical["domains"][0]["payload"]
        if current != {"title": source.title}:
            return "replace"
        if source.active and canonical["lifecycle"] != "active":
            return "set_visible"
        if not source.active and canonical["lifecycle"] == "active":
            return "set_hidden"
        return None

    def _mutation(
        self,
        item_id: str,
        work_id: str,
        refresh: int,
        source: SourceItem | None,
        canonical: dict[str, Any] | None,
        operation: str,
    ) -> dict[str, Any]:
        fence = self.platform.checkpoint() if canonical is None else canonical["scope"]
        head = 0 if canonical is None else canonical["head_revision"]
        domain = 0 if canonical is None else canonical["domains"][0]["revision"]
        identity = json.dumps(
            [
                self.tenant_id,
                work_id,
                refresh,
                operation,
                source.model_dump() if source else None,
                head,
            ],
            sort_keys=True,
        )
        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "event_id": "connector-" + str(uuid5(NAMESPACE_URL, identity)),
            "source_id": self.source_id,
            "entity": {"type": "item", "id": item_id},
            "domain": "lifecycle" if operation.startswith("set_") else "metadata",
            "operation": "set_visibility" if operation.startswith("set_") else operation,
            "authority_generation": fence["authority_generation"],
            "scope_epoch": fence["scope_epoch"],
            "ordering": {
                "mode": "platform_cas",
                "expected_head_revision": head,
                "expected_domain_revision": domain,
            },
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "trace": {"connector_run_id": work_id},
        }
        if canonical is not None:
            payload["incarnation"] = canonical["entity"]["incarnation"]
        if operation in {"create", "replace", "recreate"}:
            assert source is not None
            payload["payload"] = {"title": source.title}
        elif operation.startswith("set_"):
            payload["payload"] = {"active": operation == "set_visible"}
        return payload

    def reconcile(
        self,
        snapshot_id: str,
        *,
        chunk_size: int = 100,
        upload_order: list[int] | None = None,
        checkpoint: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        fence = self.platform.checkpoint()
        enumeration = self.source.enumerate_items()
        if not enumeration.complete:
            raise IncompleteEnumeration()
        items = [
            {"item_id": item.item_id, "payload": {"title": item.title}}
            for item in enumeration.items
        ]
        self.platform.create_snapshot(
            {
                "schema_version": "1.0",
                "snapshot_id": snapshot_id,
                "scope_id": "items",
                "authority_generation": fence["authority_generation"],
                "scope_epoch": fence["scope_epoch"],
                "expected_mutation_revision": fence["mutation_revision"],
            }
        )
        chunks = [items[index : index + chunk_size] for index in range(0, len(items), chunk_size)]
        order = list(range(len(chunks))) if upload_order is None else upload_order
        for number in order:
            self.platform.put_chunk(snapshot_id, number, {"items": chunks[number]})
            if checkpoint:
                checkpoint(f"chunk:{number}")
        self.platform.complete_snapshot(
            snapshot_id,
            {
                "expected_chunk_count": len(chunks),
                "expected_item_count": len(items),
                "manifest_hash": manifest_digest(items),
            },
        )
        if checkpoint:
            checkpoint("completed")
        return self.platform.apply_snapshot(snapshot_id)

    def finish_reconcile(self, snapshot_id: str) -> dict[str, Any]:
        status = self.platform.snapshot_apply(snapshot_id)
        if status["status"] != "applied":
            return status
        enumeration = self.source.enumerate_items()
        if not enumeration.complete:
            raise IncompleteEnumeration()
        for item in enumeration.items:
            self.converge(item.item_id, f"{snapshot_id}:lifecycle:{item.item_id}")
        return status
