"""Optional ranking scope, conservative decisions and immutable pagination plans."""

import asyncio
import json
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_category_lexical_resolver import catalog
from test_category_profiles import build
from test_category_resolver import claims, snapshot
from test_persian_normalization import _artifact

from search_platform.category_intelligence.contracts import CategoryNode
from search_platform.category_intelligence.profile_store import write_profile_bundle
from search_platform.category_intelligence.ranking import (
    CategoryBoostPlan,
    CategoryRankingService,
    apply_boost,
    replay_plan,
    supported,
)
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.search.profile import compile_query


def generation(bundle):
    scope = bundle.snapshot.profiles.scope
    return {
        "generation_id": scope.generation_id,
        "version": scope.generation_version,
        "epoch": scope.generation_epoch,
    }


def select(bundle, request=None):
    async def run():
        service = CategoryRankingService([bundle])
        try:
            return await service.resolve(
                claims(bundle.snapshot.taxonomy.tenant_id),
                generation(bundle),
                request or ContextualFirst(q="کتونی"),
            )
        finally:
            assert await service.aclose()

    return asyncio.run(run())


def test_default_off_configuration_and_explicit_startup_requirements(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://test:test@localhost/unit")
    monkeypatch.setenv("AUTH_SIGNING_KEY", "unit-category-ranking-signing-key-0000")
    monkeypatch.delenv("SEARCH_CATEGORY_RANKING_ENABLED", raising=False)
    monkeypatch.delenv("SEARCH_CATEGORY_RANKING_MANIFEST", raising=False)
    assert Settings().search_category_ranking_enabled is False
    assert Settings(search_category_ranking_manifest="").search_category_ranking_manifest is None
    with pytest.raises(ValidationError, match="requires indexed"):
        Settings(search_category_ranking_enabled=True)
    settings = Settings(
        search_indexed_enabled=True,
        search_category_ranking_enabled=True,
        search_category_ranking_manifest=tmp_path / "deployment.json",
    )
    assert settings.search_category_ranking_manifest.name == "deployment.json"


def test_unique_type_gets_bounded_plan_and_preserves_original_eligibility():
    bundle = catalog()
    plan = select(bundle)
    assert plan is not None and plan.category_ids == ("sneakers",) and plan.weight == 1.0
    request = ProfileSearchRequest(
        q="کتونی", filters=[{"field": "identifier", "operator": "equals", "value": "abc"}]
    )
    body, _, _ = compile_query(_artifact(rich=True), request, "tenant-a")
    before = deepcopy(body)
    boosted = apply_boost(body, plan)
    functions = boosted["query"]["bool"]["must"][0]["function_score"]
    scoring = functions["query"]["script_score"]
    assert scoring["query"] == body["query"]
    assert boosted["sort"] == body["sort"]
    assert functions["functions"] == [
        {"filter": {"terms": {"category_ids": ["sneakers"]}}, "weight": 1.0},
        {"weight": 0.0},
    ]
    assert body == before
    for weight in (0.100001, 1.01, -0.1, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            CategoryBoostPlan.model_validate({**plan.model_dump(), "weight": weight})


def test_tenant_label_outside_shared_vocabulary_gets_the_same_priority():
    plan = select(catalog(), ContextualFirst(q="قهوه ارزان"))
    assert plan.schema_version == "category-priority-1"
    assert plan.category_ids == ("coffee",)
    assert plan.weight == 1.0


def test_family_replay_boosts_only_the_targets_and_checks_the_shared_ancestor_once():
    nodes = [
        CategoryNode(
            category_id=identifier,
            label=label,
            parent_id=parent,
            source_id="source",
            taxonomy_id="catalog",
            incarnation=uuid4(),
            head_revision=1,
        )
        for identifier, label, parent in (
            ("care", "بهداشت", None),
            ("hair", "شامپو مو", "care"),
            ("body", "شامپو بدن", "care"),
            ("soap", "صابون", "care"),
        )
    ]
    bundle = build(snapshot(nodes=nodes))
    request = ContextualFirst(q="شامپو کوچک")
    plan = select(bundle, request)
    assert plan.category_ids == ("body", "hair")
    assert [proof.category_id for proof in plan.proofs] == ["body", "care", "hair"]
    restored = replay_plan(
        json.loads(plan.model_dump_json()),
        claims(),
        generation(bundle),
        _artifact(rich=True),
        request,
    )
    body = apply_boost({"query": {"match": {"title": request.q}}}, restored)
    functions = body["query"]["bool"]["must"][0]["function_score"]["functions"]
    assert functions[0] == {
        "filter": {"terms": {"category_ids": ["body", "hair"]}},
        "weight": 1.0,
    }


@pytest.mark.parametrize("text", ["قلم", "قرمز", "ززژ", "کتونی ززژ"])
def test_uncertain_or_missing_evidence_has_no_ranking_plan(text):
    assert select(catalog(), ContextualFirst(q=text)) is None


@pytest.mark.parametrize(
    "options",
    [
        {"protected_identifiers": [{"field": "sku", "value": "AB-123"}]},
        {"category_scopes": ["explicit"]},
        {"sort": {"field": "identifier", "direction": "desc"}},
        {"grouping": "canonical_group"},
        {"text_mode": "phrase"},
    ],
)
def test_explicit_intents_and_other_ranking_contracts_bypass(options):
    request = ContextualFirst(q="کتونی", **options)
    assert not supported(_artifact(rich=True), request)
    assert select(catalog(), request) is None


def test_missing_index_capability_and_low_parent_fallback_do_not_boost():
    assert not supported(_artifact(), ContextualFirst(q="کتونی"))
    original = catalog()
    bundle = build(snapshot(nodes=[original.snapshot.taxonomy.by_id["shoes"]]))
    assert select(bundle, ContextualFirst(q="کتونی")) is None


def test_one_service_routes_two_tenants_and_rejects_source_generation_and_epoch_drift():
    first, second = catalog(), catalog("tenant-b", variant=True)

    async def run():
        service = CategoryRankingService([first, second])
        request = ContextualFirst(q="کتونی")
        try:
            a = await service.resolve(claims(), generation(first), request)
            b = await service.resolve(claims("tenant-b"), generation(second), request)
            assert a.category_ids == ("sneakers",) and b.category_ids == ("sport",)
            for change in ({"generation_id": uuid4()}, {"version": 2}, {"epoch": 2}):
                assert (
                    await service.resolve(claims(), {**generation(first), **change}, request)
                    is None
                )
            assert await service.resolve(claims("other"), generation(first), request) is None
            other_source = claims().model_copy(update={"source_id": "different"})
            assert await service.resolve(other_source, generation(first), request) is None
        finally:
            assert await service.aclose()

    asyncio.run(run())


def test_replay_survives_service_removal_and_retained_generation_version_changes():
    bundle = catalog()
    plan = select(bundle)
    raw = json.loads(plan.model_dump_json())
    restored = replay_plan(
        raw,
        claims(),
        {**generation(bundle), "version": 9},
        _artifact(rich=True),
        ContextualFirst(q="کتونی"),
    )
    assert restored == plan
    for owner, gen, query in (
        (claims("other"), generation(bundle), "کتونی"),
        (claims(), {**generation(bundle), "generation_id": uuid4()}, "کتونی"),
        (claims(), generation(bundle), "قلم"),
    ):
        with pytest.raises(ValueError):
            replay_plan(raw, owner, gen, _artifact(rich=True), ContextualFirst(q=query))


def test_deployment_uses_independent_pins_and_fails_to_ordinary_lexical(tmp_path, caplog):
    bundle = catalog()
    write_profile_bundle(tmp_path / "catalog", bundle)
    value = {
        "revision": "deployment-1",
        "bundles": [
            {"directory": "catalog", "expected": bundle.snapshot.binding.model_dump(mode="json")}
        ],
    }
    path = tmp_path / "deployment.json"
    path.write_text(json.dumps(value))
    service = CategoryRankingService.load(path)

    async def read(provider):
        try:
            return await provider.resolve(claims(), generation(bundle), ContextualFirst(q="کتونی"))
        finally:
            assert await provider.aclose()

    assert asyncio.run(read(service)).category_ids == ("sneakers",)
    value["bundles"][0]["expected"]["profile_version"] = "sha256:" + "a" * 64
    path.write_text(json.dumps(value))
    assert asyncio.run(read(CategoryRankingService.load(path))) is None
    assert "category_ranking_deployment_unavailable" in caplog.text
    assert "sneakers" not in caplog.text


def test_multiple_profile_versions_for_one_scope_are_not_selected_implicitly():
    bundle = catalog()
    with pytest.raises(ValueError, match="One profile version"):
        CategoryRankingService([bundle, bundle])


def test_legacy_soft_plan_keeps_its_original_wire_format_and_query():
    bundle = catalog()
    new = select(bundle)
    raw = json.loads(new.model_dump_json())
    raw.update(schema_version="category-soft-1", category_id=raw.pop("category_ids")[0], weight=0.1)
    # Legacy proofs were ordered root-to-leaf, rather than a union of family paths.
    raw["proofs"] = sorted(raw["proofs"], key=lambda p: p["category_id"] == "sneakers")
    old = replay_plan(
        raw, claims(), generation(bundle), _artifact(rich=True), ContextualFirst(q="کتونی")
    )
    assert json.loads(old.model_dump_json()) == raw
    body, _, _ = compile_query(_artifact(rich=True), ProfileSearchRequest(q="کتونی"), "tenant-a")
    assert apply_boost(body, old)["query"]["bool"]["must"][0]["script_score"]["script"][
        "params"
    ] == {"category": "sneakers", "weight": 0.1}


def test_category_priority_handles_modifiers_and_keeps_lexical_fallback():
    from test_category_lexical_resolver import named_catalog

    bundle = named_catalog("کفش زنانه", "کفش مردانه", "پالت رنگ", "سایه چشم", "لوازم جانبی کفش")
    plan = select(bundle, ContextualFirst(q="کفش مجلسی زنونه"))
    assert plan is not None and plan.category_ids == ("node-1",)
    family = select(bundle, ContextualFirst(q="کفش قرمز"))
    assert family is not None and set(family.category_ids) == {"node-1", "node-2"}
    for query in ("مجلسی", "قرمز", "پالت", "کفش ناشناخته"):
        assert select(bundle, ContextualFirst(q=query)) is None
