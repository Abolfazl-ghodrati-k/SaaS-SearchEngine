"""Offline relevance contracts and metrics need no search or database services."""

import copy
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from search_platform.evaluation.contracts import Dataset, Run, context_digest, digest, validate_run
from search_platform.evaluation.metrics import compare, evaluate
from search_platform.evaluation.review import ReviewSubmission, apply_review, review_pack


def judgment(item_id, grade, **changes):
    return {
        "item_id": item_id,
        "grade": grade,
        "review_status": "reviewed",
        "assessor": "catalog-reviewer",
        **changes,
    }


def query(query_id="q1", **changes):
    return {
        "query_id": query_id,
        "text": "گوشی سامسونگ",
        "family_id": query_id,
        "split": "dev",
        "slices": ["persian", "brand"],
        "intent": "discovery",
        "expected_outcome": "relevant",
        "traffic_weight": 1.0,
        "judgments": [
            judgment("a", 3),
            judgment("b", 2),
            judgment("c", 1),
            judgment("d", 0),
        ],
        **changes,
    }


def dataset_payload(queries=None):
    return {
        "schema_version": "1.0",
        "dataset_id": "unit-catalog",
        "version": "1",
        "description": "Small hand-checked metric fixture",
        "origin": "synthetic",
        "catalog_revision": "catalog-1",
        "judgment_guideline_version": "guideline-1",
        "tenant_id": "tenant-1",
        "source_id": "source-1",
        "evaluation_time": "2026-11-16T00:00:00Z",
        "products": [
            {"item_id": item_id, "title": f"کالا {item_id}"}
            for item_id in ("a", "b", "c", "d", "unjudged")
        ],
        "queries": queries if queries is not None else [query()],
    }


def dataset(queries=None):
    return Dataset.model_validate(dataset_payload(queries))


def ranked(query_id="q1", item_ids=None, **changes):
    return {
        "query_id": query_id,
        "status": "ok",
        "item_ids": item_ids if item_ids is not None else ["a", "b", "c"],
        "exhausted": True,
        **changes,
    }


def run_payload(catalog, queries=None):
    return {
        "schema_version": "1.0",
        "run_id": "unit-run",
        "context_sha256": context_digest(catalog),
        "tenant_id": catalog.tenant_id,
        "source_id": catalog.source_id,
        "engine": "test-engine",
        "engine_revision": "engine-1",
        "configuration_revision": "config-1",
        "index_generation": "index-1",
        "depth": 200,
        "queries": queries if queries is not None else [ranked()],
    }


def run(catalog, queries=None):
    return Run.model_validate(run_payload(catalog, queries))


def query_metrics(report, query_id="q1"):
    return next(row["metrics"] for row in report["queries"] if row["query_id"] == query_id)


def test_ndcg_uses_graded_discounted_gain_and_keeps_partial_matches():
    catalog = dataset()
    report = evaluate(catalog, run(catalog, [ranked(item_ids=["c", "b", "a", "unjudged", "d"])]))
    metrics = query_metrics(report)
    ideal = 7 + 3 / math.log2(3) + 1 / math.log2(4)
    observed = 1 + 3 / math.log2(3) + 7 / math.log2(4)

    assert report["primary_metric"] == "ndcg@10"
    for cutoff in (5, 10, 20):
        assert metrics[f"ndcg@{cutoff}"] == pytest.approx(observed / ideal)
    assert metrics["precision@10"] == pytest.approx(0.2)
    assert metrics["judged_recall@100"] == 1.0
    assert metrics["judged_recall@200"] == 1.0
    assert metrics["unjudged_rate@10"] == pytest.approx(1 / 5)
    assert metrics["mrr@10_exact"] is None
    assert metrics["hit_rate@10_exact"] is None
    assert metrics["abstention_correct"] is None
    assert metrics["error_rate"] == 0.0


def test_short_results_use_fixed_precision_denominator_and_actual_unjudged_denominator():
    catalog = dataset()
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=["a", "unjudged"])])))

    assert metrics["precision@10"] == pytest.approx(1 / 10)
    assert metrics["judged_recall@100"] == pytest.approx(1 / 2)
    assert metrics["unjudged_rate@10"] == pytest.approx(1 / 2)
    assert metrics["ndcg@10"] == pytest.approx(7 / (7 + 3 / math.log2(3) + 1 / 2))


