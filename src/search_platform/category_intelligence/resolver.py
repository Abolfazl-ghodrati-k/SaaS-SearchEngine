"""Guarded, optional category inference over already authenticated, pinned inputs."""

import asyncio
from dataclasses import dataclass
from typing import Protocol

from search_platform.category_intelligence.contracts import (
    CalibratedConfidence,
    CategoryBinding,
    CategoryPrediction,
    CategoryQuery,
    CategoryResolution,
    CategorySnapshot,
    PredictionReason,
    ResolverAttempt,
    ResolverInput,
    ResolverLimits,
    ResolverManifest,
)
from search_platform.tenancy.authentication import Claims


class CategoryResolver(Protocol):
    @property
    def manifest(self) -> ResolverManifest: ...

    async def resolve(
        self, request: ResolverInput, snapshot: CategorySnapshot
    ) -> CategoryPrediction: ...


class CategoryScopeError(ValueError):
    """An authority mismatch is a caller error, never an optional inference fallback."""


@dataclass(frozen=True)
class _BoundResolver:
    provider: CategoryResolver
    manifest: ResolverManifest

    @classmethod
    def bind(cls, provider: CategoryResolver) -> "_BoundResolver":
        return cls(provider, ResolverManifest.model_validate(provider.manifest.model_dump()))


def abstain(
    request: ResolverInput, reason: PredictionReason, manifest: ResolverManifest | None = None
) -> CategoryPrediction:
    return CategoryPrediction(
        binding=request.binding,
        input_sha256=request.input_sha256,
        resolver=manifest.identity if manifest else None,
        status="abstained",
        reason=reason,
    )


def validate_prediction(
    answer: CategoryPrediction,
    request: ResolverInput,
    snapshot: CategorySnapshot,
    manifest: ResolverManifest,
) -> CategoryPrediction:
    # Revalidate even objects built through model_construct/model_copy by an adapter.
    answer = CategoryPrediction.model_validate(answer.model_dump())
    if answer.binding != request.binding or answer.input_sha256 != request.input_sha256:
        raise ValueError("Resolver result does not belong to this pinned input")
    if answer.resolver != manifest.identity:
        raise ValueError("Resolver provenance changed")
    if answer.reason not in (
        "matched",
        "multiple_categories",
        "no_evidence",
        "insufficient_evidence",
    ):
        raise ValueError("Adapters return semantic outcomes; the runner owns failure outcomes")
    for candidate in answer.family.members if answer.family else answer.candidates:
        if candidate.category_id not in snapshot.taxonomy.by_id:
            raise ValueError("Resolver returned a category outside this taxonomy")
        if candidate.path != snapshot.taxonomy.path(candidate.category_id):
            raise ValueError("Resolver returned an incorrect ancestor path")
        confidence = candidate.confidence
        if isinstance(confidence, CalibratedConfidence) and (
            confidence.calibration_version != manifest.identity.calibration_version
        ):
            raise ValueError("Probability has no matching pinned calibration artifact")
    return answer


