"""Unit tests for the Phase 5 Step 6 category-ranking evaluation toolkit."""

from __future__ import annotations

import math
from typing import Literal

import pytest

from qualification.relevance.p5_evaluation.blinding import (
    create_blind_evaluation_packs,
    summarize_unblind_sanity,
)
from qualification.relevance.p5_evaluation.contracts import (
    GRADE_LABELS,
    BlindPageJudgment,
    CapturedResultItem,
    CapturedSearchRun,
    EvalQuery,
    ExpectedIntent,
    FrozenDataset,
    GradeValue,
    ItemRelevanceJudgment,
    PageDimensionScores,
    PredictorCandidateRecord,
    PredictorOutput,
)
from qualification.relevance.p5_evaluation.metrics import (
    compute_full_evaluation,
    score_category_predictions,
)
from qualification.relevance.p5_evaluation.reporting import extract_diagnostics


def _make_dataset() -> FrozenDataset:
    queries = [
        EvalQuery(
            query_id="q1",
            text="روسری نخی مشکی",
            split="dev",
            scenario="product_and_color",
            primary_department="clothe",
        ),
        EvalQuery(
            query_id="q2",
            text="گوشی آیفون ۱۳",
            split="dev",
            scenario="unavailable_product",
            primary_department="cross_department",
        ),
        EvalQuery(
            query_id="q3",
            text="قلم",
            split="dev",
            scenario="ambiguous_name",
            primary_department="cross_department",
        ),
        EvalQuery(
            query_id="q4",
            text="ریمل مای",
            split="dev",
            scenario="product_and_brand",
            primary_department="beauty",
        ),
        EvalQuery(
            query_id="q5",
            text="دفتر ۱۰۰ برگ",
            split="test",
            scenario="product_and_size",
            primary_department="book & stationary & art",
        ),
    ]
    intents = {
        "q1": ExpectedIntent(
            query_id="q1",
            primary_intent="Buy black cotton women's scarf",
            expected_product_type="شال و روسری زنانه",
            acceptable_category_ids=["c_scarf"],
            acceptable_category_paths=["clothe > اکسسوری زنانه > شال و روسری زنانه"],
            acceptable_category_family=["c_acc_w"],
            important_attributes=["نخی", "مشکی"],
            should_abstain=False,
            expected_in_catalog="present",
            reasoning="Clear product + color intent.",
        ),
        "q2": ExpectedIntent(
            query_id="q2",
            primary_intent="Buy iPhone 13 smartphone",
            expected_product_type="گوشی موبایل",
            acceptable_category_ids=[],
            acceptable_category_paths=[],
            should_abstain=True,
            abstention_rationale="Phones absent from catalog.",
            expected_in_catalog="absent",
            reasoning="Unavailable product test.",
        ),
        "q3": ExpectedIntent(
            query_id="q3",
            primary_intent="Pen or cosmetic liner or paintbrush",
            expected_product_type="مبهم",
            acceptable_category_ids=["c_pen", "c_brush"],
            acceptable_category_paths=["a > pen", "b > brush"],
            should_abstain=True,
            abstention_rationale="Homonymous token spans writing and beauty.",
            expected_in_catalog="present",
            reasoning="Ambiguous test.",
        ),
        "q4": ExpectedIntent(
            query_id="q4",
            primary_intent="Buy My mascara",
            expected_product_type="ریمل",
            acceptable_category_ids=["c_mascara"],
            acceptable_category_paths=["beauty > آرایش چشم > ریمل"],
            acceptable_category_family=["c_eyes"],
            should_abstain=False,
            expected_in_catalog="present",
            reasoning="Product + brand intent.",
        ),
        "q5": ExpectedIntent(
            query_id="q5",
            primary_intent="Buy 100 sheet notebook",
            expected_product_type="دفتر",
            acceptable_category_ids=["c_notebook"],
            acceptable_category_paths=["book & stationary & art > دفتر"],
            should_abstain=False,
            expected_in_catalog="present",
            reasoning="Held out size query.",
        ),
    }
    return FrozenDataset(
        description="unit test dataset",
        catalog_snapshot_sha256="a" * 64,
        taxonomy_sha256="b" * 64,
        created_at="2026-12-12T00:00:00Z",
        queries=queries,
        expected_intents=intents,
    )