def test_bounded_page_scores_at_100_without_claiming_catalog_exhaustion():
    payload = dataset_payload()
    fillers = [f"کالا-{index}" for index in range(650)]
    payload["products"].extend({"item_id": item, "title": item} for item in fillers)
    catalog = Dataset.model_validate(payload)
    bounded = {
        **run_payload(catalog, [ranked(item_ids=["a", *fillers[:99]], exhausted=False)]),
        "result_scope": "bounded_candidates",
        "depth": 100,
    }
    capture = Run.model_validate(bounded)
    report = evaluate(catalog, capture)
    assert report["result_scope"] == "bounded_candidates"
    assert query_metrics(report)["judged_recall@100"] == pytest.approx(1 / 2)
    assert query_metrics(report)["judged_recall@200"] is None
    with pytest.raises(ValidationError, match="cannot certify exhaustion"):
        Run.model_validate({**bounded, "queries": [ranked()]})
    with pytest.raises(ValidationError, match="at least 200"):
        Run.model_validate({**bounded, "result_scope": "retrieval_depth"})

    empty = Run.model_validate({**bounded, "queries": [ranked(item_ids=[], exhausted=False)]})
    assert compare(catalog, empty, capture)["delta"]["macro"]["ndcg@10"] > 0


def test_exact_intent_requires_grade_three_fulfillment():
    catalog = dataset([query(intent="exact")])
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=["b", "c", "a"])])))

    assert metrics["mrr@10_exact"] == pytest.approx(1 / 3)
    assert metrics["hit_rate@10_exact"] == 1.0


def test_exact_intent_grade_two_does_not_count_as_exact_hit():
    catalog = dataset([query(intent="exact")])
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=["b", "c"])])))

    assert metrics["precision@10"] == pytest.approx(0.1)
    assert metrics["mrr@10_exact"] == 0.0
    assert metrics["hit_rate@10_exact"] == 0.0


def test_hard_constraint_violation_overrides_grade_for_all_relevance_metrics():
    catalog = dataset(
        [
            query(
                intent="exact",
                judgments=[
                    judgment("a", 3, constraint_violation=True),
                    judgment("b", 3),
                    judgment("c", 1),
                    judgment("d", 0),
                ],
            )
        ]
    )
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=["a", "b"])])))

    assert metrics["ndcg@10"] == pytest.approx((7 / math.log2(3)) / (7 + 1 / math.log2(3)))
    assert metrics["precision@10"] == pytest.approx(0.1)
    assert metrics["judged_recall@100"] == 1.0
    assert metrics["mrr@10_exact"] == pytest.approx(1 / 2)
    assert metrics["top1_constraint_violation"] == 1.0
    assert metrics["unjudged_rate@10"] == 0.0


def test_metric_cutoffs_apply_to_rank_not_number_of_judged_items():
    payload = dataset_payload()
    product_ids = [f"p{index:03}" for index in range(200)]
    payload["products"] = [{"item_id": item_id, "title": item_id} for item_id in product_ids]
    payload["queries"] = [
        query(judgments=[judgment(product_ids[99], 3), judgment(product_ids[199], 2)])
    ]
    catalog = Dataset.model_validate(payload)
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=product_ids)])))

    assert metrics["ndcg@20"] == 0.0
    assert metrics["precision@10"] == 0.0
    assert metrics["judged_recall@100"] == pytest.approx(1 / 2)
    assert metrics["judged_recall@200"] == 1.0
    assert metrics["unjudged_rate@10"] == 1.0


def test_ndcg_cutoffs_include_only_results_at_or_before_the_cutoff():
    payload = dataset_payload()
    fillers = [f"filler-{index}" for index in range(9)]
    payload["products"].extend({"item_id": item_id, "title": item_id} for item_id in fillers)
    catalog = Dataset.model_validate(payload)
    returned = fillers[:5] + ["a"] + fillers[5:] + ["b"]
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=returned)])))
    ideal = 7 + 3 / math.log2(3) + 1 / math.log2(4)

    assert metrics["ndcg@5"] == 0.0
    assert metrics["ndcg@10"] == pytest.approx((7 / math.log2(7)) / ideal)
    assert metrics["ndcg@20"] == pytest.approx((7 / math.log2(7) + 3 / math.log2(12)) / ideal)
    assert metrics["precision@10"] == pytest.approx(1 / 10)
    assert metrics["unjudged_rate@10"] == pytest.approx(9 / 10)


