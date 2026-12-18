"""Category adapter interchange, provenance, isolation and bounded failure behavior."""

import asyncio
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from search_platform.category_intelligence.contracts import (
    CalibratedConfidence,
    CatalogScope,
    CategoryBinding,
    CategoryCandidate,
    CategoryNode,
    CategoryPrediction,
    CategoryProfileManifest,
    CategoryQuery,
    CategoryResolution,
    CategorySnapshot,
    HeuristicConfidence,
    ModelBinding,
    ModelIdentity,
    ResolverIdentity,
    ResolverInput,
    ResolverLimits,
    ResolverManifest,
    TaxonomySnapshot,
)
from search_platform.category_intelligence.resolver import (
    CategoryResolverRunner,
    CategoryScopeError,
)
from search_platform.tenancy.authentication import Claims

HASH = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def snapshot(tenant="tenant-a", generation=None, nodes=None):
    scope = CatalogScope(
        tenant_id=tenant,
        source_ids=("source",),
        generation_id=generation or uuid4(),
        generation_version=1,
        generation_epoch=1,
    )
    if nodes is None:
        nodes = [
            CategoryNode(
                category_id=identifier,
                source_id="source",
                taxonomy_id="catalog",
                incarnation=UUID(int=i),
                head_revision=1,
                label=label,
                parent_id=parent,
            )
            for i, (identifier, label, parent) in enumerate(
                [
                    ("shoes", "کفش", None),
                    ("sneakers", "کتانی", "shoes"),
                    ("pens", "قلم", None),
                    ("stylus", "قلم", None),
                ],
                1,
            )
        ]
    taxonomy = TaxonomySnapshot(
        tenant_id=tenant, source_ids=("source",), revision="catalog-1", nodes=tuple(nodes)
    )
    profiles = CategoryProfileManifest(
        scope=scope,
        taxonomy_version=taxonomy.version,
        revision="profiles-1",
        recipe_version="names-only-1",
        artifact_sha256=HASH,
    )
    return CategorySnapshot(taxonomy=taxonomy, profiles=profiles)


def claims(tenant="tenant-a"):
    return Claims(
        sub="account",
        tenant_id=tenant,
        source_id="source",
        credential_version=1,
        exp=1900000900,
        iat=1900000000,
        nbf=1900000000,
    )


def manifest(context, kind="baseline", identifier="rules", calibration=None, **binding):
    return ResolverManifest(
        identity=ResolverIdentity(
            resolver_id=identifier,
            revision="1",
            kind=kind,
            model=None
            if kind == "baseline"
            else ModelIdentity(model_id="fixture-model", revision="1", artifact_sha256=HASH),
            calibration_version=calibration,
        ),
        model_binding=None
        if kind == "baseline"
        else ModelBinding(
            tenant_id=context.taxonomy.tenant_id,
            taxonomy_version=context.taxonomy.version,
            **binding,
        ),
    )


def prediction(
    request, context, identity, categories=("sneakers",), confidence=None, status="predicted"
):
    return CategoryPrediction(
        binding=request.binding,
        input_sha256=request.input_sha256,
        resolver=identity,
        status=status,
        reason="matched" if status == "predicted" else "multiple_categories",
        candidates=tuple(
            CategoryCandidate(
                category_id=category,
                path=context.taxonomy.path(category),
                confidence=confidence or HeuristicConfidence(strength="high"),
                reasons=("category_label",),
            )
            for category in categories
        ),
    )


class Provider:
    def __init__(self, descriptor, handler=None):
        self.manifest = descriptor
        self.handler = handler
        self.calls = []

    async def resolve(self, request, context):
        self.calls.append(request)
        if self.handler:
            return await self.handler(request, context)
        return prediction(request, context, self.manifest.identity)


def resolve(provider=None, *, context=None, query=None, binding=None, fallback=None):
    context = context or snapshot()

    async def exercise():
        runner = CategoryResolverRunner(provider, fallback=fallback)
        try:
            return await runner.resolve(
                claims(), query or CategoryQuery(text="کتونی"), binding or context.binding, context
            )
        finally:
            assert await runner.aclose()

    return asyncio.run(exercise())


