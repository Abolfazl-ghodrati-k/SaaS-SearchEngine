"""Family and stratum sampling guarantees for paired offline uncertainty."""

import copy

import pytest
from test_relevance_evaluation import dataset_payload, judgment, query, ranked, run_payload

from search_platform.evaluation.contracts import Dataset, Run
from search_platform.pilot.uncertainty import paired_uncertainty


def collection(queries, **changes):
    return Dataset.model_validate(dataset_payload(queries) | changes)


def relevant(query_id, **changes):
    return query(query_id, judgments=[judgment("a", 3)], **changes)


def capture(dataset, successful_ids, *, errors=(), run_id="capture"):
    rows = [
        ranked(
            q.query_id,
            item_ids=[],
            status="error",
            exhausted=False,
            error="synthetic_failure",
        )
        if q.query_id in errors
        else ranked(q.query_id, item_ids=["a"] if q.query_id in successful_ids else [])
        for q in dataset.queries
    ]
    return Run.model_validate(run_payload(dataset, rows) | {"run_id": run_id})


def test_family_members_resample_together_and_fixed_seed_reproduces_report():
    queries = [relevant(f"a-{i}", family_id="positive") for i in range(20)] + [
        relevant(f"b-{i}", family_id="negative") for i in range(20)
    ]
    data = collection(queries)
    baseline = capture(data, {q.query_id for q in data.queries if q.family_id == "negative"})
    candidate = capture(data, {q.query_id for q in data.queries if q.family_id == "positive"})
    report = paired_uncertainty(data, baseline, candidate, resamples=500, seed=19)
    assert report == paired_uncertainty(data, baseline, candidate, resamples=500, seed=19)
    assert report["overall"]["query_count"] == 40
    assert report["overall"]["family_count"] == 2
    assert report["overall"]["estimate"] == 0
    assert report["overall"]["lower"] == -1
    assert report["overall"]["upper"] == 1
    assert report["release_ready"] is False


def test_fixed_stratum_mass_cannot_change_when_single_family_strata_resample():
    data = collection(
        [
            relevant("dev-1", family_id="dev-family", split="dev"),
            relevant("dev-2", family_id="dev-family", split="dev"),
            relevant("test-1", family_id="test-family", split="test"),
        ]
    )
    baseline = capture(data, {"test-1"})
    candidate = capture(data, {"dev-1", "dev-2"})
    report = paired_uncertainty(
        data, baseline, candidate, resamples=100, stratum_weights={"dev": 3.0, "test": 1.0}
    )
    interval = report["overall"]
    assert report["stratum_weights"] == {"dev": 0.75, "test": 0.25}
    assert interval["estimate"] == interval["lower"] == interval["upper"] == 0.5
    assert len(interval["limitations"]) == 2
    assert all("one family" in message for message in interval["limitations"])


def test_declared_query_weights_are_kept_inside_family_without_overflow():
    data = collection(
        [
            relevant("positive", family_id="one", traffic_weight=1e308),
            relevant("negative", family_id="one", traffic_weight=1e308),
        ]
    )
    report = paired_uncertainty(
        data, capture(data, {"negative"}), capture(data, {"positive"}), resamples=100
    )
    assert report["overall"]["estimate"] == 0
    weighted = collection(
        [
            relevant("positive", family_id="one", traffic_weight=1.0),
            relevant("negative", family_id="one", traffic_weight=3.0),
        ]
    )
    result = paired_uncertainty(
        weighted,
        capture(weighted, {"negative"}),
        capture(weighted, {"positive"}),
        resamples=100,
    )
    assert result["overall"]["estimate"] == pytest.approx(-0.5)


def test_failures_on_relevant_queries_stay_in_delta_and_abstention_is_separate():
    data = collection(
        [
            relevant("relevant"),
            query("empty", expected_outcome="no_relevant", judgments=[judgment("a", 0)]),
        ]
    )
    baseline = capture(data, {"relevant"})
    candidate = capture(data, set(), errors={"relevant"})
    report = paired_uncertainty(data, baseline, candidate, resamples=100)
    assert report["ndcg_applicable_queries"] == 1
    assert report["excluded_no_relevant_queries"] == 1
    assert report["candidate_failed_queries"] == 1
    assert report["overall"]["estimate"] == -1


def test_critical_slices_have_fixed_conditional_masses_and_independent_seeds():
    data = collection(
        [
            relevant("dev-in", split="dev", slices=["critical"]),
            relevant("dev-out", split="dev", slices=["other"]),
            relevant("test-in", split="test", slices=["critical"]),
        ]
    )
    baseline = capture(data, {"test-in"})
    candidate = capture(data, {"dev-in", "dev-out"})
    overall = paired_uncertainty(data, baseline, candidate, resamples=100, seed=4)
    with_slices = paired_uncertainty(
        data, baseline, candidate, resamples=100, seed=4, critical_slices=["critical"]
    )
    assert overall["overall"] == with_slices["overall"]
    critical = with_slices["critical_slices"]["critical"]
    assert critical["query_count"] == critical["family_count"] == 2
    assert critical["estimate"] == 0
    assert critical["strata"]["dev"]["fixed_mass"] == pytest.approx(0.5)
    assert critical["strata"]["test"]["fixed_mass"] == pytest.approx(0.5)
    declared = paired_uncertainty(
        data,
        baseline,
        candidate,
        resamples=100,
        critical_slices=["critical"],
        stratum_weights={"dev": 3.0, "test": 1.0},
    )
    # The critical slice contains half of dev's declared query weight and all
    # of test's: (0.75 * 0.5) : (0.25 * 1) = 0.6 : 0.4.
    conditioned = declared["critical_slices"]["critical"]
    assert conditioned["strata"]["dev"]["fixed_mass"] == pytest.approx(0.6)
    assert conditioned["strata"]["test"]["fixed_mass"] == pytest.approx(0.4)
    assert conditioned["estimate"] == pytest.approx(0.2)


