"""Immutable query-category interfaces shared by rules and optional tenant models."""

import hashlib
import json
from collections.abc import Mapping
from functools import cached_property
from types import MappingProxyType
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from search_platform.search.normalization import normalize_query_text


def unicode_text(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Text must be valid Unicode") from exc
    return value


def category_label(value: str) -> str:
    unicode_text(value)
    if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Category labels must be nonblank and contain no control characters")
    return value


Identifier = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$"),
    AfterValidator(unicode_text),
]
Label = Annotated[str, Field(min_length=1, max_length=256), AfterValidator(category_label)]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
Revision = Annotated[int, Field(ge=1, le=9223372036854775807)]
SourceIds = Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=64)]


def fingerprint(value: object) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def canonical_sources(values: tuple[str, ...]) -> None:
    if values != tuple(sorted(set(values))):
        raise ValueError("Source IDs must be unique and sorted")


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class CatalogScope(Contract):
    tenant_id: Identifier
    source_ids: SourceIds
    generation_id: UUID
    generation_version: Revision
    generation_epoch: Revision

    @model_validator(mode="after")
    def sources(self) -> Self:
        canonical_sources(self.source_ids)
        return self


class CategoryNode(Contract):
    category_id: Identifier
    source_id: Identifier
    taxonomy_id: Identifier
    incarnation: UUID
    head_revision: Revision
    label: Label
    parent_id: Identifier | None = None


class TaxonomySnapshot(Contract):
    schema_version: Literal["1.0"] = "1.0"
    tenant_id: Identifier
    source_ids: SourceIds
    revision: Identifier
    nodes: Annotated[tuple[CategoryNode, ...], Field(max_length=20_000)]

    @cached_property
    def by_id(self) -> Mapping[str, CategoryNode]:
        return MappingProxyType({node.category_id: node for node in self.nodes})

    def path(self, category_id: str) -> tuple[str, ...]:
        path: list[str] = []
        current: str | None = category_id
        while current is not None:
            if current in path or len(path) == 32:
                raise ValueError("Category paths must be acyclic and at most 32 nodes")
            path.append(current)
            node = self.by_id.get(current)
            if node is None:
                raise ValueError("Category path contains a missing node")
            current = node.parent_id
        return tuple(reversed(path))

    @model_validator(mode="after")
    def graph(self) -> Self:
        canonical_sources(self.source_ids)
        if len(self.by_id) != len(self.nodes):
            raise ValueError("Category IDs must be unique within the tenant")
        for node in self.nodes:
            if node.source_id not in self.source_ids:
                raise ValueError("Category source is outside the taxonomy snapshot")
            if node.parent_id is not None:
                parent = self.by_id.get(node.parent_id)
                if parent is None or (parent.source_id, parent.taxonomy_id) != (
                    node.source_id,
                    node.taxonomy_id,
                ):
                    raise ValueError("Category parent must exist in the same source and taxonomy")
            self.path(node.category_id)
        return self

    @cached_property
    def version(self) -> str:
        # A model may reuse this taxonomy across index generations. Node order is immaterial.
        return fingerprint(
            {
                **self.model_dump(mode="json", exclude={"nodes"}),
                "nodes": [
                    node.model_dump(mode="json")
                    for node in sorted(self.nodes, key=lambda node: node.category_id)
                ],
            }
        )


