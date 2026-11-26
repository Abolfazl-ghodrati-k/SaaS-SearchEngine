"""Bounded V2 HTTP diagnosis driver; never starts, stops or reconfigures services.

Credentials belong in a private 0600 manifest, outside the evidence directory. Run
ON and OFF separately after the owner changes the isolated pod, using live /metrics
proof and the same public boundary manifest. Raw output contains no request bodies,
credentials, cursors, context tokens, account identifiers or exception messages.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import statistics
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import jwt

V2_ROUTES = {
    "/v2/search",
    "/v2/search/facets/more",
    "/v2/search/contexts/release",
}
OPERATIONS = ("first_page", "hit_continuation", "facet_continuation", "context_release")


class DiagnosticFailure(RuntimeError):
    """A safe category only: never attach upstream exception text or response bodies."""

    def __init__(self, reason: str, *, error_type: str | None = None) -> None:
        super().__init__(reason)
        self.error_type = error_type


@dataclass
class Clock:
    monotonic: Callable[[], float] = time.perf_counter
    wall: Callable[[], float] = time.time
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


@dataclass(frozen=True)
class Config:
    base_url: str
    auth_base_url: str
    run_id: str
    phase: str = "ramp"
    instrumentation: str = "NONE"
    vus: tuple[int, ...] = (1, 5, 10, 15)
    pairs: int = 3
    warm_seconds: float = 15.0
    measure_seconds: float = 60.0
    think_seconds: float = 1.0
    deadline_seconds: float = 1800.0
    request_timeout: float = 20.0
    error_limit: float = 0.01
    token_margin: float = 30.0
    expected_workers: int = 8
    comparison_vu: int = 5
    boundary: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        for url in (self.base_url, self.auth_base_url):
            parsed = httpx.URL(url)
            if parsed.scheme not in ("http", "https") or parsed.userinfo or parsed.query:
                raise DiagnosticFailure("invalid_service_url")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", self.run_id):
            raise DiagnosticFailure("invalid_run_id")
        if (
            not self.vus
            or min(self.vus) < 1
            or max(self.vus) > 15
            or len(set(self.vus)) != len(self.vus)
            or tuple(sorted(self.vus)) != self.vus
            or not 1 <= self.pairs <= 3
            or not 0 < self.warm_seconds <= 15
            or not 0 < self.measure_seconds <= 60
            or not 0 <= self.think_seconds <= 60
            or not 0 < self.request_timeout <= 30
            or not 0 < self.deadline_seconds <= 1800
            or not 0 <= self.error_limit <= 0.01
            or not 1 <= self.expected_workers <= 8
            or not 1 <= self.comparison_vu <= 15
        ):
            raise DiagnosticFailure("invalid_bounded_protocol")
        if self.phase not in ("ramp", "comparison", "smoke"):
            raise DiagnosticFailure("invalid_phase")
        if self.instrumentation not in ("ON", "OFF", "NONE"):
            raise DiagnosticFailure("invalid_instrumentation_mode")
        if self.phase == "comparison" and self.instrumentation != "OFF":
            raise DiagnosticFailure("comparison_requires_off")
        if self.phase == "ramp" and self.instrumentation == "OFF":
            raise DiagnosticFailure("off_requires_comparison_or_smoke")
        windows = (2 * self.warm_seconds + 2 * self.pairs * self.measure_seconds) * len(self.vus)
        if self.phase == "comparison":
            windows = 2 * (self.warm_seconds + self.measure_seconds)
        if windows > self.deadline_seconds:
            raise DiagnosticFailure("schedule_exceeds_deadline")
        if self.instrumentation != "NONE":
            for key in ("source_sha256", "pod_config_sha256"):
                if not re.fullmatch(r"[a-f0-9]{64}", str(self.boundary.get(key, ""))):
                    raise DiagnosticFailure("missing_boundary_hash")
            if self.boundary.get("worker_count") != self.expected_workers:
                raise DiagnosticFailure("boundary_worker_mismatch")


class ArtifactWriter:
    """Fresh private run directory; prior evidence is never opened for writing."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        os.chmod(directory, 0o700)
        self.directory = directory
        self._requests = self._open("requests.jsonl")
        self._journeys = self._open("journeys.jsonl")

    def _open(self, name: str) -> Any:
        fd = os.open(self.directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return os.fdopen(fd, "w", encoding="utf-8")

    def sample(self, record: dict[str, Any], *, journey: bool = False) -> None:
        handle = self._journeys if journey else self._requests
        handle.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
        handle.flush()

    def checkpoint(self, summary: dict[str, Any]) -> None:
        temporary = self.directory / "summary.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2, sort_keys=True, allow_nan=False)
        temporary.replace(self.directory / "summary.json")

    def close(self) -> None:
        self._requests.close()
        self._journeys.close()


def read_private(path: Path) -> dict[str, Any]:
    if path.stat().st_mode & 0o077:
        raise DiagnosticFailure("credentials_require_0600")
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise DiagnosticFailure("invalid_credential_manifest")
    return value


def persist_private(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def token_expiry(token: str) -> float:
    # This is only a renewal hint. The serving API verifies signatures and claims.
    try:
        claims = jwt.decode(token, options={"verify_signature": False, "verify_exp": False})
        expiration = float(claims["exp"])
        if not math.isfinite(expiration):
            raise ValueError
        return expiration
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise DiagnosticFailure("invalid_access_token") from None


async def supported_operator_issuer(entry: dict[str, Any]) -> str:
    from search_platform.configuration.settings import Settings
    from search_platform.infrastructure.local_provision import issue_token

    def issue() -> str:
        return issue_token(
            Settings(),
            entry["tenant_id"],
            entry["source_id"],
            entry["principal_id"],
            int(entry["credential_version"]),
        )

    return await asyncio.to_thread(issue)


class TokenManager:
    def __init__(
        self,
        manifest: dict[str, Any],
        config: Config,
        client: httpx.AsyncClient,
        *,
        clock: Clock | None = None,
        credential_path: Path | None = None,
        operator_issuer: Callable[[dict[str, Any]], Awaitable[str]] = supported_operator_issuer,
    ) -> None:
        self.manifest = manifest
        self.config = config
        self.client = client
        self.clock = clock or Clock()
        self.path = credential_path
        self.issuer = operator_issuer
        self.locks: dict[str, asyncio.Lock] = {}
        self.renewals: Counter[str] = Counter()

    async def get(self, entry: dict[str, Any], *, force: bool = False) -> str:
        identity = str(entry["tenant_id"])
        async with self.locks.setdefault(identity, asyncio.Lock()):
            token = entry.get("access_token", "")
            horizon = self.config.token_margin + self.config.request_timeout * 4
            if token and not force and token_expiry(token) - self.clock.wall() > horizon:
                return str(token)
            try:
                if entry["credential_kind"] == "operator":
                    token = await self.issuer(entry)
                elif entry["credential_kind"] == "customer":
                    refresh = entry.get("refresh_token")
                    endpoint = "/v1/auth/refresh" if refresh else "/v1/auth/login"
                    body = (
                        {"refresh_token": refresh}
                        if refresh
                        else {"email": entry["email"], "password": entry["password"]}
                    )
                    response = await self.client.post(
                        self.config.auth_base_url + endpoint,
                        json=body,
                        timeout=self.config.request_timeout,
                    )
                    if (
                        refresh
                        and response.status_code == 401
                        and entry.get("email")
                        and entry.get("password")
                    ):
                        # A revoked/consumed refresh credential may be replaced by a
                        # normal login before work starts. Search operations are never retried.
                        response = await self.client.post(
                            self.config.auth_base_url + "/v1/auth/login",
                            json={"email": entry["email"], "password": entry["password"]},
                            timeout=self.config.request_timeout,
                        )
                    if response.status_code != 200:
                        raise DiagnosticFailure("token_renewal_rejected")
                    result = response.json()
                    token = result["access_token"]
                    entry["refresh_token"] = result["refresh_token"]
                else:
                    raise DiagnosticFailure("unknown_credential_kind")
                if token_expiry(str(token)) - self.clock.wall() <= horizon:
                    raise DiagnosticFailure("renewed_token_too_short")
                entry["access_token"] = token
                self.renewals[entry["credential_kind"]] += 1
                if self.path:
                    persist_private(self.path, self.manifest)
                return str(token)
            except DiagnosticFailure:
                raise
            except httpx.RequestError as exc:
                raise DiagnosticFailure(
                    "token_renewal_transport_error", error_type=type(exc).__name__
                ) from None
            except Exception as exc:
                raise DiagnosticFailure(
                    "token_renewal_failed", error_type=type(exc).__name__
                ) from None


def distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"samples": 0, "mean_ms": None, "p50_ms": None, "p95_ms": None, "p99_ms": None}
    ordered = sorted(values)

    def percentile(probability: float) -> float:
        position = (len(ordered) - 1) * probability
        lower = int(position)
        fraction = position - lower
        return round(
            ordered[lower]
            + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * fraction,
            6,
        )

    return {
        "samples": len(ordered),
        "total_ms": round(sum(ordered), 6),
        "mean_ms": round(statistics.mean(ordered), 6),
        "p50_ms": percentile(0.5),
        "p95_ms": percentile(0.95),
        "p99_ms": percentile(0.99),
        "max_ms": ordered[-1],
        "tail_warning": "fewer_than_100_samples" if len(ordered) < 100 else None,
    }


class Window:
    def __init__(
        self,
        window_id: str,
        kind: str,
        cohort: str,
        vu: int,
        config: Config,
        clock: Clock,
        writer: ArtifactWriter | None = None,
    ) -> None:
        self.window_id, self.kind, self.cohort, self.vu = window_id, kind, cohort, vu
        self.config, self.clock, self.writer = config, clock, writer
        self.started = clock.monotonic()
        self.started_wall = clock.wall()
        self.ended: float | None = None
        self.requests: list[dict[str, Any]] = []
        self.journeys: list[dict[str, Any]] = []
        self.inflight = self.peak = self.offered_journeys = 0
        self.stop_reason: str | None = None
        self.stop = asyncio.Event()

    def abort(self, reason: str) -> None:
        if self.stop_reason is None:
            self.stop_reason = reason
        self.stop.set()

    def add_request(self, record: dict[str, Any]) -> None:
        self.requests.append(record)
        if self.writer:
            self.writer.sample(record)
        errors = sum(not value["success"] for value in self.requests)
        if errors / len(self.requests) > self.config.error_limit:
            self.abort("unexpected_request_failure_threshold")

    def add_journey(self, record: dict[str, Any]) -> None:
        self.journeys.append(record)
        if self.writer:
            self.writer.sample(record, journey=True)
        if not record["success"]:
            self.abort(record["error_reason"] or "incomplete_journey")

    def summary(self) -> dict[str, Any]:
        duration = max((self.ended or self.clock.monotonic()) - self.started, 1e-9)
        successful = [sample for sample in self.requests if sample["success"]]
        search = [sample for sample in self.requests if sample["operation"] != "context_release"]
        release = [sample for sample in self.requests if sample["operation"] == "context_release"]
        groups: dict[str, Any] = {}
        for protection in (False, True):
            for operation in OPERATIONS:
                subset = [
                    s
                    for s in self.requests
                    if s["protected"] == protection and s["operation"] == operation
                ]
                groups[f"{'protected' if protection else 'ordinary'}:{operation}"] = {
                    "all": distribution([s["duration_ms"] for s in subset]),
                    "success": distribution([s["duration_ms"] for s in subset if s["success"]]),
                    "statuses": dict(Counter(str(s["status_code"]) for s in subset)),
                }
        return {
            "window_id": self.window_id,
            "kind": self.kind,
            "cohort": self.cohort,
            "vu_count": self.vu,
            "instrumentation": self.config.instrumentation,
            "actual_duration_sec": duration,
            "started_at_utc": datetime.fromtimestamp(self.started_wall, timezone.utc).isoformat(),
            "ended_at_utc": datetime.fromtimestamp(
                self.started_wall + duration, timezone.utc
            ).isoformat(),
            "offered_journeys": self.offered_journeys,
            "requests": len(self.requests),
            "successful_requests": len(successful),
            "errors": len(self.requests) - len(successful),
            "error_rate": (len(self.requests) - len(successful)) / len(self.requests)
            if self.requests
            else 0,
            "search_requests": len(search),
            "release_requests": len(release),
            "successful_search_requests": sum(s["success"] for s in search),
            "all_request_rps": len(self.requests) / duration,
            "search_rps": len(search) / duration,
            "successful_search_rps": sum(s["success"] for s in search) / duration,
            "release_rps": len(release) / duration,
            "journey_rps": sum(j["success"] for j in self.journeys) / duration,
            "journeys_finished": len(self.journeys),
            "journeys_succeeded": sum(j["success"] for j in self.journeys),
            "journeys_failed": sum(not j["success"] for j in self.journeys),
            "inflight_peak": self.peak,
            "unfinished_requests": self.inflight,
            "status_codes": dict(Counter(str(s["status_code"]) for s in self.requests)),
            "latency": {
                "all": distribution([s["duration_ms"] for s in self.requests]),
                "success": distribution([s["duration_ms"] for s in successful]),
            },
            "classes": groups,
            "stop_reason": self.stop_reason,
        }


def safe_server_id(response: httpx.Response) -> str | None:
    value = response.headers.get("x-request-id", "")
    return value if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) else None