def test_exact_target_beyond_rank_ten_is_not_an_exact_hit():
    payload = dataset_payload([query(intent="exact")])
    fillers = [f"filler-{index}" for index in range(10)]
    payload["products"].extend({"item_id": item_id, "title": item_id} for item_id in fillers)
    catalog = Dataset.model_validate(payload)
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=fillers + ["a"])])))

    assert metrics["mrr@10_exact"] == 0.0
    assert metrics["hit_rate@10_exact"] == 0.0
    assert metrics["judged_recall@100"] == pytest.approx(1 / 2)


@pytest.mark.parametrize("returned,expected", [([], 1.0), (["d"], 0.0)])
def test_no_relevant_queries_measure_abstention_and_exclude_relevance_denominators(
    returned, expected
):
    catalog = dataset([query(expected_outcome="no_relevant", judgments=[judgment("d", 0)])])
    metrics = query_metrics(evaluate(catalog, run(catalog, [ranked(item_ids=returned)])))

    assert metrics["abstention_correct"] == expected
    for name in ("ndcg@5", "ndcg@10", "ndcg@20", "judged_recall@100", "judged_recall@200"):
        assert metrics[name] is None
    assert metrics["precision@10"] == 0.0
    assert metrics["unjudged_rate@10"] == 0.0
    assert metrics["error_rate"] == 0.0


def test_failed_queries_remain_in_applicable_metric_denominators():
    catalog = dataset(
        [
            query("success", intent="exact"),
            query("failure", intent="exact"),
            query("abstention", expected_outcome="no_relevant", judgments=[judgment("d", 0)]),
        ]
    )
    report = evaluate(
        catalog,
        run(
            catalog,
            [
                ranked("success"),
                ranked("failure", [], status="error", exhausted=False, error="timeout"),
                ranked("abstention", [], status="error", exhausted=False, error="timeout"),
            ],
        ),
    )
    failed = query_metrics(report, "failure")
    abstention = query_metrics(report, "abstention")

    for name in (
        "ndcg@10",
        "precision@10",
        "judged_recall@100",
        "mrr@10_exact",
        "hit_rate@10_exact",
    ):
        assert failed[name] == 0.0
    assert failed["error_rate"] == 1.0
    assert failed["abstention_correct"] is None
    assert abstention["abstention_correct"] == 0.0
    assert abstention["ndcg@10"] is None
    assert abstention["mrr@10_exact"] is None
    assert report["aggregate"]["macro"]["ndcg@10"] == pytest.approx(1 / 2)
    assert report["aggregate"]["macro"]["mrr@10_exact"] == pytest.approx(1 / 2)
    assert report["aggregate"]["macro"]["error_rate"] == pytest.approx(2 / 3)


def test_macro_declared_weighting_slices_and_splits_have_independent_denominators():
    catalog = dataset(
        [
            query("good", slices=["shared", "good-only"], traffic_weight=1.0),
            query("bad", slices=["shared", "bad-only"], split="test", traffic_weight=3.0),
        ]
    )
    report = evaluate(catalog, run(catalog, [ranked("good"), ranked("bad", ["d"])]))

    assert report["aggregate"]["macro"]["ndcg@10"] == pytest.approx(0.5)
    assert report["aggregate"]["declared_weighted"]["ndcg@10"] == pytest.approx(0.25)
    assert report["aggregate"]["macro"]["precision@10"] == pytest.approx(0.1)
    assert report["aggregate"]["declared_weighted"]["precision@10"] == pytest.approx(0.05)
    assert report["slices"]["shared"] == report["aggregate"]
    assert report["slices"]["good-only"]["macro"]["ndcg@10"] == 1.0
    assert report["slices"]["bad-only"]["macro"]["ndcg@10"] == 0.0
    assert report["splits"]["dev"]["macro"]["ndcg@10"] == 1.0
    assert report["splits"]["test"]["macro"]["ndcg@10"] == 0.0
    assert report["aggregate"]["macro"]["mrr@10_exact"] is None


