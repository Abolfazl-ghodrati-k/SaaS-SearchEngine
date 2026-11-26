"""Blind seed-label review and explicit, non-adjudicating label import."""

import hashlib
from typing import Any

from pydantic import Field

from search_platform.evaluation.contracts import (
    Contract,
    Dataset,
    Digest,
    Grade,
    Identifier,
    Judgment,
    Text,
    digest,
)


class ReviewedPair(Contract):
    query_id: Identifier
    item_id: Identifier
    grade: Grade
    constraint_violation: bool
    assessor: Identifier
    notes: Text | None = None


class ReviewSubmission(Contract):
    dataset_sha256: Digest
    reviews: list[ReviewedPair] = Field(min_length=1)


def review_pack(dataset: Dataset) -> dict[str, Any]:
    fingerprint = digest(dataset)
    products = {product.item_id: product.model_dump(mode="json") for product in dataset.products}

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
                        (j.item_id for j in query.judgments),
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
        labels = {j["item_id"]: j for j in query["judgments"]}
        labels.update(
            {
                item_id: judgment.model_dump(mode="json")
                for item_id, judgment in replacements.get(query["query_id"], {}).items()
            }
        )
        query["judgments"] = list(labels.values())
    return Dataset.model_validate(document)