def test_all_no_relevant_cells_report_null_intervals_without_fabricated_ndcg():
    data = collection(
        [query("empty", expected_outcome="no_relevant", judgments=[judgment("a", 0)])]
    )
    report = paired_uncertainty(
        data, capture(data, set()), capture(data, set()), resamples=100, critical_slices=["persian"]
    )
    assert report["overall"]["estimate"] is None
    assert report["overall"]["lower"] is None
    assert report["critical_slices"]["persian"]["upper"] is None
    assert report["stratum_weights"] == {}


@pytest.mark.parametrize(
    "options",
    [
        {"resamples": 99},
        {"resamples": 10001},
        {"resamples": True},
        {"seed": True},
        {"seed": 2**63},
        {"confidence": float("nan")},
        {"confidence": 1},
        {"critical_slices": "persian"},
        {"critical_slices": ["unknown"]},
        {"critical_slices": ["persian", "persian"]},
        {"stratum_weights": {}},
        {"stratum_weights": {"dev": 0.0}},
        {"stratum_weights": {"dev": float("inf")}},
    ],
)
def test_invalid_or_unbounded_plan_options_fail(options):
    data = collection([relevant("q")])
    run = capture(data, {"q"})
    with pytest.raises(ValueError):
        paired_uncertainty(data, run, run, **options)


def test_plan_family_draw_budget_is_finite():
    data = collection([relevant(f"q-{number}") for number in range(501)])
    run = capture(data, set())
    with pytest.raises(ValueError, match="family-resampling budget"):
        paired_uncertainty(data, run, run, resamples=10000)


def test_paired_inputs_must_match_retrieval_context_and_depth():
    data = collection([relevant("q")])
    run = capture(data, {"q"})
    other = run.model_copy(update={"depth": 201})
    with pytest.raises(ValueError, match="depth"):
        paired_uncertainty(data, run, other, resamples=100)
    other = run.model_copy(update={"context_sha256": "sha256:" + "f" * 64})
    with pytest.raises(ValueError, match="retrieval-context"):
        paired_uncertainty(data, run, other, resamples=100)


def test_real_catalog_requires_reviewed_human_labels_even_under_automated_override():
    payload = dataset_payload([relevant("q")])
    payload.update(origin="approved_catalog", schema_version="1.1")
    payload["queries"][0]["judgments"][0]["review_status"] = "draft"
    data = Dataset.model_validate(payload)
    with pytest.raises(ValueError, match="human"):
        paired_uncertainty(data, capture(data, set()), capture(data, {"q"}), resamples=100)
    automated = copy.deepcopy(payload)
    automated["queries"][0]["judgments"][0].update(
        review_status="reviewed", assessor_kind="automated"
    )
    data = Dataset.model_validate(automated)
    with pytest.raises(ValueError, match="human"):
        paired_uncertainty(
            data,
            capture(data, set()),
            capture(data, {"q"}),
            resamples=100,
            allow_automated=True,
        )


def test_real_catalog_requires_explicit_provenance_and_accepts_reviewed_human_data():
    payload = dataset_payload([relevant("q")])
    payload.update(origin="approved_catalog", schema_version="1.1")
    data = Dataset.model_validate(payload)
    with pytest.raises(ValueError, match="human"):
        paired_uncertainty(data, capture(data, set()), capture(data, {"q"}), resamples=100)
    payload["queries"][0]["outcome_assessor_kind"] = "human"
    payload["queries"][0]["judgments"][0]["assessor_kind"] = "human"
    data = Dataset.model_validate(payload)
    report = paired_uncertainty(data, capture(data, set()), capture(data, {"q"}), resamples=100)
    assert report["overall"]["estimate"] == 1
    assert report["release_ready"] is False


def test_extreme_unrepresentable_declared_weights_fail_instead_of_dropping_queries():
    data = collection(
        [relevant("tiny", traffic_weight=1e-308), relevant("large", traffic_weight=1e308)]
    )
    run = capture(data, {"tiny", "large"})
    with pytest.raises(ValueError, match="numeric precision"):
        paired_uncertainty(data, run, run, resamples=100)


def test_unreviewed_outcome_cannot_be_scored_as_a_zero_relevance_case():
    data = collection(
        [query("q", expected_outcome="unreviewed", judgments=[])], schema_version="1.1"
    )
    with pytest.raises(ValueError, match="unreviewed"):
        paired_uncertainty(data, capture(data, set()), capture(data, set()), resamples=100)
