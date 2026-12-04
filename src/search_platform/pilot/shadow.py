"""Bounded, opt-in asynchronous mirroring behind a trusted product adapter.

The integration supplies already authenticated claims and an approved privacy
filter. Candidate and sink callbacks must be cancellation-cooperative async
functions; blocking work belongs behind a separately bounded execution boundary.
This module never invokes billing, measurement intake, or a public search route.
"""

import asyncio
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any, TypeVar
from uuid import UUID

from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.tenancy.authentication import Claims

Scope = tuple[str, str]
Candidate = Callable[[Claims, ContextualFirst], Awaitable[dict[str, Any]]]
PrivacyFilter = Callable[[ContextualFirst], ContextualFirst | None]
ResultSink = Callable[[Claims, UUID, dict[str, Any]], Awaitable[None]]
Result = TypeVar("Result")
SUMMARY_FIELDS = frozenset(
    {
        "generation_id",
        "compiled_semantic_digest",
        "policy_digest",
        "item_count",
        "item_digest",
        "item_total",
        "group_total",
        "status",
    }
)
SAFE_KEY = re.compile(r"^[a-z_]{1,32}$")
MAX_SHADOW_BODY_BYTES = 16384


class ShadowShutdownTimeout(RuntimeError):
    """Owned callbacks did not cooperate with cancellation before the deadline."""


@dataclass
class _Job:
    claims: Claims
    request_id: UUID
    search: ContextualFirst
    deadline: float


@dataclass
class _Seen:
    digest: str
    expiry: float
    pending: bool = True


def _summary(values: dict[str, Any]) -> dict[str, Any]:
    """Allow only bounded scalar diagnostics, never candidate bodies or cursors."""
    if not isinstance(values, dict):
        raise ValueError("Candidate summary must be a dictionary")
    result: dict[str, Any] = {}
    for key in SUMMARY_FIELDS:
        if key not in values:
            continue
        value = values[key]
        if not SAFE_KEY.fullmatch(key):
            raise ValueError("Invalid summary field")
        if value is None or isinstance(value, bool):
            result[key] = value
        elif isinstance(value, str) and len(value.encode("utf-8")) <= 128:
            result[key] = value
        elif isinstance(value, int) and -(10**18) <= value <= 10**18:
            result[key] = value
        elif isinstance(value, float) and math.isfinite(value) and abs(value) <= 10**18:
            result[key] = value
        else:
            raise ValueError("Candidate summary exceeds its scalar bounds")
    return result


def _copy_search(search: ContextualFirst) -> ContextualFirst:
    raw = search.model_dump_json()
    if len(raw.encode("utf-8")) > MAX_SHADOW_BODY_BYTES:
        raise ValueError("Shadow search exceeds the product body limit")
    return ContextualFirst.model_validate_json(raw)