def validate_fixture_response(
    response: httpx.Response, entry: dict[str, Any], operation: str, protected: bool
) -> None:
    """Fixture membership is checked in memory; identifiers never enter driver evidence."""
    expected = entry.get("expected")
    if not expected or operation == "context_release":
        return
    data = response.json()
    permitted = set(expected["protected_item_ids" if protected else "ordinary_item_ids"])
    if operation in ("first_page", "hit_continuation"):
        items = data["items"]
        if (
            len(items) != 1
            or items[0]["item_id"] not in permitted
            or data["item_total"] != len(permitted)
            or data["generation_id"] != entry["generation_id"]
        ):
            raise ValueError
    brand_ids = expected.get("brand_id_by_item_id") or expected.get("brand_by_item_id")
    if brand_ids:
        counts = Counter(brand_ids[item] for item in permitted)
        facets = [data["facet"]] if operation == "facet_continuation" else data["facets"]
        for facet in facets:
            if facet["id"] != "brand" or len(facet["buckets"]) != 1:
                raise ValueError
            for bucket in facet["buckets"]:
                if bucket["value"] not in counts or bucket["count"] != counts[bucket["value"]]:
                    raise ValueError


async def request(
    client: httpx.AsyncClient,
    window: Window,
    entry: dict[str, Any],
    token: str,
    operation: str,
    payload: dict[str, Any],
    journey_id: str,
    protected: bool,
) -> tuple[httpx.Response | None, dict[str, Any]]:
    route = {
        "first_page": "/v2/search",
        "hit_continuation": "/v2/search",
        "facet_continuation": "/v2/search/facets/more",
        "context_release": "/v2/search/contexts/release",
    }[operation]
    request_id = uuid4().hex
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Request-ID": request_id,
        "X-Diagnostic-Run-ID": window.config.run_id,
    }
    if window.cohort == "customer" and operation != "context_release":
        headers["Idempotency-Key"] = uuid4().hex
    start = window.clock.monotonic()
    record: dict[str, Any] = {
        "schema_version": 1,
        "run_id": window.config.run_id,
        "window_id": window.window_id,
        "journey_id": journey_id,
        "cohort": window.cohort,
        "tenant_alias": entry["_diagnostic_alias"],
        "protected": protected,
        "operation": operation,
        "route": route,
        "request_id": request_id,
        "server_request_id": None,
        "started_offset_ms": (start - window.started) * 1000,
        "status_code": None,
        "success": False,
        "error_reason": None,
    }
    response = None
    http_duration: float | None = None
    window.inflight += 1
    window.peak = max(window.peak, window.inflight)
    try:
        response = await client.post(
            window.config.base_url + route,
            json=payload,
            headers=headers,
            timeout=window.config.request_timeout,
        )
        http_duration = (window.clock.monotonic() - start) * 1000
        record["status_code"] = response.status_code
        record["server_request_id"] = safe_server_id(response)
        record["success"] = response.status_code == (204 if operation == "context_release" else 200)
        if not record["success"]:
            record["error_reason"] = f"http_{response.status_code}"
        else:
            try:
                validate_fixture_response(response, entry, operation, protected)
            except (ValueError, TypeError, KeyError, AttributeError):
                record["success"] = False
                record["error_reason"] = "fixture_response_mismatch"
    except asyncio.CancelledError:
        record["error_reason"] = "cancelled"
        raise
    except httpx.TimeoutException:
        record["error_reason"] = "transport_timeout"
    except httpx.HTTPError:
        record["error_reason"] = "transport_error"
    finally:
        record["duration_ms"] = (
            http_duration
            if http_duration is not None
            else (window.clock.monotonic() - start) * 1000
        )
        window.inflight -= 1
        window.add_request(record)
    return response, record


