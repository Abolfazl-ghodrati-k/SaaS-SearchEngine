"""Private asynchronous lexical/semantic orchestration with mandatory final proof."""

import asyncio
from typing import Protocol

from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid.query_contract import (
    Candidate,
    HybridResult,
    QueryContext,
    QueryDiagnostics,
    RankedCandidate,
    ScoredItem,
    SemanticStatus,
    Verification,
)
from search_platform.search.normalization import normalize_query_text
from search_platform.tenancy.authentication import Claims


class Repository(Protocol):
    async def prepare(self, claims: Claims, request: ProfileSearchRequest) -> QueryContext: ...
    async def verify(
        self,
        claims: Claims,
        request: ProfileSearchRequest,
        context: QueryContext,
        lexical: tuple[Candidate, ...],
        semantic: tuple[Candidate, ...],
    ) -> Verification: ...


class Backend(Protocol):
    async def lexical(
        self, context: QueryContext, request: ProfileSearchRequest
    ) -> tuple[Candidate, ...]: ...
    async def semantic(
        self, context: QueryContext, request: ProfileSearchRequest
    ) -> tuple[Candidate, ...]: ...


def enabled(settings: QuerySettings) -> bool:
    return bool(
        settings.search_hybrid_enabled
        and settings.search_hybrid_vector_enabled
        and settings.search_hybrid_query_enabled
        and settings.search_hybrid_semantic_weight > 0
    )


def validate_branch(context: QueryContext, values: tuple[Candidate, ...], maximum: int) -> None:
    if (
        not isinstance(values, tuple)
        or len(values) > maximum
        or len({v.item_id for v in values}) != len(values)
    ):
        raise ValueError("invalid bounded candidate branch")
    if any(
        v.tenant_id != context.tenant_id or v.source_id not in context.source_ids for v in values
    ):
        raise ValueError("candidate scope does not match authenticated context")


def scored_items(values: tuple[Candidate, ...]) -> tuple[ScoredItem, ...]:
    return tuple(ScoredItem(value.item_id, value.score) for value in values)


def fuse(proof: Verification, settings: QuerySettings) -> tuple[RankedCandidate, ...]:
    lexical = {value.item_id: (rank, value) for rank, value in enumerate(proof.lexical, 1)}
    semantic = {value.item_id: (rank, value) for rank, value in enumerate(proof.semantic, 1)}
    results = []
    for item in lexical.keys() | semantic.keys():
        left, right = lexical.get(item), semantic.get(item)
        if (
            left
            and right
            and (left[1].incarnation, left[1].projection_revision, left[1].projection_hash)
            != (right[1].incarnation, right[1].projection_revision, right[1].projection_hash)
        ):
            raise ValueError("conflicting verified candidate identities")
        score = (1 / (settings.search_hybrid_rrf_constant + left[0]) if left else 0) + (
            settings.search_hybrid_semantic_weight
            / (settings.search_hybrid_rrf_constant + right[0])
            if right
            else 0
        )
        results.append(
            RankedCandidate(
                item,
                proof.titles[item],
                score,
                left[0] if left else None,
                right[0] if right else None,
                left[1].score if left else None,
                right[1].score if right else None,
            )
        )
    results.sort(key=lambda value: (-value.score, value.lexical_rank or 1000000, value.item_id))
    return tuple(results[: settings.search_hybrid_fused_candidates])