class ShadowAdapter:
    """Keep the incumbent authoritative while scheduling bounded shadow work.

    Instances belong to one asyncio event loop. ``call`` always invokes the
    incumbent, including duplicate request IDs. Deduplication applies only to
    candidate work and lasts ``dedup_seconds`` after admission. A full dedup
    cache sheds new work instead of weakening that guarantee.

    Admission uses fixed one-second rate windows per scope in this process.
    Privacy/result policy hooks must be short and nonblocking; their integration
    owns privacy decisions, while this adapter enforces exchange size and shape.
    """

    def __init__(
        self,
        candidate: Candidate,
        *,
        privacy_filter: PrivacyFilter,
        allowed_scopes: frozenset[Scope],
        enabled: bool = False,
        queue_size: int = 32,
        workers: int = 1,
        qps_per_scope: int = 5,
        deadline_seconds: float = 1.0,
        dedup_size: int = 1024,
        dedup_seconds: float = 300.0,
        error_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        shutdown_seconds: float = 2.0,
        result_sink: ResultSink | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not 1 <= len(allowed_scopes) <= 128 or any(
            not isinstance(scope, tuple)
            or len(scope) != 2
            or any(not isinstance(part, str) or not 1 <= len(part) <= 128 for part in scope)
            for scope in allowed_scopes
        ):
            raise ValueError("Use one to 128 explicit tenant/source scopes")
        if not 1 <= queue_size <= 256 or not 1 <= workers <= 8:
            raise ValueError("Queue and worker limits are out of range")
        if not 1 <= qps_per_scope <= 100 or not 1 <= error_threshold <= 100:
            raise ValueError("Rate and error limits are out of range")
        if not 0.01 <= deadline_seconds <= 10 or not 0.01 <= shutdown_seconds <= 30:
            raise ValueError("Shadow deadlines are out of range")
        if not 1 <= dedup_size <= 16384 or not deadline_seconds <= dedup_seconds <= 3600:
            raise ValueError("Deduplication limits are out of range")
        if not 0.01 <= cooldown_seconds <= 300:
            raise ValueError("Circuit cooldown is out of range")
        self.candidate = candidate
        self.privacy_filter = privacy_filter
        self.allowed_scopes = frozenset(allowed_scopes)
        self.result_sink = result_sink
        self.queue: asyncio.Queue[_Job] = asyncio.Queue(maxsize=queue_size)
        self.worker_count = workers
        self.qps_per_scope = qps_per_scope
        self.deadline_seconds = deadline_seconds
        self.dedup_size = dedup_size
        self.dedup_seconds = dedup_seconds
        self.error_threshold = error_threshold
        self.cooldown_seconds = cooldown_seconds
        self.shutdown_seconds = shutdown_seconds
        self.clock = clock
        self._enabled = enabled
        self.closed = False
        self.started = False
        self._workers: set[asyncio.Task[None]] = set()
        self._counts: dict[Scope, Counter[str]] = {scope: Counter() for scope in allowed_scopes}
        self._rates: dict[Scope, tuple[int, int]] = {}
        self._errors: dict[Scope, int] = {}
        self._cooldowns: dict[Scope, float] = {}
        self._seen: dict[tuple[Scope, UUID], _Seen] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self) -> None:
        if self.closed:
            raise RuntimeError("Shadow adapter is closed")
        self.started = True
        if self.enabled:
            self._start_workers()

    def _start_workers(self) -> None:
        self._workers = {task for task in self._workers if not task.done()}
        if self._workers:
            if len(self._workers) != self.worker_count:
                raise RuntimeError("Previous shadow workers are still stopping")
            return
        self._workers = {
            asyncio.create_task(self._worker(), name="pilot-shadow")
            for _ in range(self.worker_count)
        }

    async def __aenter__(self) -> "ShadowAdapter":
        self.start()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    def _scope(self, claims: Claims) -> Scope:
        return claims.tenant_id, claims.source_id

    def _count(self, scope: Scope, name: str) -> None:
        if scope in self._counts:
            self._counts[scope][name] += 1

    def snapshot(self, claims: Claims) -> dict[str, int]:
        """Counters for an authenticated allowed scope, without user labels."""
        return dict(sorted(self._counts.get(self._scope(claims), {}).items()))

    async def call(
        self,
        claims: Claims,
        request_id: UUID,
        search: ContextualFirst,
        incumbent: Callable[[], Awaitable[Result]],
        *,
        overloaded: bool = False,
        incumbent_succeeded: Callable[[Result], bool] | None = None,
    ) -> Result:
        """Return the exact incumbent object; all shadow admission is best effort.

        The integration must classify its incumbent's error/null envelopes using
        ``incumbent_succeeded``. By default only a non-null returned value counts
        as success. Exceptions and cancellation from the incumbent propagate.
        """
        result = await incumbent()
        scope = self._scope(claims)
        try:
            succeeded = incumbent_succeeded(result) if incumbent_succeeded else result is not None
            if not succeeded:
                self._count(scope, "incumbent_error")
            elif overloaded:
                self._count(scope, "load_shed")
            else:
                self._submit(claims, request_id, search)
        except Exception:
            # Observer policy and payload defects never replace the caller's result.
            self._count(scope, "invalid")
        return result

    def _submit(self, claims: Claims, request_id: UUID, search: ContextualFirst) -> None:
        scope = self._scope(claims)
        if scope not in self.allowed_scopes:
            return
        if self.closed or not self.started or not self.enabled:
            self._count(scope, "disabled")
            return
        if not isinstance(request_id, UUID) or not isinstance(search, ContextualFirst):
            raise ValueError("Use an opaque UUID and a first-page product search")
        # Round trips validate even model_copy-created inputs and isolate mutations.
        copied = _copy_search(search)
        filtered = self.privacy_filter(copied)
        if filtered is None:
            self._count(scope, "privacy_shed")
            return
        filtered = _copy_search(filtered)
        safe_claims = Claims.model_validate(claims.model_dump())
        now = self.clock()
        if self._cooldowns.get(scope, 0.0) > now:
            self._count(scope, "error_shed")
            return
        digest = hashlib.sha256(
            json.dumps(
                filtered.model_dump(mode="json"),
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        self._seen = {
            key: value for key, value in self._seen.items() if value.pending or value.expiry > now
        }
        key = scope, request_id
        previous = self._seen.get(key)
        if previous is not None:
            self._count(scope, "duplicate" if previous.digest == digest else "conflict")
            return
        if len(self._seen) >= self.dedup_size:
            self._count(scope, "dedup_shed")
            return
        second = int(now)
        previous_second, count = self._rates.get(scope, (second, 0))
        count = count if previous_second == second else 0
        if count >= self.qps_per_scope:
            self._count(scope, "rate_shed")
            return
        try:
            self.queue.put_nowait(
                _Job(safe_claims, request_id, filtered, now + self.deadline_seconds)
            )
        except asyncio.QueueFull:
            self._count(scope, "queue_shed")
            return
        self._rates[scope] = second, count + 1
        self._seen[key] = _Seen(digest, now + self.dedup_seconds)
        self._count(scope, "submitted")

    def _failure(self, scope: Scope) -> None:
        failures = self._errors.get(scope, 0) + 1
        self._errors[scope] = failures
        if failures >= self.error_threshold:
            self._cooldowns[scope] = self.clock() + self.cooldown_seconds
            self._errors[scope] = 0

    async def _worker(self) -> None:
        while self.enabled and not self.closed:
            job = await self.queue.get()
            scope = self._scope(job.claims)
            try:
                remaining = job.deadline - self.clock()
                if remaining <= 0:
                    self._count(scope, "expired")
                    continue
                if self._cooldowns.get(scope, 0.0) > self.clock():
                    self._count(scope, "error_shed")
                    continue
                async with asyncio.timeout(remaining):
                    summary = _summary(
                        await self.candidate(
                            job.claims.model_copy(deep=True), job.search.model_copy(deep=True)
                        )
                    )
                    if self.result_sink is not None:
                        await self.result_sink(
                            job.claims.model_copy(deep=True), job.request_id, summary
                        )
                self._errors[scope] = 0
                self._count(scope, "completed")
            except TimeoutError:
                self._count(scope, "timeout")
                self._failure(scope)
            except asyncio.CancelledError:
                self._count(scope, "cancelled")
                raise
            except Exception:
                self._count(scope, "failed")
                self._failure(scope)
            finally:
                seen = self._seen.get((scope, job.request_id))
                if seen is not None:
                    seen.pending = False
                self.queue.task_done()

    def _drop_queued(self) -> None:
        while True:
            try:
                job = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            scope = self._scope(job.claims)
            self._count(scope, "disabled_drop")
            seen = self._seen.get((scope, job.request_id))
            if seen is not None:
                seen.pending = False
            self.queue.task_done()

    async def _stop_workers(self) -> None:
        self._drop_queued()
        tasks = {task for task in self._workers if not task.done()}
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=self.shutdown_seconds)
            await asyncio.gather(*done, return_exceptions=True)
            self._workers = pending
            if pending:
                raise ShadowShutdownTimeout("Shadow callbacks did not finish cancellation")
        else:
            self._workers.clear()

    async def set_enabled(self, enabled: bool) -> None:
        """Disablement drops queued work and cancels owned in-flight work."""
        if self.closed:
            raise RuntimeError("Shadow adapter is closed")
        if not enabled:
            self._enabled = False
            await self._stop_workers()
        elif not self.enabled:
            if any(not task.done() for task in self._workers):
                raise RuntimeError("Previous shadow workers are still stopping")
            self._enabled = True
            if self.started:
                self._start_workers()

    async def close(self) -> None:
        """Finish within the shutdown bound or expose still-owned callbacks."""
        self.closed = True
        self._enabled = False
        await self._stop_workers()