async def run_journey(
    client: httpx.AsyncClient,
    tokens: TokenManager,
    window: Window,
    entry: dict[str, Any],
    protected: bool,
) -> None:
    journey_id = uuid4().hex
    started = window.clock.monotonic()
    window.offered_journeys += 1
    records: list[dict[str, Any]] = []
    missing: list[str] = []
    context: str | None = None
    token = ""
    reason: str | None = None
    error_type: str | None = None
    cancelled = False
    try:
        token = await tokens.get(entry)
        body: dict[str, Any] = {"q": "shared", "size": 1, "explore_facets": True}
        if protected:
            body["protected_identifiers"] = [
                {"field": "sku", "value": entry["protected_identifier"]}
            ]
        response, sample = await request(
            client, window, entry, token, "first_page", body, journey_id, protected
        )
        records.append(sample)
        # Capture an owned context even if a successful HTTP body violates the fixture.
        # A correctness failure must still execute the finally-release below.
        if response is not None and response.status_code == 200:
            try:
                candidate = response.json().get("context", {}).get("token")
                context = candidate if isinstance(candidate, str) and candidate else None
            except (ValueError, TypeError, AttributeError):
                pass
        if not sample["success"] or response is None:
            reason = sample["error_reason"]
            return
        try:
            data = response.json()
            hit = data.get("next_cursor")
            facet = next(
                (
                    value.get("more_cursor")
                    for value in data.get("facets", [])
                    if value.get("more_cursor")
                ),
                None,
            )
            if not isinstance(context, str) or not context:
                raise ValueError
            for operation, cursor in (("hit_continuation", hit), ("facet_continuation", facet)):
                if not isinstance(cursor, str) or not cursor:
                    missing.append(operation)
                    continue
                continuation_response, sample = await request(
                    client,
                    window,
                    entry,
                    token,
                    operation,
                    {"cursor": cursor},
                    journey_id,
                    protected,
                )
                records.append(sample)
                if not sample["success"]:
                    reason = sample["error_reason"]
                    break
                if entry.get("expected") and continuation_response is not None:
                    continuation_data = continuation_response.json()
                    if operation == "hit_continuation":
                        first_ids = {item["item_id"] for item in data["items"]}
                        if any(item["item_id"] in first_ids for item in continuation_data["items"]):
                            reason = "continuation_repeated_first_page"
                            break
                    else:
                        initial = {
                            bucket["value"]
                            for facet_value in data["facets"]
                            for bucket in facet_value["buckets"]
                        }
                        if any(
                            bucket["value"] in initial
                            for bucket in continuation_data["facet"]["buckets"]
                        ):
                            reason = "facet_continuation_repeated_bucket"
                            break
            if missing:
                reason = "missing_required_continuation"
        except (ValueError, TypeError, AttributeError):
            reason = "invalid_journey_response"
    except DiagnosticFailure as exc:
        reason = str(exc)
        error_type = exc.error_type
    except asyncio.CancelledError:
        cancelled, reason = True, "cancelled"
        raise
    finally:
        if context:
            # A global stop must not strand a context already created by this journey.
            async def release() -> None:
                nonlocal reason
                try:
                    release_token = await tokens.get(entry)
                    _, sample = await request(
                        client,
                        window,
                        entry,
                        release_token,
                        "context_release",
                        {"context": context},
                        journey_id,
                        protected,
                    )
                    records.append(sample)
                    if not sample["success"]:
                        reason = reason or sample["error_reason"]
                except DiagnosticFailure:
                    reason = reason or "release_auth_failed"

            cleanup = asyncio.create_task(release())
            try:
                await asyncio.wait_for(asyncio.shield(cleanup), window.config.request_timeout + 1)
            except asyncio.CancelledError:
                cancelled, reason = True, reason or "cancelled"
                try:
                    await asyncio.wait_for(
                        asyncio.shield(cleanup), window.config.request_timeout + 1
                    )
                except (TimeoutError, asyncio.CancelledError):
                    cleanup.cancel()
                    await asyncio.gather(cleanup, return_exceptions=True)
                raise
            except TimeoutError:
                cleanup.cancel()
                await asyncio.gather(cleanup, return_exceptions=True)
                reason = reason or "release_cleanup_interrupted"
        success = (
            not reason and not missing and len(records) == 4 and all(s["success"] for s in records)
        )
        window.add_journey(
            {
                "schema_version": 1,
                "run_id": window.config.run_id,
                "window_id": window.window_id,
                "journey_id": journey_id,
                "cohort": window.cohort,
                "tenant_alias": entry["_diagnostic_alias"],
                "protected": protected,
                "duration_ms": (window.clock.monotonic() - started) * 1000,
                "success": success,
                "error_reason": reason,
                "error_type": error_type,
                "cancelled": cancelled,
                "operations_completed": [s["operation"] for s in records],
                "missing_continuations": missing,
            }
        )