def _item(rank: int, iid: str, title: str = "item") -> CapturedResultItem:
    return CapturedResultItem(rank=rank, item_id=iid, title=title)


def _run(
    qid: str, cfg: Literal["A_lexical", "B_category"], ids: list[str], elapsed_ms: float = 12.0
) -> CapturedSearchRun:
    return CapturedSearchRun(
        query_id=qid,
        text=qid,
        config=cfg,
        item_total=len(ids),
        returned_count=len(ids),
        items=[_item(i + 1, iid, f"{qid}-{iid}") for i, iid in enumerate(ids)],
        elapsed_ms=elapsed_ms,
        pages=1,
        exhausted=True,
        replay_equal=True,
        status_code=200,
    )


def test_dataset_contract_enforces_test_split_ratio_and_abstain() -> None:
    ds = _make_dataset()
    assert len(ds.queries) == 5
    with pytest.raises(ValueError, match="test split ratio"):
        ds.model_validate(
            ds.model_dump() | {"queries": [{**q.model_dump(), "split": "dev"} for q in ds.queries]}
        )
    with pytest.raises(ValueError, match="category_id"):
        ExpectedIntent(
            query_id="qx",
            primary_intent="Buy item",
            expected_product_type="product",
            should_abstain=False,
            reasoning="Missing categories should fail.",
        )


