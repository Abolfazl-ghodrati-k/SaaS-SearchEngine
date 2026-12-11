"""Versioned catalog, judgment and ranked-result exchange contracts."""

import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1, max_length=4096, pattern=r"\S")]
Identifier = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Grade = Annotated[int, Field(strict=True, ge=0, le=3)]
CompletedOutcome = Literal["relevant", "no_relevant"]
AssessorKind = Literal["human", "automated"]
ResultScope = Literal["retrieval_depth", "bounded_candidates"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Product(Contract):
    item_id: Identifier
    title: Text
    attributes: dict[Identifier, Text] = Field(default_factory=dict)


class Judgment(Contract):
    item_id: Identifier
    grade: Grade
    constraint_violation: bool = False
    review_status: Literal["draft", "reviewed"]
    assessor: Identifier | None = None
    assessor_kind: AssessorKind | None = Field(default=None, exclude_if=lambda value: value is None)
    notes: Text | None = None

    @model_validator(mode="after")
    def reviewed_has_assessor(self) -> Self:
        if self.review_status == "reviewed" and self.assessor is None:
            raise ValueError("reviewed judgments require an assessor")
        return self

    @property
    def effective_grade(self) -> int:
        return 0 if self.constraint_violation else self.grade


class Query(Contract):
    query_id: Identifier
    text: Text
    family_id: Identifier
    split: Literal["dev", "test"]
    slices: list[Identifier] = Field(min_length=1)
    intent: Literal["discovery", "exact"]
    expected_outcome: CompletedOutcome | Literal["unreviewed"]
    outcome_assessor_kind: AssessorKind | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    traffic_weight: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1.0
    filters: dict[Identifier, Text] = Field(default_factory=dict)
    judgments: list[Judgment]

    @model_validator(mode="after")
    def coherent_judgments(self) -> Self:
        unique([j.item_id for j in self.judgments], "judgment item IDs")
        unique(self.slices, "query slices")
        if self.expected_outcome == "unreviewed":
            if self.outcome_assessor_kind is not None:
                raise ValueError("only completed outcomes can have an assessor kind")
            return self
        if not self.judgments:
            raise ValueError("completed outcomes require at least one judgment")
        has_relevant = any(j.effective_grade >= 2 for j in self.judgments)
        if has_relevant != (self.expected_outcome == "relevant"):
            raise ValueError("expected_outcome must agree with judged relevant items (grade >=2)")
        if self.intent == "exact" and has_relevant:
            if not any(j.effective_grade == 3 for j in self.judgments):
                raise ValueError("exact-intent queries require a grade-3 fulfillment")
        return self


class Dataset(Contract):
    schema_version: Literal["1.0", "1.1"]
    dataset_id: Identifier
    version: Identifier
    description: Text
    origin: Literal["synthetic", "approved_catalog"]
    catalog_revision: Identifier
    evaluation_time: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")]
    judgment_guideline_version: Identifier
    tenant_id: Identifier
    source_id: Identifier
    products: list[Product] = Field(min_length=1)
    queries: list[Query] = Field(min_length=1)

    @model_validator(mode="after")
    def references_and_splits(self) -> Self:
        datetime.strptime(self.evaluation_time, "%Y-%m-%dT%H:%M:%SZ")
        unique([p.item_id for p in self.products], "catalog item IDs")
        unique([q.query_id for q in self.queries], "query IDs")
        catalog = {p.item_id for p in self.products}
        families: dict[str, str] = {}
        for query in self.queries:
            if self.schema_version == "1.0" and query.expected_outcome == "unreviewed":
                raise ValueError("unreviewed query outcomes require dataset schema 1.1")
            if self.schema_version == "1.0" and (
                query.outcome_assessor_kind is not None
                or any(j.assessor_kind is not None for j in query.judgments)
            ):
                raise ValueError("explicit assessor provenance requires dataset schema 1.1")
            if any(j.item_id not in catalog for j in query.judgments):
                raise ValueError("judgments must refer to the frozen catalog")
            previous = families.setdefault(query.family_id, query.split)
            if previous != query.split:
                raise ValueError("query families cannot cross dev/test splits")
        return self


class RankedQuery(Contract):
    query_id: Identifier
    status: Literal["ok", "error", "not_run"]
    item_ids: list[Identifier] = Field(default_factory=list, max_length=1000)
    exhausted: bool = False
    error: Text | None = None

    @model_validator(mode="after")
    def result_state(self) -> Self:
        unique(self.item_ids, "ranked item IDs")
        if self.status != "ok" and (self.item_ids or self.exhausted):
            raise ValueError("only successful searches may contain results or be exhausted")
        if (self.status == "error") != (self.error is not None):
            raise ValueError("only failed searches require an error description")
        return self


class Run(Contract):
    schema_version: Literal["1.0"]
    run_id: Identifier
    context_sha256: Digest
    tenant_id: Identifier
    source_id: Identifier
    engine: Identifier
    engine_revision: Identifier
    configuration_revision: Identifier
    index_generation: Identifier
    depth: Annotated[int, Field(strict=True, ge=20, le=1000)] = 200
    result_scope: ResultScope = Field(
        default="retrieval_depth", exclude_if=lambda value: value == "retrieval_depth"
    )
    queries: list[RankedQuery] = Field(min_length=1)

    @model_validator(mode="after")
    def result_depth(self) -> Self:
        unique([q.query_id for q in self.queries], "run query IDs")
        bounded = self.result_scope == "bounded_candidates"
        if bounded and self.depth > 100:
            raise ValueError("bounded candidate runs support depths from 20 to 100")
        if not bounded and self.depth < 200:
            raise ValueError("retrieval-depth runs require at least 200 ranks")
        for query in self.queries:
            if len(query.item_ids) > self.depth:
                raise ValueError("ranked results exceed declared retrieval depth")
            if bounded:
                if query.exhausted:
                    raise ValueError("bounded candidates cannot certify exhaustion")
                continue
            if query.status == "ok" and len(query.item_ids) < self.depth and not query.exhausted:
                raise ValueError("short result lists require exhausted=true; fetch remaining pages")
        return self


def unique(values: list[str], label: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {label}")


def digest(value: BaseModel) -> str:
    """Hash the complete validated exchange, preserving text and list ordering."""
    return hash_document(value.model_dump(mode="json"))


def hash_document(document: object) -> str:
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def context_digest(dataset: Dataset) -> str:
    """Freeze retrieval inputs while allowing blind review of already captured runs."""
    return hash_document(
        {
            "dataset_id": dataset.dataset_id,
            "tenant_id": dataset.tenant_id,
            "source_id": dataset.source_id,
            "catalog_revision": dataset.catalog_revision,
            "evaluation_time": dataset.evaluation_time,
            "products": [
                product.model_dump(mode="json")
                for product in sorted(dataset.products, key=lambda p: p.item_id)
            ],
            "queries": [
                {"query_id": q.query_id, "text": q.text, "filters": q.filters}
                for q in sorted(dataset.queries, key=lambda q: q.query_id)
            ],
        }
    )


def validate_run(dataset: Dataset, run: Run) -> None:
    if run.context_sha256 != context_digest(dataset):
        raise ValueError("run does not match the frozen retrieval-context fingerprint")
    if (run.tenant_id, run.source_id) != (dataset.tenant_id, dataset.source_id):
        raise ValueError("run tenant/source does not match the dataset")
    if {q.query_id for q in run.queries} != {q.query_id for q in dataset.queries}:
        raise ValueError("run must contain every dataset query exactly once")
    catalog = {p.item_id for p in dataset.products}
    for query in run.queries:
        if query.status == "not_run":
            raise ValueError("unexecuted run templates cannot be scored")
        if any(item_id not in catalog for item_id in query.item_ids):
            raise ValueError("ranked items must belong to the frozen catalog")