async def run_window(
    client: httpx.AsyncClient,
    tokens: TokenManager,
    config: Config,
    entries: list[dict[str, Any]],
    *,
    window_id: str,
    kind: str,
    cohort: str,
    vu: int,
    seconds: float,
    campaign_deadline: float,
    clock: Clock,
    writer: ArtifactWriter | None = None,
    on_finished: Callable[[Window], None] | None = None,
) -> Window:
    window = Window(window_id, kind, cohort, vu, config, clock, writer)
    deadline = min(window.started + seconds, campaign_deadline)

    async def user(index: int) -> None:
        sequence = index
        while clock.monotonic() < deadline and not window.stop.is_set():
            entry = entries[sequence % len(entries)]
            protected = sequence % 2 == 1
            sequence += 1
            await run_journey(client, tokens, window, entry, protected)
            remaining = deadline - clock.monotonic()
            if remaining > 0 and not window.stop.is_set():
                await clock.sleep(min(config.think_seconds, remaining))

    tasks = [asyncio.create_task(user(index)) for index in range(vu)]
    try:
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        window.abort("cancelled")
        raise
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        window.ended = clock.monotonic()
        if clock.monotonic() >= campaign_deadline:
            window.abort("campaign_deadline")
        if not window.requests:
            window.abort("empty_window")
        if on_finished:
            on_finished(window)
    return window