def test_inapplicable_metrics_do_not_dilute_weighted_or_macro_averages():
    catalog = dataset(
        [
            query("relevant", traffic_weight=1.0),
            query(
                "absent",
                expected_outcome="no_relevant",
                judgments=[judgment("d", 0)],
                traffic_weight=9.0,
            ),
        ]
    )
    report = evaluate(catalog, run(catalog, [ranked("relevant"), ranked("absent", [])]))

    for summary in (report["aggregate"]["macro"], report["aggregate"]["declared_weighted"]):
        assert summary["ndcg@10"] == 1.0
        assert summary["judged_recall@100"] == 1.0
        assert summary["abstention_correct"] == 1.0
        assert summary["mrr@10_exact"] is None
    assert report["aggregate"]["macro"]["precision@10"] == pytest.approx(0.1)
    assert report["aggregate"]["declared_weighted"]["precision@10"] == pytest.approx(0.02)


def test_compare_reports_candidate_minus_baseline_with_matching_queries():
    catalog = dataset([query("q1"), query("q2", traffic_weight=3.0)])
    baseline = run(catalog, [ranked("q1"), ranked("q2", ["d"])])
    candidate = run(catalog, [ranked("q2"), ranked("q1")])
    report = compare(catalog, baseline, candidate)

    assert report["baseline"] == evaluate(catalog, baseline)
    assert report["candidate"] == evaluate(catalog, candidate)
    assert report["delta"]["macro"]["ndcg@10"] == pytest.approx(0.5)
    assert report["delta"]["declared_weighted"]["ndcg@10"] == pytest.approx(0.75)
    assert report["delta"]["macro"]["mrr@10_exact"] is None


def test_catalog_digest_covers_text_judgments_and_order_but_not_dictionary_key_order():
    payload = dataset_payload()
    original = Dataset.model_validate(payload)
    reordered_keys = Dataset.model_validate(dict(reversed(list(payload.items()))))
    assert digest(original) == digest(reordered_keys)

    changed = copy.deepcopy(payload)
    changed["products"][0]["title"] = "عنوان ویرایش‌شده"
    assert digest(original) != digest(Dataset.model_validate(changed))
    changed = copy.deepcopy(payload)
    changed["queries"][0]["judgments"][0]["grade"] = 2
    assert digest(original) != digest(Dataset.model_validate(changed))
    changed = copy.deepcopy(payload)
    changed["products"].reverse()
    assert digest(original) != digest(Dataset.model_validate(changed))


def test_reviewing_labels_and_versioning_preserves_captured_run_context():
    original = dataset()
    captured = run(original)
    changed = original.model_dump(mode="json")
    changed["version"] = "reviewed-2"
    changed["queries"][0]["judgments"][0].update(
        grade=2, assessor="second-reviewer", notes="Reviewed independently"
    )
    reviewed = Dataset.model_validate(changed)

    assert digest(reviewed) != digest(original)
    assert context_digest(reviewed) == context_digest(original)
    validate_run(reviewed, captured)


@pytest.mark.parametrize(
    "path,value",
    [
        (("products", 0, "title"), "کالای جدید"),
        (("catalog_revision",), "catalog-2"),
        (("queries", 0, "text"), "گوشی اپل"),
        (("queries", 0, "filters"), {"brand": "Samsung"}),
        (("evaluation_time",), "2026-11-17T00:00:00Z"),
        (("tenant_id",), "tenant-2"),
        (("source_id",), "source-2"),
    ],
)
def test_capture_fingerprint_rejects_changes_to_search_inputs(path, value):
    original = dataset()
    changed = original.model_dump(mode="json")
    target = changed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    modified = Dataset.model_validate(changed)

    assert context_digest(modified) != context_digest(original)
    with pytest.raises(ValueError):
        validate_run(modified, run(original))


@pytest.mark.parametrize("grade", [-1, 4, True, 1.0])
def test_grades_are_strict_integers_in_the_declared_range(grade):
    with pytest.raises(ValidationError):
        dataset([query(judgments=[judgment("a", grade)])])


def test_reviewed_judgments_require_assessor_identity():
    with pytest.raises(ValidationError, match="assessor"):
        dataset([query(judgments=[judgment("a", 3, assessor=None)])])