def test_snapshot_wire_roundtrip_is_immutable_and_generation_independent_taxonomy():
    context = snapshot()
    restored = CategorySnapshot.model_validate_json(context.model_dump_json())
    assert restored == context
    assert restored.taxonomy.path("sneakers") == ("shoes", "sneakers")
    reordered = TaxonomySnapshot.model_validate(
        context.taxonomy.model_dump() | {"nodes": tuple(reversed(context.taxonomy.nodes))}
    )
    assert reordered.version == context.taxonomy.version
    new_generation = CategoryProfileManifest.model_validate(
        context.profiles.model_dump()
        | {"scope": context.profiles.scope.model_copy(update={"generation_id": uuid4()})}
    )
    assert new_generation.taxonomy_version == context.taxonomy.version
    assert new_generation.version != context.profiles.version
    with pytest.raises(ValidationError):
        context.taxonomy.nodes[0].label = "changed"
    with pytest.raises(TypeError):
        context.taxonomy.by_id["injected"] = context.taxonomy.nodes[0]


@pytest.mark.parametrize(
    "change",
    [{"label": "new"}, {"head_revision": 2}, {"incarnation": UUID(int=99)}, {"parent_id": "pens"}],
)
def test_taxonomy_version_changes_when_catalog_semantics_change(change):
    context = snapshot()
    nodes = list(context.taxonomy.nodes)
    nodes[1] = CategoryNode.model_validate(nodes[1].model_dump() | change)
    changed = snapshot(generation=context.profiles.scope.generation_id, nodes=nodes)
    assert changed.taxonomy.version != context.taxonomy.version
    with pytest.raises(ValidationError, match="Profiles must bind"):
        CategorySnapshot(taxonomy=changed.taxonomy, profiles=context.profiles)


@pytest.mark.parametrize("defect", ["missing", "cycle", "duplicate", "source", "taxonomy", "depth"])
def test_invalid_taxonomy_graphs_are_rejected_on_load(defect):
    nodes = list(snapshot().taxonomy.nodes)
    if defect == "duplicate":
        nodes.append(nodes[0])
    elif defect == "depth":
        nodes = [
            CategoryNode(
                category_id=f"c{i}",
                source_id="source",
                taxonomy_id="catalog",
                incarnation=UUID(int=i + 1),
                head_revision=1,
                label="category",
                parent_id=f"c{i - 1}" if i else None,
            )
            for i in range(33)
        ]
    else:
        update = {
            "missing": {"parent_id": "absent"},
            "cycle": {"parent_id": "sneakers"},
            "source": {"source_id": "other"},
            "taxonomy": {"taxonomy_id": "other"},
        }[defect]
        nodes[0] = CategoryNode.model_validate(nodes[0].model_dump() | update)
    with pytest.raises(ValidationError):
        snapshot(nodes=nodes)


def test_nfc_only_preprocessing_preserves_raw_query_and_identifier_spelling():
    context = snapshot()
    query = CategoryQuery(text="  e\u0301 ك ی ۱۲3 AB-١/2  ")
    request = ResolverInput(binding=context.binding, query=query)
    assert request.normalized_text == "é ك ی ۱۲3 AB-١/2"
    assert request.query.text == query.text
    hashes = {
        ResolverInput(binding=context.binding, query=q).input_sha256
        for q in (
            query,
            CategoryQuery(text=query.text, protected_identifier=True),
            CategoryQuery(text=query.text, explicit_category_ids=("shoes",)),
        )
    }
    assert len(hashes) == 3
    with pytest.raises(ValidationError):
        CategoryQuery(text="bad\ud800")
    with pytest.raises(ValidationError):
        CategoryQuery(text="query", tenant_id="foreign")


@pytest.mark.parametrize("number", [-0.1, 1.1, float("nan"), float("inf"), "0.99", True])
def test_calibrated_confidence_rejects_invalid_probabilities(number):
    with pytest.raises(ValidationError):
        CalibratedConfidence(probability=number, calibration_version=HASH)


@pytest.mark.parametrize("kind", ["baseline", "model", "combined"])
def test_all_resolver_kinds_use_the_same_verified_prediction_contract(kind):
    context = snapshot()
    provider = Provider(manifest(context, kind))
    result = resolve(provider, context=context)
    assert result.status == "predicted"
    assert result.candidates[0].path == ("shoes", "sneakers")
    assert result.resolver.kind == kind
    assert len(result.attempts) == len(provider.calls) == 1
    assert CategoryResolution.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    "query,reason",
    [
        (CategoryQuery(text="  \n "), "empty_query"),
        (CategoryQuery(text="AB-۱۲3", protected_identifier=True), "protected_identifier"),
        (CategoryQuery(text="کتونی", explicit_category_ids=("pens",)), "explicit_category"),
    ],
)
def test_explicit_intent_and_empty_queries_bypass_every_adapter(query, reason):
    context = snapshot()
    provider = Provider(manifest(context))
    result = resolve(provider, context=context, query=query)
    assert (result.status, result.reason, result.candidates, result.attempts) == (
        "abstained",
        reason,
        (),
        (),
    )
    assert not provider.calls


