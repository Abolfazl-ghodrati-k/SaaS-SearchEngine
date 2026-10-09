"""Full-shape NDJSON export and authoritative REST/webhook transports."""

import hashlib
import hmac
import json
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx
from pydantic import TypeAdapter, ValidationError

from search_platform.contracts.catalog import REFERENCES, OpaqueId
from search_platform.indexing.document import canonical_json


class ConnectorFailure(Exception):
    pass


class PlatformConflict(ConnectorFailure):
    def __init__(self, code: str) -> None:
        super().__init__("PLATFORM_409:" + code)
        self.code = code


def _open_state(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=10)
    deadline = time.monotonic() + 10
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ConnectorFailure("CONNECTOR_STATE_BUSY")
            connection.execute(f"PRAGMA busy_timeout={max(1, int(remaining * 1000))}")
            try:
                mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
            except sqlite3.OperationalError as exc:
                code = getattr(exc, "sqlite_errorcode", None)
                remaining = deadline - time.monotonic()
                if code is None or code & 255 != sqlite3.SQLITE_BUSY:
                    raise
                if remaining <= 0:
                    raise ConnectorFailure("CONNECTOR_STATE_BUSY") from exc
                # Concurrent first opens can fail the journal-mode lock upgrade
                # immediately, despite SQLite's configured busy timeout.
                time.sleep(min(0.01, remaining))
            else:
                if mode != ("wal",):
                    raise ConnectorFailure("CONNECTOR_STATE_WAL_REQUIRED")
                break
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA synchronous=FULL")
        return connection
    except BaseException:
        connection.close()
        raise