@pytest.mark.parametrize(
    "queries",
    [
        [query(), query()],
        [query(judgments=[judgment("missing", 3)])],
        [query(judgments=[judgment("a", 3), judgment("a", 2)])],
        [query(slices=["duplicate", "duplicate"])],
        [query("dev", family_id="shared"), query("test", family_id="shared", split="test")],
        [query(expected_outcome="no_relevant")],
        [query(judgments=[judgment("a", 1)])],
        [query(intent="exact", judgments=[judgment("a", 2)])],
    ],
)
def test_dataset_rejects_invalid_references_split_leakage_and_incoherent_labels(queries):
    with pytest.raises(ValidationError):
        dataset(queries)


def test_dataset_rejects_duplicate_catalog_items():
    payload = dataset_payload()
    payload["products"].append(payload["products"][0])
    with pytest.raises(ValidationError, match="duplicate"):
        Dataset.model_validate(payload)


@pytest.mark.parametrize(
    "changes",
    [
        {"context_sha256": "sha256:" + "0" * 64},
        {"tenant_id": "another-tenant"},
        {"source_id": "another-source"},
        {"queries": [ranked("unknown")]},
        {"queries": [ranked(item_ids=["missing"])]},
        {"queries": [ranked(item_ids=[], status="not_run", exhausted=False)]},
    ],
)
def test_scoring_rejects_mismatched_or_unexecuted_runs(changes):
    catalog = dataset()
    payload = {**run_payload(catalog), **changes}
    candidate = Run.model_validate(payload)
    with pytest.raises(ValueError):
        evaluate(catalog, candidate)


def test_run_requires_all_dataset_queries_even_if_missing_query_would_have_failed():
    catalog = dataset([query("q1"), query("q2")])
    partial = run(catalog, [ranked("q1")])
    with pytest.raises(ValueError, match="every dataset query"):
        validate_run(catalog, partial)


@pytest.mark.parametrize(
    "changes",
    [
        {"depth": 199},
        {"depth": True},
        {"queries": [ranked(item_ids=["a", "a"])]},
        {"queries": [ranked(), ranked()]},
        {"queries": [ranked(exhausted=False)]},
        {"queries": [ranked(item_ids=[str(index) for index in range(201)])]},
        {"queries": [ranked(status="error", error="timeout")]},
        {"queries": [ranked(error="unexpected error")]},
        {"queries": [ranked(item_ids=[], status="error", exhausted=False)]},
    ],
)
def test_run_rejects_duplicate_truncated_and_incoherent_results(changes):
    catalog = dataset()
    with pytest.raises(ValidationError):
        Run.model_validate({**run_payload(catalog), **changes})


def test_review_pack_is_deterministic_and_contains_candidates_without_seed_labels():
    catalog = dataset([query("q1"), query("q2", text="سامسونگ", split="test")])
    exported = review_pack(catalog)

    def keys(value):
        if isinstance(value, dict):
            return set(value).union(*(keys(child) for child in value.values()))
        if isinstance(value, list):
            return set().union(*(keys(child) for child in value))
        return set()

    assert exported == review_pack(catalog)
    assert exported["dataset_sha256"] == digest(catalog)
    assert {row["query_id"] for row in exported["queries"]} == {"q1", "q2"}
    for row in exported["queries"]:
        assert {product["item_id"] for product in row["candidates"]} == {"a", "b", "c", "d"}
        assert all(product["title"] for product in row["candidates"])
    assert not keys(exported).intersection(
        {
            "grade",
            "constraint_violation",
            "review_status",
            "assessor",
            "notes",
            "expected_outcome",
            "engine",
            "engine_revision",
        }
    )


def test_review_import_updates_drafts_in_a_new_version_without_mutating_source():
    catalog = dataset(
        [
            query(
                judgments=[
                    judgment("a", 3, review_status="draft", assessor=None),
                    judgment("b", 2, review_status="draft", assessor=None),
                ]
            )
        ]
    )
    submission = ReviewSubmission.model_validate(
        {
            "dataset_sha256": digest(catalog),
            "reviews": [
                {
                    "query_id": "q1",
                    "item_id": "a",
                    "grade": 3,
                    "constraint_violation": False,
                    "assessor": "human-1",
                }
            ],
        }
    )
    reviewed = apply_review(catalog, submission, "reviewed-2")

    assert reviewed.version == "reviewed-2"
    assert reviewed.queries[0].judgments[0].review_status == "reviewed"
    assert reviewed.queries[0].judgments[0].assessor == "human-1"
    assert reviewed.queries[0].judgments[1].review_status == "draft"
    assert catalog.version == "1"
    assert catalog.queries[0].judgments[0].review_status == "draft"
    assert context_digest(reviewed) == context_digest(catalog)