def test_disabled_and_missing_artifacts_are_explicit_noops():
    context = snapshot()
    assert resolve(context=context).reason == "disabled"
    provider = Provider(manifest(context))
    binding = CategoryBinding(scope=context.profiles.scope)
    assert resolve(provider, context=context, binding=binding).reason == "missing_artifacts"

    async def exercise():
        runner = CategoryResolverRunner(provider)
        result = await runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, None)
        assert result.reason == "missing_artifacts"
        assert await runner.aclose()

    asyncio.run(exercise())
    assert not provider.calls


def test_foreign_caller_scope_raises_even_when_inference_is_disabled():
    context = snapshot("foreign")
    with pytest.raises(CategoryScopeError):
        resolve(context=context)


@pytest.mark.parametrize(
    "field,value",
    [
        ("taxonomy_version", OTHER),
        ("profile_version", OTHER),
        ("generation_id", UUID(int=100)),
        ("generation_version", 2),
        ("generation_epoch", 2),
        ("source_ids", ("other",)),
    ],
)
def test_stale_or_wrong_scope_snapshots_never_reach_a_provider(field, value):
    context = snapshot()
    provider = Provider(manifest(context))
    data = context.binding.model_dump()
    if field in ("taxonomy_version", "profile_version"):
        data[field] = value
    else:
        data["scope"][field] = value
    result = resolve(provider, context=context, binding=CategoryBinding.model_validate(data))
    assert result.reason == "stale_artifacts"
    assert not provider.calls


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("tenant_id", "foreign-model-owner", "incompatible_model"),
        ("taxonomy_version", OTHER, "stale_artifacts"),
        ("profile_version", OTHER, "stale_artifacts"),
    ],
)
def test_incompatible_models_are_not_invoked_and_can_fall_back(field, value, reason):
    context = snapshot()
    descriptor = manifest(context, "model", "tenant-model")
    descriptor = ResolverManifest.model_validate(
        descriptor.model_dump()
        | {"model_binding": descriptor.model_binding.model_dump() | {field: value}}
    )
    provider = Provider(descriptor)
    fallback = Provider(manifest(context))
    result = resolve(provider, context=context, fallback=fallback)
    assert result.status == "predicted"
    assert [a.reason for a in result.attempts] == [reason, "matched"]
    assert not provider.calls and len(fallback.calls) == 1
    assert "foreign-model-owner" not in result.model_dump_json()


@pytest.mark.parametrize(
    "defect", ["binding", "query", "provenance", "unknown", "path", "shape", "confidence"]
)
def test_invalid_adapter_results_are_discarded(defect):
    context = snapshot()
    descriptor = manifest(context)

    async def bad(request, context):
        answer = prediction(request, context, descriptor.identity)
        if defect == "binding":
            return answer.model_copy(
                update={"binding": CategoryBinding(scope=context.profiles.scope)}
            )
        if defect == "query":
            return answer.model_copy(update={"input_sha256": OTHER})
        if defect == "provenance":
            return answer.model_copy(
                update={"resolver": descriptor.identity.model_copy(update={"revision": "old"})}
            )
        candidate = answer.candidates[0]
        if defect == "unknown":
            candidate = candidate.model_copy(update={"category_id": "absent", "path": ("absent",)})
        elif defect == "path":
            candidate = candidate.model_copy(update={"path": ("pens", "sneakers")})
        elif defect == "shape":
            return answer.model_copy(update={"status": "ambiguous"})
        else:
            candidate = candidate.model_copy(
                update={
                    "confidence": CalibratedConfidence(probability=0.99, calibration_version=HASH)
                }
            )
        return answer.model_copy(update={"candidates": (candidate,)})

    result = resolve(Provider(descriptor, bad), context=context)
    assert result.reason == "invalid_result" and not result.candidates


def test_calibration_provenance_matches_manifest_and_heuristics_have_no_probability():
    context = snapshot()
    descriptor = manifest(context, calibration=HASH)

    async def calibrated(request, context):
        return prediction(
            request,
            context,
            descriptor.identity,
            confidence=CalibratedConfidence(probability=0.82, calibration_version=HASH),
        )

    assert resolve(Provider(descriptor, calibrated), context=context).status == "predicted"
    with pytest.raises(ValidationError):
        HeuristicConfidence(strength="high", probability=0.99)


