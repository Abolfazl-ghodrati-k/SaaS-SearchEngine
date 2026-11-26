"""Pending relevance collections support capture and review without premature scores."""

import pytest
from pydantic import ValidationError
from test_relevance_evaluation import dataset_payload, judgment, query, ranked, run

from search_platform.evaluation.contracts import Dataset, context_digest, digest, validate_run
from search_platform.evaluation.metrics import compare, evaluate


def collection(queries, *, schema_version="1.1", origin="approved_catalog"):
    return Dataset.model_validate(
        {**dataset_payload(queries), "schema_version": schema_version, "origin": origin}
    )


@pytest.mark.parametrize("labels", [[], [judgment("a", 2)]])
def test_pending_dataset_can_validate_a_capture_but_cannot_be_scored(labels):
    catalog = collection(
        [
            query(
                "private-query-id",
                text="private-query-text",
                intent="exact",
                expected_outcome="unreviewed",
                judgments=labels,
            )
        ]
    )
    captured = run(catalog, [ranked("private-query-id")])

    validate_run(catalog, captured)
    with pytest.raises(
        ValueError, match="^cannot score a collection with unreviewed query outcomes$"
    ):
        evaluate(catalog, captured)
    with pytest.raises(
        ValueError, match="^cannot score a collection with unreviewed query outcomes$"
    ):
        compare(catalog, captured, captured)


def test_legacy_collection_rejects_pending_outcome():
    with pytest.raises(ValidationError, match="require dataset schema 1.1"):
        collection([query(expected_outcome="unreviewed")], schema_version="1.0")


@pytest.mark.parametrize("outcome", ["relevant", "no_relevant"])
def test_completed_outcomes_require_judgments(outcome):
    with pytest.raises(ValidationError, match="completed outcomes require at least one judgment"):
        collection([query(expected_outcome=outcome, judgments=[])])


def test_pending_outcome_still_validates_catalog_references():
    with pytest.raises(ValidationError, match="frozen catalog"):
        collection([query(expected_outcome="unreviewed", judgments=[judgment("unknown", 2)])])


def test_capture_context_survives_partial_labels_and_completed_outcome():
    pending = collection([query(intent="exact", expected_outcome="unreviewed", judgments=[])])
    captured = run(pending)
    partial_document = pending.model_dump(mode="json")
    partial_document["version"] = "partial-2"
    partial_document["queries"][0]["judgments"] = [judgment("a", 2)]
    partial = Dataset.model_validate(partial_document)
    completed_document = partial.model_dump(mode="json")
    completed_document["version"] = "adjudicated-3"
    completed_document["queries"][0].update(
        expected_outcome="relevant", judgments=[judgment("a", 3, assessor="adjudicator")]
    )
    completed = Dataset.model_validate(completed_document)

    assert context_digest(pending) == context_digest(partial) == context_digest(completed)
    assert len({digest(pending), digest(partial), digest(completed)}) == 3
    validate_run(partial, captured)
    report = evaluate(completed, captured)
    assert report["schema_version"] == "1.0"
    assert report["aggregate"]["macro"]["mrr@10_exact"] == 1.0


@pytest.mark.parametrize(
    "schema_version,origin",
    [("1.0", "approved_catalog"), ("1.1", "synthetic"), ("1.1", "approved_catalog")],
)
def test_draft_judgments_remain_scorable_only_under_the_legacy_or_synthetic_contract(
    schema_version, origin
):
    catalog = collection(
        [query(judgments=[judgment("a", 3, review_status="draft", assessor=None)])],
        schema_version=schema_version,
        origin=origin,
    )
    captured = run(catalog)

    if schema_version == "1.1" and origin == "approved_catalog":
        with pytest.raises(
            ValueError, match="^approved catalog scoring requires human-reviewed judgments$"
        ):
            evaluate(catalog, captured)
        with pytest.raises(
            ValueError, match="^approved catalog scoring requires human-reviewed judgments$"
        ):
            compare(catalog, captured, captured)
    else:
        report = evaluate(catalog, captured)
        assert report["counts"]["reviewed_judgments"] == 0
        assert report["aggregate"]["macro"]["ndcg@10"] == 1.0
