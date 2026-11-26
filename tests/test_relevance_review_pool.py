"""Exercise same-context pooling, blind review, and comparison of captured ranks."""

import json

import pytest
from test_relevance_evaluation import dataset_payload, invoke_cli, query, ranked, run, write_json

from search_platform.evaluation.contracts import Dataset, Run, context_digest, digest
from search_platform.evaluation.metrics import evaluate
from search_platform.evaluation.review import (
    CandidateNominations,
    ReviewSubmission,
    apply_review,
    review_pack,
)


def _collection():
    return Dataset.model_validate(
        {
            **dataset_payload(
                [
                    query("q1", expected_outcome="unreviewed", judgments=[], intent="exact"),
                    query("q2", expected_outcome="unreviewed", judgments=[]),
                ]
            ),
            "schema_version": "1.1",
        }
    )


def test_pool_rejects_wrong_context_unknown_nominations_and_unexecuted_runs():
    catalog = _collection()
    capture = run(catalog, [ranked("q1"), ranked("q2")])
    with pytest.raises(ValueError, match="frozen retrieval-context"):
        review_pack(catalog, runs=[capture.model_copy(update={"context_sha256": "wrong"})])
    with pytest.raises(ValueError, match="unexecuted"):
        review_pack(
            catalog, runs=[run(catalog, [ranked("q1"), {"query_id": "q2", "status": "not_run"}])]
        )

    nominations = CandidateNominations.model_validate(
        {
            "context_sha256": context_digest(catalog),
            "pairs": [{"query_id": "q1", "item_id": "unknown"}],
        }
    )
    with pytest.raises(ValueError, match="frozen query/catalog"):
        review_pack(catalog, nominations=nominations)
    with pytest.raises(ValueError, match="frozen retrieval-context"):
        review_pack(catalog, nominations=nominations.model_copy(update={"context_sha256": "wrong"}))
    with pytest.raises(ValueError, match="pool depth"):
        review_pack(catalog, runs=[capture], pool_depth=201)