@pytest.mark.parametrize(
    "invalid", ["fingerprint", "duplicate", "query", "item", "overwrite", "version"]
)
def test_review_import_rejects_invalid_or_silent_overwrite_submissions(invalid):
    catalog = dataset()
    pair = {
        "query_id": "q1",
        "item_id": "a",
        "grade": 3,
        "constraint_violation": False,
        "assessor": "catalog-reviewer",
    }
    payload = {"dataset_sha256": digest(catalog), "reviews": [pair]}
    version = "reviewed-2"
    if invalid == "fingerprint":
        payload["dataset_sha256"] = "sha256:" + "0" * 64
    elif invalid == "duplicate":
        payload["reviews"].append(dict(pair))
    elif invalid == "query":
        pair["query_id"] = "unknown"
    elif invalid == "item":
        pair["item_id"] = "unknown"
    elif invalid == "overwrite":
        pair["grade"] = 2
    else:
        version = catalog.version
    with pytest.raises(ValueError):
        apply_review(catalog, ReviewSubmission.model_validate(payload), version)


def invoke_cli(*arguments):
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    return subprocess.run(
        [sys.executable, "-m", "search_platform.evaluation", *(str(arg) for arg in arguments)],
        capture_output=True,
        text=True,
        env=environment,
        timeout=15,
        check=False,
    )


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_cli_validates_templates_scores_and_preserves_existing_evidence(tmp_path):
    catalog = dataset()
    dataset_file = tmp_path / "dataset.json"
    template_file = tmp_path / "template.json"
    run_file = tmp_path / "run.json"
    report_file = tmp_path / "report.json"
    write_json(dataset_file, catalog.model_dump(mode="json"))

    result = invoke_cli("validate", dataset_file)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["dataset_sha256"] == digest(catalog)
    result = invoke_cli("template", dataset_file, "--output", template_file)
    assert result.returncode == 0, result.stderr
    template = Run.model_validate_json(template_file.read_text(encoding="utf-8"))
    assert template.context_sha256 == context_digest(catalog)
    assert template.queries[0].status == "not_run"

    result = invoke_cli("evaluate", dataset_file, template_file, "--output", report_file)
    assert result.returncode == 2
    assert not report_file.exists()

    write_json(run_file, run(catalog).model_dump(mode="json"))
    result = invoke_cli("evaluate", dataset_file, run_file, "--output", report_file)
    assert result.returncode == 0, result.stderr
    original_report = report_file.read_text(encoding="utf-8")
    assert json.loads(original_report)["aggregate"]["macro"]["ndcg@10"] == 1.0
    result = invoke_cli("evaluate", dataset_file, run_file, "--output", report_file)
    assert result.returncode == 2
    assert report_file.read_text(encoding="utf-8") == original_report


def test_cli_comparison_and_blind_review_exports(tmp_path):
    catalog = dataset()
    dataset_file = tmp_path / "dataset.json"
    run_file = tmp_path / "run.json"
    comparison_file = tmp_path / "comparison.json"
    review_file = tmp_path / "review.json"
    write_json(dataset_file, catalog.model_dump(mode="json"))
    write_json(run_file, run(catalog).model_dump(mode="json"))

    result = invoke_cli(
        "evaluate", dataset_file, run_file, "--baseline", run_file, "--output", comparison_file
    )
    assert result.returncode == 0, result.stderr
    comparison = json.loads(comparison_file.read_text(encoding="utf-8"))
    assert comparison["delta"]["macro"]["ndcg@10"] == 0.0
    result = invoke_cli("review-pack", dataset_file, "--output", review_file)
    assert result.returncode == 0, result.stderr
    assert json.loads(review_file.read_text(encoding="utf-8")) == review_pack(catalog)


@pytest.mark.parametrize("raw", ['{"key": 1, "key": 2}', '{"key": NaN}', '{"key": Infinity}'])
def test_cli_rejects_ambiguous_or_nonfinite_json(raw, tmp_path):
    dataset_file = tmp_path / "invalid.json"
    dataset_file.write_text(raw, encoding="utf-8")
    result = invoke_cli("validate", dataset_file)

    assert result.returncode == 2
    assert result.stderr
    assert not result.stdout