class CategoryProfileManifest(Contract):
    schema_version: Literal["1.0"] = "1.0"
    scope: CatalogScope
    taxonomy_version: Digest
    revision: Identifier
    recipe_version: Identifier
    artifact_sha256: Digest

    @cached_property
    def version(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class CategoryBinding(Contract):
    scope: CatalogScope
    # Missing versions are explicit for disabled/unconfigured tenants, never invented hashes.
    taxonomy_version: Digest | None = None
    profile_version: Digest | None = None


class CategorySnapshot(Contract):
    taxonomy: TaxonomySnapshot
    profiles: CategoryProfileManifest

    @model_validator(mode="after")
    def compatible(self) -> Self:
        if (self.taxonomy.tenant_id, self.taxonomy.source_ids) != (
            self.profiles.scope.tenant_id,
            self.profiles.scope.source_ids,
        ) or self.profiles.taxonomy_version != self.taxonomy.version:
            raise ValueError("Profiles must bind the exact tenant, sources and taxonomy")
        return self

    @cached_property
    def binding(self) -> CategoryBinding:
        return CategoryBinding(
            scope=self.profiles.scope,
            taxonomy_version=self.taxonomy.version,
            profile_version=self.profiles.version,
        )


class CategoryQuery(Contract):
    text: Annotated[
        str, Field(max_length=1024, pattern=r"^[^\x00]*$"), AfterValidator(unicode_text)
    ]
    protected_identifier: bool = False
    explicit_category_ids: Annotated[tuple[Identifier, ...], Field(max_length=32)] = ()

    @model_validator(mode="after")
    def unique_categories(self) -> Self:
        if len(set(self.explicit_category_ids)) != len(self.explicit_category_ids):
            raise ValueError("Explicit category IDs must be unique")
        return self


class ResolverInput(Contract):
    schema_version: Literal["1.0"] = "1.0"
    binding: CategoryBinding
    query: CategoryQuery

    @property
    def normalized_text(self) -> str:
        return normalize_query_text(self.query.text)

    @cached_property
    def input_sha256(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class HeuristicConfidence(Contract):
    kind: Literal["heuristic"] = "heuristic"
    strength: Literal["low", "medium", "high"]


class CalibratedConfidence(Contract):
    kind: Literal["calibrated"] = "calibrated"
    probability: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    calibration_version: Digest


Confidence = Annotated[HeuristicConfidence | CalibratedConfidence, Field(discriminator="kind")]
EvidenceKind = Literal[
    "category_label",
    "reviewed_alias",
    "keyword",
    "category_profile",
    "brand",
    "model",
    "parent_fallback",
]


class CategoryCandidate(Contract):
    category_id: Identifier
    path: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=32)]
    confidence: Confidence
    reasons: Annotated[tuple[EvidenceKind, ...], Field(min_length=1, max_length=8)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if self.path[-1] != self.category_id or len(set(self.path)) != len(self.path):
            raise ValueError("Candidate path must end at its category and have unique nodes")
        if len(set(self.reasons)) != len(self.reasons):
            raise ValueError("Candidate evidence reasons must be unique")
        return self


class CategoryFamily(Contract):
    """One product-type intent spanning real taxonomy branches, not competing meanings."""

    label: Label
    members: Annotated[tuple[CategoryCandidate, ...], Field(min_length=2, max_length=16)]

    @model_validator(mode="after")
    def unique_members(self) -> Self:
        if len({c.category_id for c in self.members}) != len(self.members):
            raise ValueError("Category family members must be unique")
        return self


class ModelIdentity(Contract):
    model_id: Identifier
    revision: Identifier
    artifact_sha256: Digest


class ResolverIdentity(Contract):
    resolver_id: Identifier
    revision: Identifier
    kind: Literal["baseline", "model", "combined"]
    model: ModelIdentity | None = None
    calibration_version: Digest | None = None

    @model_validator(mode="after")
    def model_identity(self) -> Self:
        if (self.kind == "baseline") != (self.model is None):
            raise ValueError("Model and combined resolvers require an immutable model identity")
        return self


class ModelBinding(Contract):
    tenant_id: Identifier
    taxonomy_version: Digest
    profile_version: Digest | None = None


class ResolverManifest(Contract):
    schema_version: Literal["1.0"] = "1.0"
    identity: ResolverIdentity
    model_binding: ModelBinding | None = None

    @model_validator(mode="after")
    def scoped_model(self) -> Self:
        if (self.identity.kind == "baseline") != (self.model_binding is None):
            raise ValueError("Tenant models require an explicit tenant and taxonomy binding")
        return self


PredictionReason = Literal[
    "matched",
    "multiple_categories",
    "no_evidence",
    "insufficient_evidence",
    "empty_query",
    "protected_identifier",
    "explicit_category",
    "disabled",
    "missing_artifacts",
    "stale_artifacts",
    "incompatible_model",
    "unavailable",
    "timeout",
    "invalid_result",
    "busy",
]


class CategoryPrediction(Contract):
    schema_version: Literal["1.0", "1.1", "1.2"] = "1.0"
    binding: CategoryBinding
    input_sha256: Digest
    resolver: ResolverIdentity | None = None
    status: Literal["predicted", "ambiguous", "abstained"]
    reason: PredictionReason
    candidates: Annotated[tuple[CategoryCandidate, ...], Field(max_length=3)] = ()
    family: CategoryFamily | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def outcome(self) -> Self:
        # V1.2 orders independently supported meanings by evidence. Other
        # multi-candidate responses retain their historical ambiguity semantics.
        if self.schema_version == "1.2" and (
            self.status != "predicted" or self.family is not None or len(self.candidates) < 2
        ):
            raise ValueError("Distinct meanings require multiple predicted candidates")
        if self.family is not None and (
            self.schema_version != "1.1" or self.candidates or self.status != "predicted"
        ):
            raise ValueError("A category family is one predicted V1.1 intent")
        members = self.family.members if self.family else self.candidates
        if self.status == "predicted":
            valid = bool(members) and self.reason == "matched"
        elif self.status == "ambiguous":
            valid = len(self.candidates) >= 2 and self.reason == "multiple_categories"
        else:
            valid = not self.candidates and self.reason not in ("matched", "multiple_categories")
        if not valid or (members and self.resolver is None):
            raise ValueError("Prediction status, reason, candidates and provenance must agree")
        if len({c.category_id for c in members}) != len(members):
            raise ValueError("Prediction categories must be unique")
        if len({c.confidence.kind for c in members}) > 1:
            raise ValueError("One prediction must use one confidence interpretation")
        return self


class ResolverAttempt(Contract):
    resolver: ResolverIdentity
    reason: PredictionReason


class CategoryResolution(CategoryPrediction):
    attempts: Annotated[tuple[ResolverAttempt, ...], Field(max_length=2)] = ()


class ResolverLimits(Contract):
    timeout_ms: Annotated[int, Field(ge=1, le=1000)] = 50
    primary_timeout_ms: Annotated[int, Field(ge=1, le=1000)] = 35
    max_inflight: Annotated[int, Field(ge=1, le=64)] = 8

    @model_validator(mode="after")
    def budgets(self) -> Self:
        if self.primary_timeout_ms > self.timeout_ms:
            raise ValueError("Primary budget must fit inside the total resolver budget")
        return self