class BoundaryVerifier:
    def __init__(self, config: Config, client: httpx.AsyncClient, telemetry_token: str) -> None:
        self.config, self.client, self.token = config, client, telemetry_token

    async def snapshot(self) -> dict[str, Any]:
        if self.config.instrumentation == "NONE":
            return {"verified": False, "reason": "capture_not_requested"}
        if not self.token:
            raise DiagnosticFailure("missing_private_telemetry_token")
        workers: dict[int, Any] = {}
        for _ in range(self.config.expected_workers * 40):
            try:
                # No keepalive pinning: collect each process of the same isolated pod.
                response = await self.client.get(
                    self.config.base_url + "/metrics",
                    headers={"Authorization": "Bearer " + self.token, "Connection": "close"},
                    timeout=self.config.request_timeout,
                )
                if response.status_code != 200:
                    raise DiagnosticFailure("boundary_metrics_unavailable")
                value = response.json()
                diagnostic = value["diagnostics"]
                pid = int(value["pid"])
                if (
                    pid < 1
                    or diagnostic.get("schema_version") != 1
                    or not isinstance(diagnostic.get("captured_requests"), int)
                    or not isinstance(diagnostic.get("sql_count"), int)
                    or not isinstance(diagnostic.get("events_dropped"), int)
                ):
                    raise DiagnosticFailure("invalid_live_boundary_proof")
                enabled = diagnostic["enabled"] is True
                if enabled != (self.config.instrumentation == "ON"):
                    raise DiagnosticFailure("capture_mode_mismatch")
                if self.config.instrumentation == "OFF" and (
                    diagnostic["captured_requests"] or diagnostic["sql_count"]
                ):
                    raise DiagnosticFailure("off_capture_history_nonzero")
                if self.config.instrumentation == "ON" and not V2_ROUTES.issubset(
                    diagnostic["capture_routes"]
                ):
                    raise DiagnosticFailure("v2_capture_missing")
                if diagnostic.get("events_dropped", 0):
                    raise DiagnosticFailure("capture_events_dropped")
                output = diagnostic.get("output", {})
                if output.get("mode") == "private_jsonl" and output.get("write_failures") != 0:
                    raise DiagnosticFailure("capture_output_failed")
                workers[pid] = {
                    key: diagnostic.get(key)
                    for key in (
                        "enabled",
                        "schema_version",
                        "capture_routes",
                        "request_count",
                        "captured_requests",
                        "sql_count",
                        "events_dropped",
                    )
                }
                workers[pid]["output"] = {
                    key: output.get(key) for key in ("mode", "records_written", "write_failures")
                }
            except DiagnosticFailure:
                raise
            except Exception:
                raise DiagnosticFailure("invalid_live_boundary_proof") from None
            if len(workers) == self.config.expected_workers:
                return {
                    "verified": True,
                    "mode": self.config.instrumentation,
                    "workers": workers,
                    "boundary": self.config.boundary,
                }
        raise DiagnosticFailure("incomplete_worker_coverage")

    @staticmethod
    def confirm_probe(before: dict[str, Any], after: dict[str, Any], mode: str) -> None:
        if mode == "NONE":
            return
        previous, current = before["workers"], after["workers"]
        if set(previous) != set(current):
            raise DiagnosticFailure("worker_restart_during_probe")
        captured = sum((value.get("captured_requests") or 0) for value in current.values())
        prior = sum((value.get("captured_requests") or 0) for value in previous.values())
        if mode == "ON" and captured <= prior:
            raise DiagnosticFailure("capture_did_not_observe_v2_probe")
        sql_now = sum((value.get("sql_count") or 0) for value in current.values())
        sql_before = sum((value.get("sql_count") or 0) for value in previous.values())
        if mode == "ON" and sql_now <= sql_before:
            raise DiagnosticFailure("capture_did_not_observe_v2_sql")
        if mode == "OFF" and captured != prior:
            raise DiagnosticFailure("off_capture_observed_probe")
        if mode == "OFF" and sql_now != sql_before:
            raise DiagnosticFailure("off_capture_observed_sql")


