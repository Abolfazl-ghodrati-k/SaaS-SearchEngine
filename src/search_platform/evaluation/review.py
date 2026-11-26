"""Blind candidate review and explicit label and outcome import."""

import hashlib
from collections.abc import Sequence
from typing import Any, Self

from pydantic import Field, model_validator

from search_platform.evaluation.contracts import (
    AssessorKind,
    CompletedOutcome,
    Contract,
    Dataset,
    Digest,
    Grade,
    Identifier,
    Judgment,
    Run,
    Text,
    context_digest,
    digest,
    validate_run,
)

DEFAULT_POOL_DEPTH = 20
MAX_POOL_DEPTH = 200


class CandidatePair(Contract):
    query_id: Identifier
    item_id: Identifier


class CandidateNominations(Contract):
    context_sha256: Digest
    pairs: list[CandidatePair] = Field(min_length=1)


class ReviewedPair(CandidatePair):
    grade: Grade
    constraint_violation: bool
    assessor: Identifier
    assessor_kind: AssessorKind | None = None
    notes: Text | None = None


class ReviewedOutcome(Contract):
    query_id: Identifier
    outcome: CompletedOutcome
    assessor: Identifier
    assessor_kind: AssessorKind | None = None


class ReviewSubmission(Contract):
    dataset_sha256: Digest
    reviews: list[ReviewedPair] = Field(default_factory=list)
    outcomes: list[ReviewedOutcome] = Field(default_factory=list)

    @model_validator(mode="after")
    def has_assessment(self) -> Self:
        if not self.reviews and not self.outcomes:
            raise ValueError("review submission requires labels or explicit query outcomes")
        return self


def review_pack(
    dataset: Dataset,
    *,
    runs: Sequence[Run] = (),
    nominations: CandidateNominations | None = None,
    pool_depth: int = DEFAULT_POOL_DEPTH,
) -> dict[str, Any]:
    if not 1 <= pool_depth <= MAX_POOL_DEPTH:
        raise ValueError(f"review pool depth must be between 1 and {MAX_POOL_DEPTH}")
    fingerprint = digest(dataset)
    products = {product.item_id: product.model_dump(mode="json") for product in dataset.products}
    candidates = {q.query_id: {j.item_id for j in q.judgments} for q in dataset.queries}
    for run in runs:
        validate_run(dataset, run)
        for ranked in run.queries:
            candidates[ranked.query_id].update(ranked.item_ids[:pool_depth])
    if nominations is not None:
        if nominations.context_sha256 != context_digest(dataset):
            raise ValueError("nominations do not match the frozen retrieval-context fingerprint")
        for pair in nominations.pairs:
            if pair.query_id not in candidates or pair.item_id not in products:
                raise ValueError("nominations must belong to the frozen query/catalog collection")
            candidates[pair.query_id].add(pair.item_id)

    def order(value: str) -> str:
        return hashlib.sha256((fingerprint + value).encode("utf-8")).hexdigest()

    return {
        "schema_version": "1.0",
        "dataset_sha256": fingerprint,
        "catalog_revision": dataset.catalog_revision,
        "evaluation_time": dataset.evaluation_time,
        "judgment_guideline_version": dataset.judgment_guideline_version,
        "instructions": (
            "Grade fulfillment: 0 irrelevant, 1 related but does not fulfill intent, "
            "2 relevant substitute, 3 exact or strong fulfillment. "
            "Use the frozen evaluation time and mark hard-constraint violations separately. "
            "Return a separate submission with dataset_sha256 and reviews containing "
            "query_id, item_id, grade, constraint_violation, assessor and optional notes. "
            "Seed grades and engine identities are intentionally withheld. "
            "Keep independent assessor submissions for disagreement/adjudication."
        ),
        "queries": [
            {
                "query_id": query.query_id,
                "text": query.text,
                "filters": query.filters,
                "candidates": [
                    products[item_id]
                    for item_id in sorted(
                        candidates[query.query_id],
                        key=lambda item_id: order(query.query_id + ":" + item_id),
                    )
                ],
            }
            for query in sorted(dataset.queries, key=lambda q: order(q.query_id))
        ],
    }


def apply_review(dataset: Dataset, submission: ReviewSubmission, version: str) -> Dataset:
    if submission.dataset_sha256 != digest(dataset):
        raise ValueError("review submission does not match the frozen dataset fingerprint")
    if version == dataset.version:
        raise ValueError("review import requires a new dataset version")
    pairs = {(pair.query_id, pair.item_id) for pair in submission.reviews}
    if len(pairs) != len(submission.reviews):
        raise ValueError("duplicate review pairs")
    queries = {query.query_id: query for query in dataset.queries}
    outcomes = {entry.query_id: entry for entry in submission.outcomes}
    if len(outcomes) != len(submission.outcomes):
        raise ValueError("duplicate review outcomes")
    for query_id in outcomes:
        if query_id not in queries or queries[query_id].expected_outcome != "unreviewed":
            raise ValueError("outcomes must resolve unreviewed queries in the frozen collection")
    catalog = {product.item_id for product in dataset.products}
    replacements: dict[str, dict[str, Judgment]] = {}
    for pair in submission.reviews:
        if pair.query_id not in queries or pair.item_id not in catalog:
            raise ValueError("review pairs must belong to the frozen query/catalog collection")
        replacement = Judgment(
            item_id=pair.item_id,
            grade=pair.grade,
            constraint_violation=pair.constraint_violation,
            review_status="reviewed",
            assessor=pair.assessor,
            assessor_kind=pair.assessor_kind,
            notes=pair.notes,
        )
        existing = next(
            (j for j in queries[pair.query_id].judgments if j.item_id == pair.item_id), None
        )
        if (
            existing is not None
            and existing.review_status == "reviewed"
            and existing != replacement
        ):
            raise ValueError(
                "reviewed labels cannot be overwritten; adjudicate in a new collection"
            )
        replacements.setdefault(pair.query_id, {})[pair.item_id] = replacement
    document = dataset.model_dump(mode="json")
    document["version"] = version
    for query in document["queries"]:
        query_id = query["query_id"]
        labels = {j["item_id"]: j for j in query["judgments"]}
        labels.update(
            {
                item_id: judgment.model_dump(mode="json")
                for item_id, judgment in replacements.get(query_id, {}).items()
            }
        )
        query["judgments"] = list(labels.values())
        if query_id in outcomes:
            query["expected_outcome"] = outcomes[query_id].outcome
            query["outcome_assessor_kind"] = outcomes[query_id].assessor_kind
    return Dataset.model_validate(document)