def test_ambiguity_and_semantic_abstention_do_not_trigger_fallback():
    context = snapshot()
    descriptor = manifest(context)

    async def exercise():
        for ambiguous in (False, True):

            async def answer(request, context):
                if ambiguous:
                    return prediction(
                        request,
                        context,
                        descriptor.identity,
                        ("pens", "stylus"),
                        status="ambiguous",
                    )
                return CategoryPrediction(
                    binding=request.binding,
                    input_sha256=request.input_sha256,
                    resolver=descriptor.identity,
                    status="abstained",
                    reason="insufficient_evidence",
                )

            fallback = Provider(manifest(context, identifier="other-baseline"))
            runner = CategoryResolverRunner(Provider(descriptor, answer), fallback=fallback)
            result = await runner.resolve(
                claims(), CategoryQuery(text="قلم"), context.binding, context
            )
            assert result.status == ("ambiguous" if ambiguous else "abstained")
            assert len(result.attempts) == 1 and not fallback.calls
            assert await runner.aclose()

    asyncio.run(exercise())


def test_provider_failure_is_redacted_and_baseline_fallback_has_its_own_provenance():
    context = snapshot()

    async def broken(request, context):
        raise RuntimeError("private query and service credential")

    provider = Provider(manifest(context, "model", "tenant-model"), broken)
    fallback = Provider(manifest(context))
    result = resolve(provider, context=context, fallback=fallback)
    assert [a.reason for a in result.attempts] == ["unavailable", "matched"]
    assert result.resolver == fallback.manifest.identity
    assert "private query" not in result.model_dump_json()


@pytest.mark.parametrize("during", [False, True])
def test_model_manifest_changes_are_stale_before_or_during_inference(during):
    context = snapshot()
    provider = Provider(manifest(context, "model"))
    original = provider.manifest
    changed = ResolverManifest.model_validate(
        original.model_dump() | {"identity": original.identity.model_dump() | {"revision": "2"}}
    )

    async def exercise():
        async def handler(request, context):
            provider.manifest = changed
            return prediction(request, context, original.identity)

        runner = CategoryResolverRunner(provider)
        if during:
            provider.handler = handler
        else:
            provider.manifest = changed
        result = await runner.resolve(
            claims(), CategoryQuery(text="کتونی"), context.binding, context
        )
        assert result.reason == "stale_artifacts"
        assert len(provider.calls) == int(during)
        assert await runner.aclose()

    asyncio.run(exercise())


def test_primary_timeout_reserves_budget_for_baseline_fallback():
    context = snapshot()

    async def exercise():
        cancelled = asyncio.Event()

        async def slow(request, context):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        fallback = Provider(manifest(context))
        runner = CategoryResolverRunner(
            Provider(manifest(context, "model"), slow),
            fallback=fallback,
            limits=ResolverLimits(timeout_ms=200, primary_timeout_ms=10, max_inflight=2),
        )
        try:
            result = await asyncio.wait_for(
                runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, context), 1
            )
            assert result.status == "predicted"
            assert [a.reason for a in result.attempts] == ["timeout", "matched"]
            await asyncio.wait_for(cancelled.wait(), 1)
        finally:
            assert await runner.aclose()

    asyncio.run(exercise())


def test_cancellation_resistant_work_keeps_capacity_and_shutdown_wait_is_bounded():
    context = snapshot()

    async def exercise():
        release = asyncio.Event()

        async def stubborn(request, context):
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue
            return prediction(request, context, provider.manifest.identity)

        provider = Provider(manifest(context), stubborn)
        runner = CategoryResolverRunner(
            provider, limits=ResolverLimits(timeout_ms=20, primary_timeout_ms=10, max_inflight=1)
        )
        try:
            result = await asyncio.wait_for(
                runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, context), 1
            )
            assert result.reason == "timeout" and runner.pending == 1
            assert (
                await runner.resolve(claims(), CategoryQuery(text="کفش"), context.binding, context)
            ).reason == "busy"
            assert len(provider.calls) == 1
            assert await asyncio.wait_for(runner.aclose(), 1) is False
        finally:
            release.set()
            assert await runner.aclose()
        assert runner.pending == 0
        assert (
            await runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, context)
        ).reason == "unavailable"

    asyncio.run(exercise())


def test_caller_cancellation_propagates_and_does_not_start_fallback():
    context = snapshot()

    async def exercise():
        entered = asyncio.Event()

        async def slow(request, context):
            entered.set()
            await asyncio.Event().wait()

        fallback = Provider(manifest(context))
        runner = CategoryResolverRunner(
            Provider(manifest(context, "model"), slow), fallback=fallback
        )
        task = asyncio.create_task(
            runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, context)
        )
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not fallback.calls
        assert await runner.aclose()

    asyncio.run(exercise())