def cohort_entries(manifest: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for cohort in ("operator", "customer"):
        entries = manifest.get("cohorts", {}).get(cohort, [])
        if not isinstance(entries, list) or not entries:
            raise DiagnosticFailure("missing_cohort_entries")
        for index, entry in enumerate(entries, 1):
            required = ("tenant_id", "source_id", "credential_kind", "protected_identifier")
            if not isinstance(entry, dict) or any(not entry.get(key) for key in required):
                raise DiagnosticFailure("invalid_cohort_entry")
            if entry["credential_kind"] != cohort:
                raise DiagnosticFailure("cohort_credential_mismatch")
            entry["_diagnostic_alias"] = f"{cohort}-{index}"
        if len({entry["tenant_id"] for entry in entries}) != len(entries):
            raise DiagnosticFailure("duplicate_cohort_tenant")
        groups[cohort] = entries
    return groups


def fixture_fingerprint(groups: dict[str, list[dict[str, Any]]]) -> str:
    public_keys = (
        "tenant_id",
        "source_id",
        "protected_identifier",
        "generation_id",
        "index_name",
        "expected",
    )
    canonical = {
        cohort: [{key: entry.get(key) for key in public_keys} for entry in entries]
        for cohort, entries in groups.items()
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def check_comparison(
    config: Config, baseline: dict[str, Any], fixture_sha256: str | None = None
) -> None:
    metadata = baseline.get("metadata", {})
    if baseline.get("status") != "complete" or metadata.get("instrumentation") != "ON":
        raise DiagnosticFailure("comparison_baseline_not_healthy_on")
    if fixture_sha256 is not None and metadata.get("fixture_sha256") != fixture_sha256:
        raise DiagnosticFailure("comparison_fixture_changed")
    for key in ("source_sha256", "pod_config_sha256", "worker_count"):
        if metadata.get("boundary", {}).get(key) != config.boundary.get(key):
            raise DiagnosticFailure("comparison_boundary_changed")
    for key, expected in (
        ("think_seconds", config.think_seconds),
        ("measure_seconds", config.measure_seconds),
    ):
        if metadata.get(key) != expected:
            raise DiagnosticFailure("comparison_protocol_changed")
    for cohort in ("operator", "customer"):
        matching = [
            w
            for w in baseline.get("windows", [])
            if w.get("kind") == "measured"
            and w.get("vu_count") == config.comparison_vu
            and w.get("cohort") == cohort
            and not w.get("stop_reason")
            and w.get("errors") == 0
            and w.get("journeys_succeeded", 0) > 0
        ]
        if not matching:
            raise DiagnosticFailure("comparison_level_not_healthy")


async def campaign(
    config: Config,
    manifest: dict[str, Any],
    writer: ArtifactWriter,
    *,
    client: httpx.AsyncClient | None = None,
    clock: Clock | None = None,
    credential_path: Path | None = None,
    baseline: dict[str, Any] | None = None,
    operator_issuer: Callable[[dict[str, Any]], Awaitable[str]] = supported_operator_issuer,
) -> dict[str, Any]:
    config.validate()
    clock = clock or Clock()
    groups = cohort_entries(manifest)
    fixture_sha256 = fixture_fingerprint(groups)
    if config.phase == "comparison":
        check_comparison(config, baseline or {}, fixture_sha256)
    result: dict[str, Any] = {
        "schema_version": 1,
        "status": "running",
        "stop_reason": None,
        "metadata": {
            "run_id": config.run_id,
            "started_at_utc": datetime.fromtimestamp(clock.wall(), timezone.utc).isoformat(),
            "phase": config.phase,
            "measurement_scope": "capture_verified"
            if config.instrumentation != "NONE"
            else "HTTP_smoke_only",
            "instrumentation": config.instrumentation,
            "boundary": config.boundary,
            "fixture_sha256": fixture_sha256,
            "vus": config.vus,
            "pairs": config.pairs,
            "think_seconds": config.think_seconds,
            "warm_seconds": config.warm_seconds,
            "measure_seconds": config.measure_seconds,
            "deadline_seconds": config.deadline_seconds,
            "percentile_definition": "linear interpolation at (N-1)*p (Hyndman-Fan type 7)",
            "throughput_boundary": "closed-loop achieved HTTP operations; search excludes release",
            "latency_boundary": "client HTTP response elapsed, errors retained; classes split",
            "capture_proof": "live all-worker /metrics plus V2 preflight counter change",
            "tenant_counts": {key: len(value) for key, value in groups.items()},
        },
        "windows": [],
        "boundary_proofs": [],
    }
    writer.checkpoint(result)
    owned = client is None
    client = client or httpx.AsyncClient(
        limits=httpx.Limits(max_connections=max(*config.vus, config.comparison_vu) * 2),
        trust_env=False,
    )
    tokens = TokenManager(
        manifest,
        config,
        client,
        clock=clock,
        credential_path=credential_path,
        operator_issuer=operator_issuer,
    )
    boundary = BoundaryVerifier(config, client, str(manifest.get("telemetry_token", "")))
    campaign_deadline = clock.monotonic() + config.deadline_seconds
    try:
        async with asyncio.timeout(config.deadline_seconds):
            for origin, category in (
                (config.base_url, "search_service"),
                (config.auth_base_url, "auth_service"),
            ):
                try:
                    ready = await client.get(
                        origin + "/health/ready", timeout=config.request_timeout
                    )
                except httpx.RequestError as exc:
                    raise DiagnosticFailure(
                        category + "_transport_error", error_type=type(exc).__name__
                    ) from None
                if ready.status_code != 200:
                    raise DiagnosticFailure(category + "_not_ready")
            before = await boundary.snapshot()
            result["boundary_proofs"].append(before)
            # All identities and both request classes must authenticate and supply both continuations.
            for cohort, entries in groups.items():
                preflight = Window(
                    f"preflight-{cohort}", "preflight", cohort, 1, config, clock, writer
                )
                try:
                    for entry in entries:
                        for protected in (False, True):
                            await run_journey(client, tokens, preflight, entry, protected)
                            if preflight.stop.is_set():
                                break
                        if preflight.stop.is_set():
                            break
                finally:
                    preflight.ended = clock.monotonic()
                    result["windows"].append(preflight.summary())
                    writer.checkpoint(result)
                if preflight.stop.is_set():
                    raise DiagnosticFailure("preflight_journey_failed")
            after = await boundary.snapshot()
            result["boundary_proofs"].append(after)
            boundary.confirm_probe(before, after, config.instrumentation)
            levels = (config.comparison_vu,) if config.phase == "comparison" else config.vus
            for vu in levels:
                schedule = [("warm", "operator"), ("warm", "customer")]
                pairs = 1 if config.phase == "comparison" else config.pairs
                for pair in range(pairs):
                    order = ("operator", "customer") if pair % 2 == 0 else ("customer", "operator")
                    schedule.extend(("measured", cohort) for cohort in order)
                for index, (kind, cohort) in enumerate(schedule):
                    if clock.monotonic() >= campaign_deadline:
                        raise DiagnosticFailure("campaign_deadline")
                    ready = await client.get(
                        config.base_url + "/health/ready", timeout=config.request_timeout
                    )
                    if ready.status_code != 200:
                        raise DiagnosticFailure("service_lost_readiness")
                    window_before = await boundary.snapshot()
                    result["boundary_proofs"].append(window_before)

                    def retain_window(finished: Window) -> None:
                        result["windows"].append(finished.summary())
                        writer.checkpoint(result)

                    window = await run_window(
                        client,
                        tokens,
                        config,
                        groups[cohort],
                        window_id=f"vu{vu}-{index}-{kind}-{cohort}",
                        kind=kind,
                        cohort=cohort,
                        vu=vu,
                        seconds=config.warm_seconds if kind == "warm" else config.measure_seconds,
                        campaign_deadline=campaign_deadline,
                        clock=clock,
                        writer=writer,
                        on_finished=retain_window,
                    )
                    if window.stop.is_set():
                        raise DiagnosticFailure(window.stop_reason or "window_failed")
                    window_after = await boundary.snapshot()
                    result["boundary_proofs"].append(window_after)
                    boundary.confirm_probe(window_before, window_after, config.instrumentation)
            result["boundary_proofs"].append(await boundary.snapshot())
            result["status"] = "complete"
    except asyncio.CancelledError:
        result["status"], result["stop_reason"] = "interrupted", "cancelled"
        raise
    except TimeoutError:
        result["status"], result["stop_reason"] = "failed", "campaign_deadline"
    except DiagnosticFailure as exc:
        result["status"], result["stop_reason"] = "failed", str(exc)
        if exc.error_type is not None:
            result["error_type"] = exc.error_type
    except httpx.RequestError as exc:
        result["status"], result["stop_reason"] = "failed", "request_transport_error"
        result["error_type"] = type(exc).__name__
    except Exception as exc:
        result["status"], result["stop_reason"] = "failed", "driver_error"
        result["error_type"] = type(exc).__name__
    finally:
        result["metadata"]["ended_at_utc"] = datetime.fromtimestamp(
            clock.wall(), timezone.utc
        ).isoformat()
        result["metadata"]["token_renewals"] = dict(tokens.renewals)
        writer.checkpoint(result)
        if owned:
            await client.aclose()
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--auth-base-url", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory, never reused")
    parser.add_argument("--run-id", default=uuid4().hex)
    parser.add_argument("--phase", choices=("ramp", "comparison", "smoke"), default="ramp")
    parser.add_argument("--instrumentation", choices=("ON", "OFF", "NONE"), default="NONE")
    parser.add_argument("--boundary-manifest", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--vus", default="1,5,10,15")
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--warm-seconds", type=float, default=15)
    parser.add_argument("--measure-seconds", type=float, default=60)
    parser.add_argument("--think-seconds", type=float, default=1)
    parser.add_argument("--deadline-seconds", type=float, default=1800)
    parser.add_argument("--request-timeout", type=float, default=20)
    parser.add_argument("--expected-workers", type=int, default=8)
    parser.add_argument("--comparison-vu", type=int, default=5)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    writer: ArtifactWriter | None = None
    try:
        manifest = read_private(args.credentials)
        config = Config(
            base_url=args.base_url.rstrip("/"),
            auth_base_url=args.auth_base_url.rstrip("/"),
            run_id=args.run_id,
            phase=args.phase,
            instrumentation=args.instrumentation,
            vus=tuple(int(value) for value in args.vus.split(",")),
            pairs=args.pairs,
            warm_seconds=args.warm_seconds,
            measure_seconds=args.measure_seconds,
            think_seconds=args.think_seconds,
            deadline_seconds=args.deadline_seconds,
            request_timeout=args.request_timeout,
            expected_workers=args.expected_workers,
            comparison_vu=args.comparison_vu,
            boundary=json.loads(args.boundary_manifest.read_text())
            if args.boundary_manifest
            else {},
        )
        config.validate()
        if args.credentials.resolve().is_relative_to(args.output.resolve()):
            raise DiagnosticFailure("credentials_must_be_outside_evidence")
        writer = ArtifactWriter(args.output)
        result = asyncio.run(
            campaign(
                config,
                manifest,
                writer,
                credential_path=args.credentials,
                baseline=json.loads(args.baseline.read_text()) if args.baseline else None,
            )
        )
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "stop_reason": result["stop_reason"],
                    "output": str(args.output),
                }
            )
        )
        return 0 if result["status"] == "complete" else 1
    except KeyboardInterrupt:
        print("diagnostic interrupted; inspect owned-context cleanup and summary")
        return 130
    except (DiagnosticFailure, OSError, ValueError):
        print(
            "diagnostic setup failed; check private inputs, new output path and bounded configuration"
        )
        return 2
    finally:
        if writer:
            writer.close()


if __name__ == "__main__":
    raise SystemExit(main())