def test_cli_pools_two_runs_then_scores_the_frozen_inputs_after_review(tmp_path):
    catalog = _collection()
    baseline = run(catalog, [ranked("q1", ["b", "a", "d"]), ranked("q2", [])])
    candidate = run(catalog, [ranked("q1", ["a", "c", "d"]), ranked("q2", [])]).model_copy(
        update={"engine": "candidate-engine"}
    )
    nominations = CandidateNominations.model_validate(
        {
            "context_sha256": context_digest(catalog),
            "pairs": [
                {"query_id": "q1", "item_id": "a"},
                {"query_id": "q1", "item_id": "unjudged"},
                {"query_id": "q2", "item_id": "d"},
            ],
        }
    )
    inputs = [catalog, baseline, candidate, nominations]
    dataset_file, before_file, after_file, nominations_file = [
        tmp_path / name for name in ("catalog.json", "before.json", "after.json", "manual.json")
    ]
    for file, value in zip([dataset_file, before_file, after_file, nominations_file], inputs):
        write_json(file, value.model_dump(mode="json"))

    validated = invoke_cli("validate", dataset_file)
    assert validated.returncode == 0, validated.stderr
    assert json.loads(validated.stdout)["unreviewed_queries"] == 2
    template_file = tmp_path / "template.json"
    result = invoke_cli("template", dataset_file, "--output", template_file)
    assert result.returncode == 0, result.stderr
    template = Run.model_validate_json(template_file.read_text(encoding="utf-8"))
    assert template.context_sha256 == baseline.context_sha256
    assert all(row.status == "not_run" for row in template.queries)

    pack_file = tmp_path / "assessor.json"
    result = invoke_cli(
        "review-pack",
        dataset_file,
        "--run",
        before_file,
        "--run",
        after_file,
        "--nominations",
        nominations_file,
        "--pool-depth",
        2,
        "--output",
        pack_file,
    )
    assert result.returncode == 0, result.stderr
    exported = pack_file.read_text(encoding="utf-8")
    pack = json.loads(exported)
    assert pack == review_pack(
        catalog, runs=[candidate, baseline], nominations=nominations, pool_depth=2
    )
    assert {
        row["query_id"]: {product["item_id"] for product in row["candidates"]}
        for row in pack["queries"]
    } == {"q1": {"a", "b", "c", "unjudged"}, "q2": {"d"}}
    assert all(
        hidden not in exported
        for hidden in ('"expected_outcome"', '"grade"', baseline.engine, candidate.engine)
    )

    submission_file = tmp_path / "submission.json"
    write_json(
        submission_file,
        {
            "dataset_sha256": pack["dataset_sha256"],
            "reviews": [
                {
                    "query_id": query_id,
                    "item_id": item_id,
                    "grade": grade,
                    "constraint_violation": False,
                    "assessor": "reviewer",
                }
                for query_id, item_id, grade in [("q1", "a", 3), ("q2", "d", 0)]
            ],
            "outcomes": [
                {"query_id": "q1", "outcome": "relevant", "assessor": "reviewer"},
                {"query_id": "q2", "outcome": "no_relevant", "assessor": "reviewer"},
            ],
        },
    )
    reviewed_file = tmp_path / "reviewed.json"
    result = invoke_cli(
        "apply-review", dataset_file, submission_file, "--version", 2, "--output", reviewed_file
    )
    assert result.returncode == 0, result.stderr
    reviewed = Dataset.model_validate_json(reviewed_file.read_text(encoding="utf-8"))
    assert context_digest(reviewed) == context_digest(catalog)
    assert digest(reviewed) != digest(catalog)
    assert [query.expected_outcome for query in reviewed.queries] == ["relevant", "no_relevant"]

    report_file = tmp_path / "comparison.json"
    result = invoke_cli(
        "evaluate",
        reviewed_file,
        after_file,
        "--baseline",
        before_file,
        "--output",
        report_file,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["delta"]["macro"]["ndcg@10"] > 0
    assert report["candidate"]["counts"]["reviewed_judgments"] == 2
    assert report["candidate"]["release_ready"] is False


def test_explicit_outcome_does_not_accept_an_empty_result_as_a_judgment():
    catalog = _collection()
    outcome = {"query_id": "q2", "outcome": "no_relevant", "assessor": "reviewer"}
    submission = ReviewSubmission.model_validate(
        {"dataset_sha256": digest(catalog), "outcomes": [outcome]}
    )
    with pytest.raises(ValueError, match="completed outcomes require at least one judgment"):
        apply_review(catalog, submission, "reviewed-2")
    duplicate = ReviewSubmission.model_validate(
        {"dataset_sha256": digest(catalog), "outcomes": [outcome, outcome]}
    )
    with pytest.raises(ValueError, match="duplicate review outcomes"):
        apply_review(catalog, duplicate, "reviewed-2")


def test_automated_labels_and_outcomes_require_pilot_scoring():
    catalog = _collection()
    identity = {"assessor": "test-rubric", "assessor_kind": "automated"}
    submission = ReviewSubmission.model_validate(
        {
            "dataset_sha256": digest(catalog),
            "reviews": [
                {
                    "query_id": "q1",
                    "item_id": "a",
                    "grade": 3,
                    "constraint_violation": False,
                    **identity,
                },
                {
                    "query_id": "q2",
                    "item_id": "b",
                    "grade": 0,
                    "constraint_violation": False,
                    **identity,
                },
            ],
            "outcomes": [
                {"query_id": "q1", "outcome": "relevant", **identity},
                {"query_id": "q2", "outcome": "no_relevant", **identity},
            ],
        }
    )
    reviewed = apply_review(catalog, submission, "reviewed-pilot")
    capture = run(catalog, [ranked("q1", ["a"]), ranked("q2", [])])
    with pytest.raises(ValueError, match="explicit pilot scoring"):
        evaluate(reviewed, capture)
    report = evaluate(reviewed, capture, allow_automated=True)
    assert report["review_provenance"] == {"automated_judgments": 2, "automated_outcomes": 2}
    assert report["release_ready"] is False