class HybridRetriever:
    def __init__(self, repository: Repository, backend: Backend, settings: QuerySettings) -> None:
        self.repository, self.backend, self.settings = repository, backend, settings
        self._active = 0
        self._loop: asyncio.AbstractEventLoop | None = None

    async def search(
        self, claims: Claims, request: ProfileSearchRequest, *, capture_diagnostics: bool = False
    ) -> HybridResult:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        if self._loop is not loop:
            raise ValueError("use a retriever on one event loop")
        settings = QuerySettings.model_validate(self.settings.model_dump())
        if self._active >= settings.search_hybrid_query_concurrency:
            raise AcceptanceError(
                429, "HYBRID_QUERY_BUSY", "Hybrid query concurrency is exhausted."
            )
        # Snapshot mutable caller models before the first await.
        claims = Claims.model_validate(claims.model_dump())
        request = ProfileSearchRequest.model_validate(request.model_dump(exclude_unset=True))
        if request.cursor or request.facets or request.grouping != "none" or request.sort:
            raise AcceptanceError(
                400,
                "HYBRID_REQUEST_UNSUPPORTED",
                "Use the existing public search contract for this operation.",
            )
        if not normalize_query_text(request.q):
            raise ValueError("query must not be blank")
        deadline = loop.time() + settings.search_hybrid_query_timeout_ms / 1000
        retrieval_deadline = deadline - settings.search_hybrid_verification_reserve_ms / 1000
        self._active += 1
        tasks: list[asyncio.Task[object]] = []
        try:
            async with asyncio.timeout_at(deadline):
                context = await self.repository.prepare(claims, request)
                if context.tenant_id != claims.tenant_id:
                    raise ValueError("repository context tenant mismatch")
                if context.inferred_sku is not None and not request.protected_identifiers:
                    request = request.model_copy(
                        update={"protected_identifiers": [context.inferred_sku]}
                    )
                if loop.time() >= retrieval_deadline:
                    raise TimeoutError()
                status: SemanticStatus = "disabled"
                semantic_task = None

                async def semantic_branch() -> tuple[tuple[Candidate, ...], SemanticStatus]:
                    try:
                        if settings.search_hybrid_require_lexical_match:
                            # The lexical task belongs to the whole request, not
                            # the optional branch's cancellation scope.
                            if not await asyncio.shield(lexical_task):
                                return (), "no_lexical_match"
                        async with asyncio.timeout_at(
                            min(
                                retrieval_deadline,
                                loop.time() + settings.search_hybrid_semantic_timeout_ms / 1000,
                            )
                        ):
                            values = await self.backend.semantic(context, request)
                            validate_branch(context, values, settings.search_hybrid_ann_candidates)
                            return values, "used" if values else "empty"
                    except TimeoutError:
                        return (), "timeout"
                    except Exception:
                        return (), "unavailable"

                lexical_task = asyncio.create_task(self.backend.lexical(context, request))
                tasks.append(lexical_task)
                if enabled(settings) and enabled(self.settings):
                    if request.protected_identifiers:
                        status = "unsupported"
                    elif context.target is None or context.physical_uuid is None:
                        status = "unavailable"
                    else:
                        semantic_task = asyncio.create_task(semantic_branch())
                        tasks.append(semantic_task)
                async with asyncio.timeout_at(retrieval_deadline):
                    lexical = await lexical_task
                    validate_branch(context, lexical, settings.search_hybrid_lexical_candidates)
                    semantic, status = (
                        await semantic_task if semantic_task is not None else ((), status)
                    )
                semantic_retrieved = semantic
                floor = settings.search_hybrid_semantic_min_score
                if semantic and floor:
                    semantic = tuple(value for value in semantic if value.score >= floor)
                    if not semantic:
                        status = "below_score_floor"
                semantic_above_floor = semantic
                if not enabled(self.settings):
                    semantic, status = (), "disabled"
                try:
                    proof = await self.repository.verify(
                        claims, request, context, lexical, semantic
                    )
                except AcceptanceError as exc:
                    if not semantic or exc.error.code != "SEARCH_MEMORY_LIMIT":
                        raise
                    semantic, status = (), "unavailable"
                    proof = await self.repository.verify(claims, request, context, lexical, ())
                validate_branch(context, proof.lexical, settings.search_hybrid_lexical_candidates)
                validate_branch(context, proof.semantic, settings.search_hybrid_ann_candidates)
                # Proof implementations may only remove the supplied evidence.
                if any(value not in lexical for value in proof.lexical) or any(
                    value not in semantic for value in proof.semantic
                ):
                    raise ValueError("verification introduced candidate evidence")
                witness = proof.semantic_witness
                if witness != "current":
                    proof, status = Verification(proof.lexical, (), proof.titles), witness
                if not enabled(self.settings):
                    proof, status = Verification(proof.lexical, (), proof.titles), "disabled"
                elif (
                    status == "used"
                    and settings.search_hybrid_require_lexical_match
                    and not proof.lexical
                ):
                    proof, status = Verification((), (), {}), "no_lexical_match"
                elif status == "used" and not proof.semantic:
                    status = "empty"
                return HybridResult(
                    context.generation_id,
                    fuse(proof, settings),
                    status,
                    len(proof.lexical),
                    len(proof.semantic),
                    QueryDiagnostics(
                        context.target.manifest.space_id if context.target else None,
                        floor,
                        context.inferred_sku is not None,
                        scored_items(lexical),
                        scored_items(semantic_retrieved),
                        scored_items(semantic_above_floor),
                        scored_items(proof.lexical),
                        scored_items(proof.semantic),
                    )
                    if capture_diagnostics
                    else None,
                )
        except TimeoutError:
            raise AcceptanceError(
                503, "HYBRID_QUERY_DEADLINE", "Hybrid query deadline exceeded.", retryable=True
            ) from None
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            try:
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                self._active -= 1