def test_blind_pooling_metrics_unblinding_and_idcg_zero_handling() -> None:
    ds = _make_dataset()
    runs_a = {
        "q1": _run("q1", "A_lexical", ["i_bad", "i_good"]),
        "q2": _run("q2", "A_lexical", []),
        "q3": _run("q3", "A_lexical", ["i_pen"]),
        "q4": _run("q4", "A_lexical", ["i_wrong", "i_mascara"]),
        "q5": _run("q5", "A_lexical", ["i_nb"]),
    }
    runs_b = {
        "q1": _run("q1", "B_category", ["i_good", "i_bad"]),
        "q2": _run("q2", "B_category", []),
        "q3": _run("q3", "B_category", ["i_pen"]),
        "q4": _run("q4", "B_category", ["i_mascara", "i_wrong"]),
        "q5": _run("q5", "B_category", ["i_nb"]),
    }
    preds = {
        "q1": PredictorOutput(
            query_id="q1",
            text="روسری نخی مشکی",
            status="predicted",
            reason="matched",
            ranking_boost_applied=True,
            heuristic_strength="high",
            predicted_category_ids=["c_scarf"],
            predicted_category_paths=["clothe > اکسسوری زنانه > شال و روسری زنانه"],
            candidates=[
                PredictorCandidateRecord(
                    category_id="c_scarf",
                    confidence_kind="heuristic",
                    heuristic_strength="high",
                )
            ],
        ),
        "q2": PredictorOutput(
            query_id="q2",
            text="گوشی آیفون ۱۳",
            status="abstained",
            reason="no_evidence",
        ),
        "q3": PredictorOutput(
            query_id="q3",
            text="قلم",
            status="predicted",
            reason="matched",
            ranking_boost_applied=True,
            heuristic_strength="medium",
            predicted_category_ids=["c_wrong_cat"],
            predicted_category_paths=["wrong > cat"],
        ),
        "q4": PredictorOutput(
            query_id="q4",
            text="ریمل مای",
            status="predicted",
            reason="matched",
            ranking_boost_applied=True,
            heuristic_strength="high",
            predicted_category_ids=["c_eyes"],
            predicted_category_paths=["beauty > آرایش چشم"],
        ),
        "q5": PredictorOutput(
            query_id="q5",
            text="دفتر ۱۰۰ برگ",
            status="abstained",
            reason="insufficient_evidence",
        ),
    }

    item_batches, page_batches, key_map = create_blind_evaluation_packs(
        ds, runs_a, runs_b, seed="unit-seed", batch_size=3
    )
    sanity = summarize_unblind_sanity(ds, item_batches, page_batches, key_map)
    assert sanity["queries"] == 5
    # Verify blind structure leaks no rank/config
    raw_batch = item_batches[0].model_dump()
    assert "rank_in_a" not in str(raw_batch)
    assert "A_lexical" not in str(page_batches[0].model_dump())

    grade_by_item: dict[tuple[str, str], tuple[GradeValue, bool]] = {
        ("q1", "i_good"): (4, True),
        ("q1", "i_bad"): (0, False),
        ("q3", "i_pen"): (2, False),
        ("q4", "i_mascara"): (4, True),
        ("q4", "i_wrong"): (1, False),
        ("q5", "i_nb"): (4, True),
    }
    item_judgs: list[ItemRelevanceJudgment] = []
    for qid, mappings in key_map.items_by_query.items():
        for m in mappings:
            g, tm = grade_by_item[(qid, m.item_id)]
            item_judgs.append(
                ItemRelevanceJudgment(
                    query_id=qid,
                    anon_item_id=m.anon_item_id,
                    grade=g,
                    grade_label=GRADE_LABELS[g],
                    primary_type_match=tm,
                    attribute_match="satisfied" if g >= 3 else "mismatch",
                    uncertain=(qid == "q3"),
                    uncertainty_reason="ambiguous homonym" if qid == "q3" else None,
                    explanation="Verified unit semantic grade.",
                )
            )

    page_judgs: list[BlindPageJudgment] = []
    for qid, pm in key_map.pages_by_query.items():
        pref: Literal["X_better", "Y_better", "equivalent"]
        # Express blind preference strictly for Config B on q1 & q4, equivalent elsewhere
        if qid in ("q1", "q4"):
            pref = "Y_better" if pm.page_y_config == "B_category" else "X_better"
            sx = PageDimensionScores(
                understanding_of_intent=5,
                product_relevance=5,
                attribute_satisfaction=5,
                ranking_quality=4,
                top3_quality=4,
                useful_variety=5,
                absence_of_distractors=3,
                overall_satisfaction=4,
            )
            sy = PageDimensionScores(
                understanding_of_intent=9,
                product_relevance=9,
                attribute_satisfaction=9,
                ranking_quality=9,
                top3_quality=9,
                useful_variety=8,
                absence_of_distractors=9,
                overall_satisfaction=9,
            )
            px, py = (sx, sy) if pm.page_x_config == "A_lexical" else (sy, sx)
        else:
            pref = "equivalent"
            eq = PageDimensionScores(
                understanding_of_intent=7,
                product_relevance=7,
                attribute_satisfaction=7,
                ranking_quality=7,
                top3_quality=7,
                useful_variety=7,
                absence_of_distractors=7,
                overall_satisfaction=7,
            )
            px, py = eq, eq
        page_judgs.append(
            BlindPageJudgment(
                query_id=qid,
                page_x_scores=px,
                page_y_scores=py,
                preference=pref,
                rationale="Blind comparison check.",
            )
        )

    full = compute_full_evaluation(ds, runs_a, runs_b, preds, key_map, item_judgs, page_judgs)
    # q2 had zero items so IDCG==0 -> excluded from nDCG denominator (4 queries have nonzero ideal)
    assert full["overall"]["A_lexical"]["denominators"]["strict.ndcg@10"] == 4
    assert full["overall"]["B_category"]["strict"]["p@1"] == pytest.approx(0.6)
    assert full["overall"]["A_lexical"]["strict"]["p@1"] == pytest.approx(0.2)
    assert (
        full["overall"]["B_category"]["strict"]["ndcg@10"]
        > full["overall"]["A_lexical"]["strict"]["ndcg@10"]
    )
    assert full["overall"]["blind_page_evaluation"]["preference_counts"]["B_better"] == 2

    # Missing judgment fails loudly before unblinding
    with pytest.raises(ValueError, match="Missing"):
        compute_full_evaluation(ds, runs_a, runs_b, preds, key_map, item_judgs[:-1], page_judgs)

    cat_stats = score_category_predictions(ds, preds)
    assert math.isclose(cat_stats["appropriate_abstention_rate"], 0.5)
    assert math.isclose(cat_stats["category_precision_exact_on_should_predict"], 0.5)
    assert math.isclose(cat_stats["category_precision_family_on_should_predict"], 1.0)
    assert cat_stats["outcome_counts"]["should_have_abstained"] == 1
    assert cat_stats["outcome_counts"]["false_abstention"] == 1

    diag = extract_diagnostics(ds, runs_a, runs_b, preds, key_map, item_judgs, page_judgs)
    assert any(r["query_id"] == "q1" for r in diag["best_improvements"])
    assert any(r["query_id"] == "q3" for r in diag["prioritized_human_review_queue"])


