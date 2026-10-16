"""Bounded deterministic PIT traversal with adaptive page filling.

The public profile always requires an exact total. Reaching page_size only
switches to global scan batches; it never makes an incomplete total publishable.
Consumers needing only a diagnostic page can close this iterator early.
"""

import math
from collections.abc import Generator
from time import perf_counter
from typing import Any

from pydantic_core import from_json

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import current
from search_platform.search.admission import check_deadline
from search_platform.search.profile import _parse_page


def complete_shards(payload: dict[str, Any]) -> None:
    shards = payload.get("_shards")
    if (
        not isinstance(shards, dict)
        or type(shards.get("failed")) is not int
        or shards["failed"] != 0
        or type(shards.get("total")) is not int
        or shards["total"] < 1
        or type(shards.get("successful")) is not int
        or shards["successful"] != shards["total"]
    ):
        raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")


def order_before(left: list[Any], right: list[Any], sorting: list[dict[str, Any]]) -> bool:
    """Strict total order, including missing-last values and item-id tie-break."""
    for a, b, definition in zip(left, right, sorting, strict=True):
        if a == b:
            continue
        if a is None:
            return False
        if b is None:
            return True
        rule = next(iter(definition.values()))
        direction = rule.get("order") if isinstance(rule, dict) else rule
        try:
            return bool(a < b if direction == "asc" else a > b)
        except TypeError as exc:
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
    return False


def freeze_time(value: Any, timestamp: str) -> Any:
    """Freeze engine date math for every request in the same PIT traversal."""
    if isinstance(value, list):
        return [freeze_time(entry, timestamp) for entry in value]
    if not isinstance(value, dict):
        return value
    result = {key: freeze_time(entry, timestamp) for key, entry in value.items()}
    if "range" in result:
        result["range"] = {
            path: {bound: timestamp if entry == "now" else entry for bound, entry in bounds.items()}
            for path, bounds in result["range"].items()
        }
    return result