class PlatformClient:
    def __init__(self, client: httpx.Client, source: str, token: str) -> None:
        self.client, self.source, self.token = client, source, token
        self.client.timeout = httpx.Timeout(10)

    def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self.client.request(
            method, path, headers={"Authorization": "Bearer " + self.token}, **kwargs
        )
        if response.status_code == 409:
            try:
                code = response.json()["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = "CONFLICT"
            raise PlatformConflict(str(code))
        if response.status_code >= 400:
            raise ConnectorFailure("PLATFORM_" + str(response.status_code))
        value = response.json()
        if not isinstance(value, dict):
            raise ConnectorFailure("PLATFORM_RESPONSE_INVALID")
        return value

    def binding(self) -> str:
        scope = self.request("GET", "/v1/canonical/owned-item-scope")
        if scope["source_id"] != self.source:
            raise ConnectorFailure("CONNECTOR_ROUTING_CONFLICT")
        return hashlib.sha256(
            canonical_json(
                {
                    "tenant": scope["tenant_id"],
                    "source": scope["source_id"],
                    "endpoint": str(self.client.base_url),
                }
            ).encode()
        ).hexdigest()

    def lookup(self, kind: str, entity: str) -> dict[str, Any] | None:
        path = (
            f"/v1/canonical/entities/item/{quote(entity, safe='')}"
            if kind == "item"
            else f"/v1/catalog/{kind}/{quote(entity, safe='')}"
        )
        response = self.client.get(path, headers={"Authorization": "Bearer " + self.token})
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise ConnectorFailure("PLATFORM_READ_FAILED")
        value = response.json()
        if not isinstance(value, dict):
            raise ConnectorFailure("PLATFORM_RESPONSE_INVALID")
        if kind == "item":
            return {
                "incarnation": value["entity"]["incarnation"],
                "head_revision": value["head_revision"],
                "domain_revision": value["domains"][0]["revision"],
                "lifecycle": value["lifecycle"],
            }
        return value

    def map_record(self, value: dict[str, Any], event: str) -> tuple[str, dict[str, Any]]:
        if (
            not isinstance(value, dict)
            or set(value) - {"entity_type", "entity_id", "payload", "deleted"}
            or value.get("entity_type")
            not in {"item", "brand", "model", "taxonomy", "category", "group", "offer", "inventory"}
            or type(value.get("deleted", False)) is not bool
        ):
            raise ConnectorFailure("RECORD_INVALID")
        try:
            entity = TypeAdapter(OpaqueId).validate_python(value["entity_id"])
        except (KeyError, ValidationError) as exc:
            raise ConnectorFailure("RECORD_INVALID") from exc
        kind = value["entity_type"]
        current = self.lookup(kind, entity)
        scope = self.request("GET", "/v1/canonical/owned-item-scope")
        deleting = value.get("deleted", False)
        if deleting and current is None:
            raise ConnectorFailure("DELETION_IDENTITY_MISSING")
        operation = (
            "delete"
            if deleting
            else "create"
            if current is None
            else "recreate"
            if current["lifecycle"] == "tombstoned"
            else "replace"
        )
        payload = value.get("payload")
        if not deleting and not isinstance(payload, dict):
            raise ConnectorFailure("RECORD_PAYLOAD_INVALID")
        if payload is not None and kind != "item":
            payload = {**payload, "type": kind}
            for key, target_kind in REFERENCES.get(kind, {}).items():
                ref = payload.get(key)
                if ref is not None:
                    target = self.lookup(target_kind, ref["id"])
                    if target is None:
                        raise ConnectorFailure("REFERENCE_MISSING")
                    payload[key] = {"id": ref["id"], "incarnation": target["incarnation"]}
        if kind == "item" and payload is not None and payload.get("catalog"):
            payload = json.loads(canonical_json(payload))
            for key in ("brand", "model", "group", "categories"):
                refs = payload["catalog"].get(key)
                if refs is None:
                    continue
                values = refs if isinstance(refs, list) else [refs]
                for ref in values:
                    target = self.lookup("category" if key == "categories" else key, ref["id"])
                    if target is None:
                        raise ConnectorFailure("REFERENCE_MISSING")
                    ref["incarnation"] = target["incarnation"]
        common = {
            "event_id": event,
            "source_id": self.source,
            "operation": operation,
            "authority_generation": scope["authority_generation"],
            "scope_epoch": scope["scope_epoch"],
        }
        if current is not None:
            common["incarnation"] = current["incarnation"]
        if kind == "item":
            request = {
                **common,
                "schema_version": "1.0",
                "entity": {"type": "item", "id": entity},
                "domain": "metadata",
                "ordering": {
                    "mode": "platform_cas",
                    "expected_head_revision": current["head_revision"] if current else 0,
                    "expected_domain_revision": current["domain_revision"] if current else 0,
                },
                "observed_at": datetime.now(timezone.utc).isoformat(),
            }
            if not deleting:
                request["payload"] = payload
            return "/v1/canonical/mutations", request
        request = {
            **common,
            "entity_type": kind,
            "entity_id": entity,
            "expected_head_revision": current["head_revision"] if current else 0,
        }
        if not deleting:
            request["payload"] = payload
        return "/v1/catalog/mutations", request


class ExportConnector:
    def __init__(self, platform: PlatformClient) -> None:
        self.platform = platform

    def import_ndjson(
        self, path: Path, run_id: str, *, checkpoint: Callable[[str], None] | None = None
    ) -> int:
        state = _open_state(path.with_name(path.name + ".search-platform.sqlite"))
        try:
            state.execute(
                "CREATE TABLE IF NOT EXISTS export_job(run TEXT,offset INTEGER,request TEXT NOT NULL,endpoint TEXT NOT NULL,done INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(run,offset))"
            )
            state.commit()
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while block := stream.read(65536):
                    digest.update(block)
            state.execute(
                "CREATE TABLE IF NOT EXISTS export_manifest(run TEXT PRIMARY KEY,digest TEXT NOT NULL,binding TEXT NOT NULL)"
            )
            binding = self.platform.binding()
            manifest = state.execute(
                "SELECT digest,binding FROM export_manifest WHERE run=?", (run_id,)
            ).fetchone()
            if manifest is not None and manifest != (digest.hexdigest(), binding):
                raise ConnectorFailure("EXPORT_MANIFEST_CONFLICT")
            with state:
                state.execute(
                    "INSERT OR IGNORE INTO export_manifest VALUES(?,?,?)",
                    (run_id, digest.hexdigest(), binding),
                )
            count = 0
            with path.open(encoding="utf-8") as source:
                while line := source.readline(1048578):
                    if len(line.encode()) > 1048576:
                        raise ConnectorFailure("EXPORT_RECORD_LIMIT")
                    old = state.execute(
                        "SELECT request,endpoint,done FROM export_job WHERE run=? AND offset=?",
                        (run_id, count),
                    ).fetchone()
                    if old is None:
                        try:
                            value = json.loads(line)
                        except ValueError as exc:
                            raise ConnectorFailure("EXPORT_RECORD_INVALID") from exc
                        endpoint, request = self.platform.map_record(value, str(uuid4()))
                        with state:
                            state.execute(
                                "INSERT OR IGNORE INTO export_job(run,offset,request,endpoint) VALUES(?,?,?,?)",
                                (run_id, count, canonical_json(request), endpoint),
                            )
                        old = (canonical_json(request), endpoint, 0)
                    state.execute("BEGIN IMMEDIATE")
                    try:
                        old = state.execute(
                            "SELECT request,endpoint,done FROM export_job WHERE run=? AND offset=?",
                            (run_id, count),
                        ).fetchone()
                        if old is not None and not old[2]:
                            self.platform.request("POST", old[1], json=json.loads(old[0]))
                            if checkpoint:
                                checkpoint("before_export_checkpoint")
                            state.execute(
                                "UPDATE export_job SET done=1 WHERE run=? AND offset=?",
                                (run_id, count),
                            )
                        state.commit()
                    except BaseException:
                        state.rollback()
                        raise
                    if checkpoint:
                        checkpoint("after_export_checkpoint")
                    count += 1
            return count
        finally:
            state.close()


class RestWebhookConnector:
    def __init__(
        self, platform: PlatformClient, remote: httpx.Client, state: Path, signing_key: bytes
    ) -> None:
        if len(signing_key) < 32:
            raise ValueError("Webhook signing key needs at least 32 bytes")
        self.platform, self.remote, self.signing_key = platform, remote, signing_key
        self.db = _open_state(state)
        try:
            self._initialize_state(platform)
        except BaseException:
            self.db.close()
            raise

    def _initialize_state(self, platform: PlatformClient) -> None:
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS transport(id TEXT PRIMARY KEY, kind TEXT NOT NULL, entity TEXT NOT NULL, request TEXT, endpoint TEXT, state TEXT NOT NULL DEFAULT 'pending')"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS transport_attempt(id TEXT,request_hash TEXT,request TEXT NOT NULL,endpoint TEXT NOT NULL,PRIMARY KEY(id,request_hash))"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS checkpoint(id INTEGER PRIMARY KEY CHECK(id=1),cursor TEXT)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS binding(id INTEGER PRIMARY KEY CHECK(id=1),digest TEXT NOT NULL)"
        )
        binding = platform.binding()
        self.db.execute("BEGIN IMMEDIATE")
        old_binding = self.db.execute("SELECT digest FROM binding WHERE id=1").fetchone()
        if old_binding is not None and old_binding[0] != binding:
            self.db.rollback()
            raise ConnectorFailure("CONNECTOR_ROUTING_CONFLICT")
        self.db.execute("INSERT OR IGNORE INTO binding VALUES(1,?)", (binding,))
        self.db.commit()
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS rest_checkpoint(run TEXT PRIMARY KEY,cursor TEXT,complete INTEGER NOT NULL DEFAULT 0)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS rest_page(run TEXT,cursor TEXT,page TEXT NOT NULL,PRIMARY KEY(run,cursor))"
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def webhook(self, delivery_id: str, body: bytes, signature: str) -> bool:
        if len(body) > 1048576 or not hmac.compare_digest(
            hmac.new(self.signing_key, body, hashlib.sha256).hexdigest(), signature
        ):
            raise ConnectorFailure("WEBHOOK_AUTHENTICATION_FAILED")
        try:
            value = json.loads(body)
            TypeAdapter(OpaqueId).validate_python(delivery_id)
            TypeAdapter(OpaqueId).validate_python(value["entity_id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ConnectorFailure("WEBHOOK_PAYLOAD_INVALID") from exc
        if (
            not isinstance(value, dict)
            or set(value) != {"entity_type", "entity_id"}
            or value["entity_type"]
            not in {
                "item",
                "brand",
                "model",
                "taxonomy",
                "category",
                "group",
                "offer",
                "inventory",
            }
        ):
            raise ConnectorFailure("WEBHOOK_PAYLOAD_INVALID")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old = self.db.execute(
                "SELECT kind,entity FROM transport WHERE id=?", (delivery_id,)
            ).fetchone()
            if old is not None and old != (value["entity_type"], value["entity_id"]):
                raise ConnectorFailure("WEBHOOK_IDEMPOTENCY_CONFLICT")
            self.db.execute(
                "INSERT OR IGNORE INTO transport(id,kind,entity) VALUES(?,?,?)",
                (delivery_id, value["entity_type"], value["entity_id"]),
            )
        return old is not None

    def remote_get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        for attempt in range(4):
            try:
                with self.remote.stream("GET", path, params=params, timeout=10) as response:
                    if response.status_code in (429, 500, 502, 503, 504):
                        raise httpx.TransportError("Retryable remote status")
                    if response.status_code != 200:
                        raise ConnectorFailure("REMOTE_UNAVAILABLE")
                    data = bytearray()
                    for part in response.iter_bytes():
                        if len(data) + len(part) > 1048576:
                            raise ConnectorFailure("REMOTE_RESPONSE_LIMIT")
                        data.extend(part)
                value = json.loads(data)
                if not isinstance(value, dict):
                    raise ConnectorFailure("REMOTE_RESPONSE_INVALID")
                return value
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt == 3:
                    raise ConnectorFailure("REMOTE_UNAVAILABLE") from None
                time.sleep(0.1 * (2**attempt))
            except ValueError as exc:
                raise ConnectorFailure("REMOTE_RESPONSE_INVALID") from exc
        raise ConnectorFailure("REMOTE_UNAVAILABLE")

    def remote_page(self, cursor: str | None) -> dict[str, Any]:
        data = self.remote_get("/catalog", {} if cursor is None else {"cursor": cursor})
        if (
            not isinstance(data, dict)
            or set(data) != {"records", "next_cursor"}
            or not isinstance(data["records"], list)
            or len(data["records"]) > 100
            or (data["next_cursor"] is not None and not isinstance(data["next_cursor"], str))
        ):
            raise ConnectorFailure("REMOTE_RESPONSE_INVALID")
        if data["next_cursor"] == cursor and cursor is not None:
            raise ConnectorFailure("REMOTE_CURSOR_CYCLE")
        return data

    def execute_job(
        self, job: str, *, checkpoint: Callable[[str], None] | None = None, workflow: str = "rest"
    ) -> None:
        for attempt in range(4):
            # Each exact request is durable before execution. Concurrent transports
            # serialize canonical write/checkpoint; an ambiguous response retains
            # the same event. Only a definitive CAS rejection permits fresh reread.
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute(
                    "SELECT request,endpoint,state,kind,entity FROM transport WHERE id=?", (job,)
                ).fetchone()
                if row is not None and row[2] != "completed":
                    self.platform.request("POST", row[1], json=json.loads(row[0]))
                    if checkpoint:
                        checkpoint("before_" + workflow + "_checkpoint")
                    self.db.execute("UPDATE transport SET state='completed' WHERE id=?", (job,))
                self.db.commit()
            except PlatformConflict as exc:
                self.db.rollback()
                if attempt == 3 or exc.code not in {
                    "REVISION_CONFLICT",
                    "INCARNATION_CONFLICT",
                    "SCOPE_FENCE_CONFLICT",
                    "ENTITY_TOMBSTONED",
                    "REFERENCE_INVALID",
                }:
                    raise
                assert row is not None
                value = self.remote_get(f"/catalog/{row[3]}/{quote(row[4], safe='')}")
                if value.get("entity_type") != row[3] or value.get("entity_id") != row[4]:
                    raise ConnectorFailure("REMOTE_RESPONSE_INVALID")
                endpoint, request = self.platform.map_record(value, str(uuid4()))
                with self.db:
                    self.db.execute(
                        "INSERT OR IGNORE INTO transport_attempt VALUES(?,?,?,?)",
                        (job, hashlib.sha256(row[0].encode()).hexdigest(), row[0], row[1]),
                    )
                    self.db.execute(
                        "UPDATE transport SET request=?,endpoint=? WHERE id=? AND request=? AND state='pending'",
                        (canonical_json(request), endpoint, job, row[0]),
                    )
                continue
            except BaseException:
                self.db.rollback()
                raise
            if checkpoint:
                checkpoint("after_" + workflow + "_checkpoint")
            return

    def import_page(self, run_id: str, *, checkpoint: Callable[[str], None] | None = None) -> bool:
        row = self.db.execute(
            "SELECT cursor,complete FROM rest_checkpoint WHERE run=?", (run_id,)
        ).fetchone()
        if row is not None and row[1]:
            return False
        cursor = row[0] if row else None
        cursor_key = canonical_json(cursor)
        saved = self.db.execute(
            "SELECT page FROM rest_page WHERE run=? AND cursor=?", (run_id, cursor_key)
        ).fetchone()
        if saved is None:
            page = self.remote_page(cursor)
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO rest_page VALUES(?,?,?)",
                    (run_id, cursor_key, canonical_json(page)),
                )
            saved = self.db.execute(
                "SELECT page FROM rest_page WHERE run=? AND cursor=?", (run_id, cursor_key)
            ).fetchone()
        page = json.loads(saved[0])
        if (
            page["next_cursor"] is not None
            and self.db.execute(
                "SELECT 1 FROM rest_page WHERE run=? AND cursor=?",
                (run_id, canonical_json(page["next_cursor"])),
            ).fetchone()
        ):
            raise ConnectorFailure("REMOTE_CURSOR_CYCLE")
        for offset, value in enumerate(page["records"]):
            job = "rest:" + run_id + ":" + cursor_key + ":" + str(offset)
            old = self.db.execute("SELECT 1 FROM transport WHERE id=?", (job,)).fetchone()
            if old is None:
                endpoint, request = self.platform.map_record(value, str(uuid4()))
                with self.db:
                    self.db.execute(
                        "INSERT OR IGNORE INTO transport(id,kind,entity,request,endpoint) VALUES(?,?,?,?,?)",
                        (
                            job,
                            value["entity_type"],
                            value["entity_id"],
                            canonical_json(request),
                            endpoint,
                        ),
                    )
            self.execute_job(job, checkpoint=checkpoint)
        with self.db:
            self.db.execute(
                "INSERT INTO rest_checkpoint VALUES(?,?,?) ON CONFLICT(run) DO UPDATE SET cursor=excluded.cursor,complete=excluded.complete",
                (run_id, page["next_cursor"], page["next_cursor"] is None),
            )
        return page["next_cursor"] is not None

    def refresh_one(self, *, checkpoint: Callable[[str], None] | None = None) -> bool:
        row = self.db.execute(
            "SELECT id,kind,entity,request,endpoint FROM transport WHERE state='pending' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        job, kind, entity, stored, endpoint = row
        if stored is None:
            value = self.remote_get(f"/catalog/{kind}/{quote(entity, safe='')}")
            if (
                not isinstance(value, dict)
                or value.get("entity_type") != kind
                or value.get("entity_id") != entity
            ):
                raise ConnectorFailure("REMOTE_RESPONSE_INVALID")
            endpoint, request = self.platform.map_record(value, str(uuid4()))
            stored = canonical_json(request)
            with self.db:
                self.db.execute(
                    "UPDATE transport SET request=?,endpoint=? WHERE id=? AND request IS NULL",
                    (stored, endpoint, job),
                )
        self.execute_job(job, checkpoint=checkpoint, workflow="webhook")
        return True