def test_foreign_snapshot_and_empty_taxonomy_never_reach_the_adapter():
    context = snapshot()
    provider = Provider(manifest(context))

    async def exercise():
        runner = CategoryResolverRunner(provider)
        result = await runner.resolve(
            claims(), CategoryQuery(text="کتونی"), context.binding, snapshot("foreign-snapshot")
        )
        assert result.reason == "stale_artifacts" and not provider.calls
        assert "foreign-snapshot" not in result.model_dump_json()
        empty = snapshot(nodes=[])
        result = await runner.resolve(claims(), CategoryQuery(text="کتونی"), empty.binding, empty)
        assert result.reason == "no_evidence" and not provider.calls
        assert await runner.aclose()

    asyncio.run(exercise())


@pytest.mark.parametrize("label", [" ", "bad\x00label", "bad\ud800"])
def test_category_labels_cannot_hide_empty_or_invalid_text(label):
    node = snapshot().taxonomy.nodes[0]
    with pytest.raises(ValidationError):
        CategoryNode.model_validate(node.model_dump() | {"label": label})


@pytest.mark.parametrize("defect", ["no_primary", "model_fallback", "same_identity"])
def test_fallback_configuration_cannot_start_a_model_chain(defect):
    context = snapshot()
    primary = Provider(manifest(context, "model", "primary"))
    fallback = Provider(manifest(context))
    if defect == "no_primary":
        primary = None
    elif defect == "model_fallback":
        fallback = Provider(manifest(context, "model", "other-model"))
    else:
        primary = fallback
    with pytest.raises(ValueError):
        CategoryResolverRunner(primary, fallback=fallback)


def test_semantic_outcome_shape_and_confidence_interpretation_are_strict():
    context = snapshot()
    descriptor = manifest(context)
    request = ResolverInput(binding=context.binding, query=CategoryQuery(text="قلم"))
    answer = prediction(
        request, context, descriptor.identity, ("pens", "stylus"), status="ambiguous"
    )
    for update in (
        {"candidates": answer.candidates[:1]},
        {"status": "abstained"},
        {"candidates": answer.candidates * 2},
        {"hard_filter": True},
        {
            "candidates": (
                answer.candidates[0],
                answer.candidates[1].model_copy(
                    update={
                        "confidence": CalibratedConfidence(
                            probability=0.8, calibration_version=HASH
                        )
                    }
                ),
            )
        },
    ):
        with pytest.raises(ValidationError):
            CategoryPrediction.model_validate(answer.model_dump() | update)


def test_fallback_uses_remaining_total_budget_and_drops_late_results():
    context = snapshot()

    async def exercise():
        cancelled = asyncio.Event()

        async def primary(request, context):
            await asyncio.Event().wait()

        async def fallback(request, context):
            try:
                # Longer than the remainder, shorter than a mistakenly reset total.
                await asyncio.sleep(0.1)
                return prediction(request, context, backup.manifest.identity)
            finally:
                cancelled.set()

        backup = Provider(manifest(context), fallback)
        runner = CategoryResolverRunner(
            Provider(manifest(context, "model"), primary),
            fallback=backup,
            limits=ResolverLimits(timeout_ms=200, primary_timeout_ms=150),
        )
        try:
            result = await asyncio.wait_for(
                runner.resolve(claims(), CategoryQuery(text="کتونی"), context.binding, context), 1
            )
            assert result.reason == "timeout" and not result.candidates
            assert [a.reason for a in result.attempts] == ["timeout", "timeout"]
            assert len(backup.calls) == 1
            await asyncio.wait_for(cancelled.wait(), 1)
        finally:
            assert await runner.aclose()

    asyncio.run(exercise())


def test_family_paths_are_guarded_as_strictly_as_single_category_candidates():
    from search_platform.category_intelligence.contracts import CategoryFamily

    context = snapshot()
    descriptor = manifest(context)

    async def handler(request, loaded):
        first = prediction(request, loaded, descriptor.identity).candidates[0]
        foreign = first.model_copy(update={"category_id": "foreign", "path": ("foreign",)})
        return CategoryPrediction(
            schema_version="1.1",
            binding=request.binding,
            input_sha256=request.input_sha256,
            resolver=descriptor.identity,
            status="predicted",
            reason="matched",
            family=CategoryFamily(label="type", members=(first, foreign)),
        )

    answer = resolve(Provider(descriptor, handler), context=context)
    assert answer.reason == "invalid_result" and answer.family is None