class CandidatePages:
    def __init__(
        self,
        adapter: OpenSearch,
        name: str,
        body: dict[str, Any],
        tenant: str,
        settings: Settings,
        page_size: int,
        *,
        rich: bool,
    ) -> None:
        self.adapter, self.name, self.body, self.tenant = adapter, name, body, tenant
        self.settings, self.page_size, self.rich = settings, page_size, rich
        self.fetched = 0
        self.eligible = 0
        self.presented = 0
        self.page_fill_candidates: int | None = None
        self.page_fill_ms: float | None = None
        self.started = perf_counter()
        # Bound wire bytes before JSON allocation, allowing a conservative 64x
        # decoding/processing envelope. Per-query resident usage is measured in
        # qualification; this is an admission bound, not an RSS assertion.
        self.wire_limit = min(settings.search_batch_bytes, settings.search_memory_bytes // 64)
        self.byte_batch_limit = settings.search_candidate_batch_max

    def observe(self, eligible: int, presented: int) -> None:
        self.eligible += eligible
        self.presented += presented
        if self.presented >= self.page_size and self.page_fill_candidates is None:
            self.page_fill_candidates = self.fetched
            self.page_fill_ms = (perf_counter() - self.started) * 1000

    def batch_size(self) -> int:
        if self.presented >= self.page_size:
            return self.byte_batch_limit
        deficit = self.page_size - self.presented
        # Estimate acceptance from actual proofs. Zero acceptance doubles rather
        # than asking for an unbounded batch. Account for group de-duplication.
        rate = self.presented / self.fetched if self.fetched else 1.0
        estimate = math.ceil(deficit / rate) if rate else max(deficit, self.fetched * 2)
        return min(self.byte_batch_limit, max(1, estimate))

    def __iter__(self) -> Generator[list[dict[str, Any]], None, None]:
        response = self.adapter.request(
            "POST",
            f"/{self.name}/_search/point_in_time",
            params={"keep_alive": "120s", "allow_partial_pit_creation": "false"},
            max_response_bytes=self.wire_limit,
        )
        if response.status_code != 200:
            raise EngineFailure("ENGINE_PIT_UNAVAILABLE")
        try:
            payload = from_json(response.content, allow_inf_nan=False)
        except ValueError as exc:
            raise EngineFailure("ENGINE_PIT_INVALID") from exc
        if not isinstance(payload, dict):
            raise EngineFailure("ENGINE_PIT_INVALID")
        pit = payload.get("pit_id")
        if not isinstance(pit, str) or not 1 <= len(pit) <= 16384:
            raise EngineFailure("ENGINE_PIT_INVALID")
        after: list[Any] | None = None
        rounds = 0
        took = 0
        seen: set[str] = set()
        seen_bytes = 0
        try:
            complete_shards(payload)
            while True:
                check_deadline()
                size = min(
                    self.batch_size(), self.settings.search_candidate_limit - self.fetched + 1
                )
                fields = [
                    "tenant_id",
                    "item_id",
                    "incarnation",
                    "canonical_revision",
                    "projection_revision",
                    "projection_hash",
                    "title",
                ]
                if self.rich:
                    from search_platform.catalog.projection import ROOT_TYPES

                    fields += list(ROOT_TYPES) + ["offers", "attributes", "catalog_dependencies"]
                query = {**self.body, "size": size, "pit": {"id": pit}, "_source": fields}
                if after is not None:
                    query["search_after"] = after
                try:
                    response = self.adapter.request(
                        "POST",
                        "/_search",
                        json=query,
                        max_response_bytes=self.wire_limit,
                    )
                except EngineFailure as exc:
                    if exc.code != "ENGINE_RESPONSE_BYTE_LIMIT" or size <= 1:
                        raise
                    # A bounded byte rejection is retried at the same stable
                    # search_after boundary, with a smaller batch. No candidate
                    # has been accepted and no metadata is yet publishable.
                    self.byte_batch_limit = max(1, size // 2)
                    phases = current.get()
                    if phases is not None:
                        phases["candidate_byte_retries"] = (
                            phases.get("candidate_byte_retries", 0) + 1
                        )
                    continue
                if response.status_code != 200:
                    raise EngineFailure("ENGINE_SEARCH_FAILED")
                try:
                    # Decode only after the adapter's wire-byte guard. Keep
                    # numeric types and exact sort values; reject invalid JSON
                    # before any candidates can contribute to exact metadata.
                    payload = from_json(response.content, allow_inf_nan=False)
                except ValueError as exc:
                    raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
                if not isinstance(payload, dict):
                    raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                hits = _parse_page(
                    self.adapter, payload, self.body, self.tenant, size, rich=self.rich
                )
                if hits:
                    average = len(response.content) / len(hits)
                    self.byte_batch_limit = min(
                        self.byte_batch_limit,
                        max(1, int(self.wire_limit / (average * 1.2))),
                    )
                rounds += 1
                if type(payload.get("took")) is int:
                    took += payload["took"]
                for hit in hits:
                    identifier = hit["item_id"]
                    if identifier in seen:
                        raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                    seen_bytes += 128 + len(identifier.encode()) * 4
                    if seen_bytes > self.settings.search_aggregate_bytes:
                        raise AcceptanceError(
                            429,
                            "SEARCH_MEMORY_LIMIT",
                            "Candidate identity memory budget exhausted.",
                        )
                    seen.add(identifier)
                    if after is not None and not order_before(
                        after, hit["order"], self.body["sort"]
                    ):
                        raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
                    after = hit["order"]
                self.fetched += len(hits)
                if self.fetched > self.settings.search_candidate_limit:
                    raise AcceptanceError(
                        429,
                        "SEARCH_ADMISSION_LIMIT",
                        "Exact search exceeds its configured candidate budget.",
                    )
                if hits:
                    yield hits
                if len(hits) < size:
                    break
        finally:
            phases = current.get()
            if phases is not None:
                phases.update(
                    candidate_count=self.fetched,
                    candidate_batches=rounds,
                    opensearch_took_ms=took,
                    page_fill_candidates=self.page_fill_candidates or 0,
                    page_fill_ms=self.page_fill_ms or 0,
                )
            try:
                self.adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": [pit]})
            except EngineFailure:
                pass
