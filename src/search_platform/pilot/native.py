"""Private subprocess execution of one authorized, unbilled shadow first page.

This is an integration callback, never an HTTP endpoint. Its parent must supply
claims verified at the customer adapter boundary and approve privacy filtering.
The child rechecks source authority through the ordinary contextual search path.
Server credentials stay in the inherited private environment, not command lines.
"""

import asyncio
import hashlib
import json
import logging
import os
import signal
import sys
from pathlib import Path
from time import time
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFirst, ContextualSearchResponse
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search import contextual
from search_platform.tenancy.authentication import Claims

MAX_INPUT_BYTES = 16384
MAX_OUTPUT_BYTES = 4096
Owned = TypeVar("Owned")


class NativeShadowError(Exception):
    """Redacted operational failure suitable for shadow counters."""


class NativeJob(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    claims: Claims
    search: ContextualFirst
    execution_seconds: Annotated[float, Field(gt=0, le=10)]


class NativeSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    status: Literal[200]
    generation_id: str = Field(max_length=128)
    compiled_semantic_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    policy_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    item_count: Annotated[int, Field(strict=True, ge=0, le=100)]
    item_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    item_total: Annotated[int, Field(strict=True, ge=0)]
    group_total: Annotated[int, Field(strict=True, ge=0)] | None


def execute_once(job: NativeJob, settings: Settings) -> dict[str, Any]:
    """Call the same retrieval/authority implementation and release its context.

    Native search performs its usual admission, permission, eligibility and
    generation checks. BilledSearchRoute and measurement wrappers are absent.
    On dependency loss, the existing expiry lifecycle bounds a failed release.
    """
    now = time()
    if not (
        job.claims.nbf == job.claims.iat
        and job.claims.iat <= now < job.claims.exp
        and 0 < job.claims.exp - job.claims.iat <= 900
    ):
        raise NativeShadowError("SHADOW_AUTHORITY_EXPIRED")
    private = settings.model_copy(
        update={
            "database_pool_size": 1,
            "performance_diagnostics": False,
            "search_slow_request_ms": 0,
            "telemetry_endpoint": None,
            "telemetry_sample_ratio": 0,
            "search_execution_seconds": min(
                settings.search_execution_seconds, job.execution_seconds
            ),
            "search_cursor_seconds": min(settings.search_cursor_seconds, 30),
        }
    )
    engine = build_engine(private)
    adapter = None
    context = None
    try:
        adapter = OpenSearch(private)
        raw = contextual.run(engine, adapter, private, job.claims, job.search)
        # Extract the cleanup handle before validating other response metadata.
        response = json.loads(raw)
        identity = response.get("context")
        if isinstance(identity, dict) and isinstance(identity.get("token"), str):
            context = identity["token"]
        parsed = ContextualSearchResponse.model_validate(response)
        item_ids = [item.item_id for item in parsed.items]
        return NativeSummary(
            status=200,
            generation_id=parsed.generation_id,
            compiled_semantic_digest=parsed.compiled_semantic_digest,
            policy_digest=parsed.policy.digest,
            item_count=len(item_ids),
            item_digest="sha256:" + hashlib.sha256(canonical_json(item_ids).encode()).hexdigest(),
            item_total=parsed.item_total,
            group_total=parsed.group_total,
        ).model_dump(mode="json")
    finally:
        try:
            if context is not None and adapter is not None:
                contextual.release(engine, adapter, private, job.claims, context)
        finally:
            try:
                if adapter is not None:
                    adapter.close()
            finally:
                engine.dispose()


async def _finish_owned(task: asyncio.Task[Owned]) -> tuple[Owned, bool]:
    """Drain owned cleanup despite repeated cancellation, remembering the signal."""
    interrupted = False
    while True:
        try:
            return await asyncio.shield(task), interrupted
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            interrupted = True


async def _exchange(process: asyncio.subprocess.Process, payload: bytes) -> bytes:
    if process.stdin is None or process.stdout is None:
        raise NativeShadowError("SHADOW_PIPE_UNAVAILABLE")
    process.stdin.write(payload)
    await process.stdin.drain()
    process.stdin.close()
    output = bytearray()
    while True:
        chunk = await process.stdout.read(MAX_OUTPUT_BYTES + 1 - len(output))
        if not chunk:
            break
        output.extend(chunk)
        if len(output) > MAX_OUTPUT_BYTES:
            raise NativeShadowError("SHADOW_OUTPUT_LIMIT")
    await process.wait()
    return bytes(output)


async def _stop(process: asyncio.subprocess.Process, grace: float) -> None:
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(process.wait(), grace)
    except TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await asyncio.wait_for(process.wait(), 1.0)


class NativeCandidate:
    """Opt-in async callback with a child process per bounded first-page search.

    Process isolation makes cancellation stop synchronous database/engine work.
    It adds startup overhead and is intended for low-rate synthetic rehearsal.
    A hard kill can leave a context for the existing expiry cleanup, at most a
    30-second native context lifetime. It never returns cursor or query data.
    """

    def __init__(
        self,
        *,
        allowed_scopes: frozenset[tuple[str, str]],
        enabled: bool = False,
        deadline_seconds: float = 2.0,
        stop_grace_seconds: float = 0.25,
        max_running: int = 1,
    ) -> None:
        if not allowed_scopes or len(allowed_scopes) > 128:
            raise ValueError("Use one to 128 explicitly approved shadow sources")
        if not 0.05 <= deadline_seconds <= 10 or not 0.01 <= stop_grace_seconds <= 1:
            raise ValueError("Use bounded native shadow deadlines")
        if not 1 <= max_running <= 4:
            raise ValueError("Native shadow concurrency must be one to four")
        self.allowed_scopes = allowed_scopes
        self.enabled = enabled
        self.deadline_seconds = deadline_seconds
        self.stop_grace_seconds = stop_grace_seconds
        self.slots = asyncio.BoundedSemaphore(max_running)

    async def __call__(self, claims: Claims, search: ContextualFirst) -> dict[str, Any]:
        if not self.enabled or (claims.tenant_id, claims.source_id) not in self.allowed_scopes:
            raise NativeShadowError("SHADOW_NATIVE_DISABLED")
        payload = (
            NativeJob(
                claims=claims,
                search=ContextualFirst.model_validate(search.model_dump(mode="json")),
                execution_seconds=self.deadline_seconds,
            )
            .model_dump_json()
            .encode()
        )
        if len(payload) > MAX_INPUT_BYTES:
            raise NativeShadowError("SHADOW_INPUT_LIMIT")
        async with self.slots:
            child_environment = os.environ.copy()
            source = str(Path(__file__).resolve().parents[2])
            inherited_path = child_environment.get("PYTHONPATH", "")
            child_environment["PYTHONPATH"] = source + (
                os.pathsep + inherited_path if inherited_path else ""
            )
            spawning = asyncio.create_task(
                asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "search_platform.pilot.native",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                    limit=MAX_OUTPUT_BYTES + 1,
                    env=child_environment,
                )
            )
            process, interrupted = await _finish_owned(spawning)
            if interrupted:
                # A second cancellation cannot discard the eventual child.
                await _finish_owned(asyncio.create_task(_stop(process, self.stop_grace_seconds)))
                raise asyncio.CancelledError
            try:
                async with asyncio.timeout(self.deadline_seconds):
                    stdout = await _exchange(process, payload)
                if process.returncode != 0:
                    raise NativeShadowError("SHADOW_EXECUTION_FAILED")
                try:
                    return NativeSummary.model_validate_json(stdout).model_dump(mode="json")
                except ValueError:
                    raise NativeShadowError("SHADOW_RESULT_INVALID") from None
            finally:
                cleanup = asyncio.create_task(_stop(process, self.stop_grace_seconds))
                _, interrupted = await _finish_owned(cleanup)
                if interrupted:
                    raise asyncio.CancelledError


def _terminate(_signal: int, _frame: Any) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise TimeoutError("SHADOW_TERMINATED")


def main() -> int:
    # Child output is a bounded summary or a generic error. Suppress dependency
    # logs here; the host's diagnostics own aggregate operational failure counts.
    logging.disable(logging.CRITICAL)
    signal.signal(signal.SIGTERM, _terminate)
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise NativeShadowError("SHADOW_INPUT_LIMIT")
        job = NativeJob.model_validate_json(raw)
        result = execute_once(job, Settings())
        sys.stdout.write(json.dumps(result, allow_nan=False, separators=(",", ":")))
        return 0
    except Exception:
        sys.stdout.write('{"status":"shadow_error"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