def test_resumable_checkpoint_store_rejects_partial_batch(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from qualification.relevance.p5_evaluation.blinding import write_blind_packs
    from qualification.relevance.p5_evaluation.judge_store import (
        load_all_checkpoints,
        validate_and_save_item_batch,
        validate_and_save_page_batch,
    )

    ds = _make_dataset()
    runs_a = {
        "q1": _run("q1", "A_lexical", ["i1"]),
        "q2": _run("q2", "A_lexical", []),
        "q3": _run("q3", "A_lexical", ["i2"]),
        "q4": _run("q4", "A_lexical", ["i3"]),
        "q5": _run("q5", "A_lexical", ["i4"]),
    }
    item_batches, page_batches, key_map = create_blind_evaluation_packs(
        ds, runs_a, runs_a, seed="cp-seed", batch_size=10
    )
    blind_dir = tmp_path / "blind"
    write_blind_packs(
        blind_dir, item_batches, page_batches, key_map, sealed_key_path=tmp_path / "key.json"
    )
    batch_file = blind_dir / "item_batches" / "batch-01.json"
    all_items = [
        ItemRelevanceJudgment(
            query_id=t.query_id,
            anon_item_id=c.anon_item_id,
            grade=4,
            grade_label="Excellent",
            primary_type_match=True,
            attribute_match="satisfied",
            explanation="Clean match.",
        ).model_dump(mode="json")
        for t in item_batches[0].tasks
        for c in t.candidates
    ]
    with pytest.raises(ValueError, match="Incomplete"):
        validate_and_save_item_batch(
            batch_file, {"batch_id": "batch-01", "judgments": all_items[:-1]}, tmp_path / "cp"
        )
    saved_item = validate_and_save_item_batch(
        batch_file, {"batch_id": "batch-01", "judgments": all_items}, tmp_path / "cp"
    )
    assert saved_item.exists()

    pbatch_file = blind_dir / "page_batches" / "batch-01.json"
    eq = PageDimensionScores(
        understanding_of_intent=8,
        product_relevance=8,
        attribute_satisfaction=8,
        ranking_quality=8,
        top3_quality=8,
        useful_variety=8,
        absence_of_distractors=8,
        overall_satisfaction=8,
    )
    all_pages = [
        BlindPageJudgment(
            query_id=p.query_id,
            page_x_scores=eq,
            page_y_scores=eq,
            preference="equivalent",
            rationale="Identical runs.",
        ).model_dump(mode="json")
        for p in page_batches[0].pairs
    ]
    saved_page = validate_and_save_page_batch(
        pbatch_file, {"batch_id": "batch-01", "judgments": all_pages}, tmp_path / "cp"
    )
    assert saved_page.exists()
    loaded_i, loaded_p = load_all_checkpoints(tmp_path / "cp")
    assert len(loaded_i) == len(all_items)
    assert len(loaded_p) == 5


def test_catalog_lookup_resolves_parent_id_taxonomy(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json

    from qualification.relevance.category_evidence import direct_ids
    from qualification.relevance.import_public_catalog import key
    from qualification.relevance.p5_evaluation.collector import _catalog_lookup

    path = [{"label": "clothe"}, {"label": "لباس زنانه"}, {"label": "شال و روسری"}]
    leaf_id = direct_ids({"source_category_paths": [path]})[0]
    mid_id = "p5-category-" + key("clothe > لباس زنانه")
    root_id = "p5-category-" + key("clothe")

    sample_file = tmp_path / "sample.json"
    sample_file.write_text(
        json.dumps(
            [
                {
                    "item_id": "dk-1",
                    "title": "شال نخی",
                    "identifiers": ["DKP-1"],
                    "attributes": {"brand": "تست"},
                    "source_attributes": [{"key": "brand", "text": "تست"}],
                    "source_category_paths": [
                        [
                            {"label": "clothe"},
                            {"label": "لباس زنانه"},
                            {"label": "شال و روسری"},
                        ]
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    tax_file = tmp_path / "taxonomy.json"
    tax_file.write_text(
        json.dumps(
            {
                "nodes": [
                    {"category_id": root_id, "label": "clothe", "parent_id": None},
                    {"category_id": mid_id, "label": "لباس زنانه", "parent_id": root_id},
                    {"category_id": leaf_id, "label": "شال و روسری", "parent_id": mid_id},
                ]
            }
        ),
        encoding="utf-8",
    )
    lookup = _catalog_lookup(sample_file, tax_file)
    assert lookup["dk-1"]["category_ids"] == [leaf_id]
    assert lookup["dk-1"]["category_paths"] == ["clothe > لباس زنانه > شال و روسری"]


def test_binding_json_roundtrip_and_deployment_load(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import asyncio
    import json
    from uuid import uuid4

    from qualification.relevance.p5_evaluation.collector import capture_predictions
    from search_platform.category_intelligence.contracts import (
        CatalogScope,
        CategoryBinding,
        CategoryNode,
        TaxonomySnapshot,
    )
    from search_platform.category_intelligence.profile_store import write_profile_bundle
    from search_platform.category_intelligence.profiles import ProfileProduct, build_profiles
    from search_platform.category_intelligence.ranking import (
        CategoryRankingService,
        ProfileRegistration,
        RankingDeployment,
    )

    gid = uuid4()
    inc = uuid4()
    scope = CatalogScope(
        tenant_id="t1",
        source_ids=("s1",),
        generation_id=gid,
        generation_version=1,
        generation_epoch=1,
    )
    tax = TaxonomySnapshot(
        tenant_id="t1",
        source_ids=("s1",),
        revision="rev1",
        nodes=(
            CategoryNode(
                category_id="c_scarf",
                source_id="s1",
                taxonomy_id="tax1",
                incarnation=inc,
                head_revision=1,
                label="شال و روسری",
            ),
        ),
    )
    bundle = build_profiles(
        scope,
        tax,
        (
            ProfileProduct(
                tenant_id="t1",
                source_id="s1",
                generation_id=gid,
                item_id="i1",
                title="شال نخی",
                category_ids=("c_scarf",),
            ),
        ),
        corpus_revision="c1",
        revision="r1",
    )
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(mode=0o700)
    write_profile_bundle(profiles_dir / "catalog", bundle)
    summary_file = profiles_dir / "summary.json"
    summary_file.write_text(
        json.dumps({"catalog": {"binding": bundle.snapshot.binding.model_dump(mode="json")}}),
        encoding="utf-8",
    )
    raw_summary = json.loads(summary_file.read_bytes())
    binding = CategoryBinding.model_validate_json(json.dumps(raw_summary["catalog"]["binding"]))
    dep = RankingDeployment(
        schema_version="1.0",
        revision="p5-eval-1",
        bundles=(ProfileRegistration(directory="catalog", expected=binding),),
    )
    dep_path = profiles_dir / "deployment.json"
    dep_path.write_text(json.dumps(dep.model_dump(mode="json")), encoding="utf-8")
    svc = CategoryRankingService.load(dep_path)
    assert len(svc._bundles) == 1
    asyncio.run(svc.aclose())

    ds = _make_dataset()
    preds = asyncio.run(capture_predictions(ds, profiles_dir, summary_file))
    assert set(preds) == {q.query_id for q in ds.queries}


def test_capture_paired_runs_without_server_env(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json
    import time
    from uuid import uuid4

    import httpx
    import jwt

    from qualification.relevance.p5_evaluation.collector import capture_paired_runs
    from search_platform.category_intelligence.contracts import (
        CatalogScope,
        CategoryNode,
        TaxonomySnapshot,
    )
    from search_platform.category_intelligence.profile_store import write_profile_bundle
    from search_platform.category_intelligence.profiles import ProfileProduct, build_profiles

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AUTH_SIGNING_KEY", raising=False)

    gid = uuid4()
    inc = uuid4()
    scope = CatalogScope(
        tenant_id="t1",
        source_ids=("s1",),
        generation_id=gid,
        generation_version=1,
        generation_epoch=1,
    )
    tax = TaxonomySnapshot(
        tenant_id="t1",
        source_ids=("s1",),
        revision="rev1",
        nodes=(
            CategoryNode(
                category_id="c_scarf",
                source_id="s1",
                taxonomy_id="tax1",
                incarnation=inc,
                head_revision=1,
                label="شال و روسری",
            ),
        ),
    )
    bundle = build_profiles(
        scope,
        tax,
        (
            ProfileProduct(
                tenant_id="t1",
                source_id="s1",
                generation_id=gid,
                item_id="i1",
                title="شال نخی",
                category_ids=("c_scarf",),
            ),
        ),
        corpus_revision="c1",
        revision="r1",
    )
    fixture_dir = tmp_path / "fixture"
    profiles_dir = tmp_path / "profiles"
    fixture_dir.mkdir(mode=0o700)
    profiles_dir.mkdir(mode=0o700)
    write_profile_bundle(profiles_dir / "catalog", bundle)
    (profiles_dir / "summary.json").write_text(
        json.dumps({"catalog": {"binding": bundle.snapshot.binding.model_dump(mode="json")}}),
        encoding="utf-8",
    )
    (fixture_dir / "snapshot.json").write_text(
        json.dumps({"generation_id": str(gid)}), encoding="utf-8"
    )
    (fixture_dir / "customer.json").write_text(
        json.dumps({"email": "u@example.com", "password": "pw"}), encoding="utf-8"
    )
    (fixture_dir / "sample.json").write_text(
        json.dumps(
            [
                {
                    "item_id": "i1",
                    "title": "شال نخی",
                    "identifiers": ["DKP-1"],
                    "attributes": {"brand": "ب"},
                    "source_attributes": [],
                    "source_category_paths": [[{"label": "شال و روسری"}]],
                }
            ]
        ),
        encoding="utf-8",
    )
    tok = jwt.encode(
        {"exp": int(time.time()) + 600},
        "unit-only-hmac-key-at-least-32-bytes",
        algorithm="HS256",
    )
    released: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": tok, "refresh_token": "r1"})
        if request.url.path == "/v2/search/contexts/release":
            released.append(json.loads(request.content)["context"])
            return httpx.Response(204)
        body = json.loads(request.content)
        if body.get("q") == "گوشی آیفون ۱۳":
            return httpx.Response(
                200,
                json={
                    "generation_id": str(gid),
                    "total_scope": "indexed_pit_matches",
                    "total_relation": "exact",
                    "policy": {"digest": "p1"},
                    "item_total": 0,
                    "items": [],
                    "next_cursor": None,
                    "context": None,
                },
            )
        return httpx.Response(
            200,
            json={
                "generation_id": str(gid),
                "total_scope": "indexed_pit_matches",
                "total_relation": "exact",
                "policy": {"digest": "p1"},
                "item_total": 1,
                "items": [{"item_id": "i1", "title": "شال نخی"}],
                "next_cursor": None,
                "context": {"token": "ctx-1"},
            },
        )

    runs_a, runs_b, preds = capture_paired_runs(
        _make_dataset(),
        fixture_dir,
        profiles_dir,
        "http://127.0.0.1:28991",
        "http://127.0.0.1:28992",
        transport_a=httpx.MockTransport(_handler),
        transport_b=httpx.MockTransport(_handler),
    )
    assert len(runs_a) == 5 and len(runs_b) == 5 and len(preds) == 5
    assert runs_a["q2"].item_total == 0 and runs_a["q1"].items[0].item_id == "i1"
    assert all(r.status_code == 200 and r.replay_equal for r in runs_a.values())
    assert len(released) == 8


def test_replay_checks_rank_eligibility_and_rejects_bad_captures() -> None:
    from qualification.relevance.p5_evaluation.replay import compare

    dataset = _make_dataset()
    old = {
        q.query_id: PredictorOutput(
            query_id=q.query_id, text=q.text, status="abstained", reason="no_evidence"
        )
        for q in dataset.queries
    }
    new = dict(old)
    for k, target in (("q1", "c_acc_w"), ("q3", "c_pen"), ("q2", "unknown")):
        new[k] = new[k].model_copy(
            update={
                "predicted_category_ids": [target],
                "status": "predicted",
                "reason": "matched",
                "ranking_boost_applied": k != "q2",
            }
        )
    report = compare(dataset, old, new)
    scores = report["summary"]["all"]["after"]
    assert scores["eligible"] == 2
    assert scores["family_only"] == scores["errors"] == 1
    assert scores["family_precision"] == 0.5
    assert report["summary"]["all"]["before"]["family_precision"] is None
    for changes in (
        {"deterministic_replay": False},
        {"text": "different"},
        {"reason": "busy"},
        {"reason": "timeout"},
    ):
        new["q1"] = old["q1"].model_copy(update=changes)
        with pytest.raises(ValueError, match="Unreliable"):
            compare(dataset, old, new)