class CategoryResolverRunner:
    """One event-loop-local runner, with bounded live adapter tasks and optional baseline fallback.

    Timeouts stop waiting; cancellation-resistant adapter tasks retain capacity until
    they finish. Heavy/remote adapters must enforce their own CPU, memory and queue
    limits. This interface performs no authentication I/O or search/filter mutation.
    """

    def __init__(
        self,
        primary: CategoryResolver | None = None,
        *,
        fallback: CategoryResolver | None = None,
        limits: ResolverLimits | None = None,
    ) -> None:
        self._primary = _BoundResolver.bind(primary) if primary else None
        self._fallback = _BoundResolver.bind(fallback) if fallback else None
        if self._fallback and (
            self._primary is None
            or self._fallback.manifest.identity.kind != "baseline"
            or self._fallback.manifest.identity == self._primary.manifest.identity
        ):
            raise ValueError("Fallback must be a distinct baseline behind a primary resolver")
        self._limits = ResolverLimits.model_validate((limits or ResolverLimits()).model_dump())
        self._tasks: set[asyncio.Task[CategoryPrediction]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed = False

    @property
    def limits(self) -> ResolverLimits:
        return self._limits

    @property
    def pending(self) -> int:
        return sum(not task.done() for task in self._tasks)

    def _finished(self, task: asyncio.Task[CategoryPrediction]) -> None:
        self._tasks.discard(task)
        try:
            task.exception()
        except asyncio.CancelledError:
            pass

    async def _attempt(
        self,
        bound: _BoundResolver,
        request: ResolverInput,
        snapshot: CategorySnapshot,
        deadline: float,
    ) -> CategoryPrediction:
        manifest = bound.manifest
        if self._closed:
            return abstain(request, "unavailable", manifest)
        try:
            if bound.provider.manifest != manifest:
                return abstain(request, "stale_artifacts", manifest)
        except Exception:
            return abstain(request, "unavailable", manifest)
        model = manifest.model_binding
        if model:
            if model.tenant_id != request.binding.scope.tenant_id:
                return abstain(request, "incompatible_model", manifest)
            if model.taxonomy_version != request.binding.taxonomy_version:
                return abstain(request, "stale_artifacts", manifest)
            if (
                model.profile_version is not None
                and model.profile_version != request.binding.profile_version
            ):
                return abstain(request, "stale_artifacts", manifest)
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return abstain(request, "timeout", manifest)
        if self.pending >= self.limits.max_inflight:
            return abstain(request, "busy", manifest)
        try:
            task = asyncio.create_task(bound.provider.resolve(request, snapshot))
            self._tasks.add(task)
            task.add_done_callback(self._finished)
        except Exception:
            return abstain(request, "unavailable", manifest)
        try:
            done, _ = await asyncio.wait((task,), timeout=remaining)
        except asyncio.CancelledError:
            task.cancel()
            raise
        if not done:
            task.cancel()
            return abstain(request, "timeout", manifest)
        if asyncio.get_running_loop().time() >= deadline:
            return abstain(request, "timeout", manifest)
        try:
            answer = task.result()
        except (Exception, asyncio.CancelledError):
            return abstain(request, "unavailable", manifest)
        try:
            if self._closed:
                return abstain(request, "unavailable", manifest)
            if bound.provider.manifest != manifest:
                return abstain(request, "stale_artifacts", manifest)
            return validate_prediction(answer, request, snapshot, manifest)
        except Exception:
            return abstain(request, "invalid_result", manifest)

    async def resolve(
        self,
        claims: Claims,
        query: CategoryQuery,
        binding: CategoryBinding,
        snapshot: CategorySnapshot | None,
    ) -> CategoryResolution:
        # Claims must have passed the application's normal authentication/authority
        # preparation. Scope pins are server-owned, never selected by a client payload.
        if claims.tenant_id != binding.scope.tenant_id:
            raise CategoryScopeError("Category binding does not match the authenticated tenant")
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        if self._loop is not loop:
            raise ValueError("Use a category runner on one event loop")
        request = ResolverInput(binding=binding, query=query)
        reason: PredictionReason | None = None
        if query.protected_identifier:
            reason = "protected_identifier"
        elif query.explicit_category_ids:
            reason = "explicit_category"
        elif not request.normalized_text:
            reason = "empty_query"
        elif self._primary is None:
            reason = "disabled"
        elif self._closed:
            reason = "unavailable"
        elif (
            snapshot is None or binding.taxonomy_version is None or binding.profile_version is None
        ):
            reason = "missing_artifacts"
        elif snapshot.binding != binding:
            reason = "stale_artifacts"
        elif not snapshot.taxonomy.nodes:
            reason = "no_evidence"
        if reason is not None:
            return CategoryResolution(**abstain(request, reason).model_dump())
        assert snapshot is not None and self._primary is not None
        deadline = loop.time() + self.limits.timeout_ms / 1000
        primary_deadline = (
            min(deadline, loop.time() + self.limits.primary_timeout_ms / 1000)
            if self._fallback
            else deadline
        )
        answer = await self._attempt(self._primary, request, snapshot, primary_deadline)
        attempts = [ResolverAttempt(resolver=self._primary.manifest.identity, reason=answer.reason)]
        if self._fallback and answer.reason in (
            "unavailable",
            "timeout",
            "stale_artifacts",
            "incompatible_model",
            "invalid_result",
            "busy",
        ):
            answer = await self._attempt(self._fallback, request, snapshot, deadline)
            attempts.append(
                ResolverAttempt(resolver=self._fallback.manifest.identity, reason=answer.reason)
            )
        return CategoryResolution(**answer.model_dump(), attempts=tuple(attempts))

    async def aclose(self) -> bool:
        """Cancel work and wait at most the configured budget; false means work remains."""
        if self._loop is not None and self._loop is not asyncio.get_running_loop():
            raise ValueError("Close a category runner on its owning event loop")
        self._closed = True
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=self.limits.timeout_ms / 1000)
            return not pending
        return True
