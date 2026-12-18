"""Strict Pydantic contracts for Phase 5 Step 6 search relevance evaluation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ScenarioName = Literal[
    "simple_product_name",
    "product_and_color",
    "product_and_size",
    "product_and_brand",
    "product_multiple_attributes",
    "product_audience",
    "product_usage",
    "colloquial_persian",
    "spelling_variation",
    "arabic_persian_chars",
    "english_persian_mixed",
    "synonym",
    "ambiguous_name",
    "accessory_vs_primary",
    "broad_category",
    "narrow_category",
    "misspelling",
    "rare_product",
    "unavailable_product",
    "no_product_intent",
    "misleading_modifier",
]

DepartmentName = Literal[
    "clothe",
    "beauty",
    "book & stationary & art",
    "toys and kids",
    "rural goods",
    "travel",
    "cross_department",
]

GradeValue = Literal[0, 1, 2, 3, 4]
GradeLabel = Literal[
    "Irrelevant",
    "Weakly relevant",
    "Acceptable alternative",
    "Good",
    "Excellent",
]

GRADE_LABELS: dict[int, GradeLabel] = {
    4: "Excellent",
    3: "Good",
    2: "Acceptable alternative",
    1: "Weakly relevant",
    0: "Irrelevant",
}


class EvalContract(BaseModel):
    """Base contract rejecting unknown fields."""

    model_config = ConfigDict(extra="forbid")


class EvalQuery(EvalContract):
    """One query in the frozen Phase 5 Step 6 evaluation dataset."""

    query_id: str = Field(min_length=2)
    text: str = Field(min_length=1)
    split: Literal["dev", "test"]
    scenario: ScenarioName
    primary_department: DepartmentName
    slice_tags: list[str] = Field(default_factory=list)
    difficulty: Literal["standard", "hard", "adversarial"] = "standard"
    notes: str | None = None


class ExpectedIntent(EvalContract):
    """Independently established expectation before observing predictor or search results."""

    query_id: str = Field(min_length=2)
    primary_intent: str = Field(min_length=3)
    expected_product_type: str = Field(min_length=2)
    acceptable_category_ids: list[str] = Field(default_factory=list)
    acceptable_category_paths: list[str] = Field(default_factory=list)
    acceptable_category_family: list[str] = Field(default_factory=list)
    important_attributes: list[str] = Field(default_factory=list)
    optional_preferences: list[str] = Field(default_factory=list)
    alternative_interpretations: list[str] = Field(default_factory=list)
    should_abstain: bool
    abstention_rationale: str | None = None
    expected_in_catalog: Literal["present", "rare", "absent", "uncertain"] = "present"
    confidence: Literal["high", "medium", "low"] = "high"
    reasoning: str = Field(min_length=8)

    @model_validator(mode="after")
    def validate_paths_and_abstain(self) -> ExpectedIntent:
        if len(self.acceptable_category_ids) != len(self.acceptable_category_paths):
            raise ValueError(
                "acceptable_category_ids and acceptable_category_paths must have equal length"
            )
        if not self.should_abstain and not self.acceptable_category_ids:
            raise ValueError(
                "Non-abstaining intent must map to at least one valid catalog category_id"
            )
        if self.should_abstain and not self.abstention_rationale:
            raise ValueError("Abstaining intent must provide abstention_rationale")
        return self


class FrozenDataset(EvalContract):
    """Immutable dataset + frozen independent expectations prior to prediction."""

    schema_version: Literal["p5-category-eval-v1"] = "p5-category-eval-v1"
    description: str
    catalog_snapshot_sha256: str = Field(min_length=64, max_length=64)
    taxonomy_sha256: str = Field(min_length=64, max_length=64)
    created_at: str
    frozen_before_prediction: Literal[True] = True
    queries: list[EvalQuery]
    expected_intents: dict[str, ExpectedIntent]

    @model_validator(mode="after")
    def validate_coverage(self) -> FrozenDataset:
        qids = [q.query_id for q in self.queries]
        if len(qids) != len(set(qids)):
            raise ValueError("Duplicate query_id in FrozenDataset")
        if set(qids) != set(self.expected_intents):
            raise ValueError("expected_intents keys must match queries exactly")
        if len({q.text for q in self.queries}) != len(self.queries):
            raise ValueError("Duplicate query text in FrozenDataset")
        test_ratio = sum(1 for q in self.queries if q.split == "test") / max(1, len(self.queries))
        if test_ratio < 0.20:
            raise ValueError(f"Held-out test split ratio {test_ratio:.3f} must be >= 0.20")
        return self


class PredictorCandidateRecord(EvalContract):
    category_id: str
    confidence_kind: Literal["heuristic", "calibrated"]
    heuristic_strength: Literal["low", "medium", "high"] | None = None
    probability: float | None = None
    evidence_reasons: list[str] = Field(default_factory=list)
    path_ids: list[str] = Field(default_factory=list)
    path_labels: list[str] = Field(default_factory=list)


class PredictorOutput(EvalContract):
    """Captured PersianCategoryResolver decision for one query."""

    query_id: str
    text: str
    status: Literal["predicted", "ambiguous", "abstained"]
    reason: str
    ranking_boost_applied: bool = False
    heuristic_strength: Literal["low", "medium", "high"] | None = None
    probability: float | None = None
    predicted_category_ids: list[str] = Field(default_factory=list)
    predicted_category_paths: list[str] = Field(default_factory=list)
    family_label: str | None = None
    family_member_ids: list[str] = Field(default_factory=list)
    candidates: list[PredictorCandidateRecord] = Field(default_factory=list)
    elapsed_ms: float = 0.0
    deterministic_replay: bool = True


class CapturedResultItem(EvalContract):
    rank: int = Field(ge=1)
    item_id: str
    title: str
    brand: str | None = None
    identifiers: list[str] = Field(default_factory=list)
    category_ids: list[str] = Field(default_factory=list)
    category_paths: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)


class CapturedSearchRun(EvalContract):
    """One search capture for Config A (lexical) or Config B (category-aware)."""

    query_id: str
    text: str
    config: Literal["A_lexical", "B_category"]
    item_total: int = Field(ge=0)
    returned_count: int = Field(ge=0)
    items: list[CapturedResultItem]
    elapsed_ms: float = Field(ge=0.0)
    pages: int = Field(ge=1)
    exhausted: bool
    replay_equal: bool
    status_code: int
    error: str | None = None
    policy_digest: str | None = None
    generation_id: str | None = None


class BlindPoolEntry(EvalContract):
    """Randomized anonymous pooled product exposed to AI judge (NO config/rank/score)."""

    anon_item_id: str
    item_id: str
    title: str
    brand: str | None = None
    category_paths: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)


class BlindItemQueryTask(EvalContract):
    query_id: str
    text: str
    scenario: ScenarioName
    primary_department: DepartmentName
    expected_intent: ExpectedIntent
    candidates: list[BlindPoolEntry]


class BlindItemBatch(EvalContract):
    batch_id: str
    tasks: list[BlindItemQueryTask]


class BlindPageItemView(EvalContract):
    """Public-facing top-10 product view inside anonymous Page X / Page Y comparison."""

    position: int = Field(ge=1, le=10)
    title: str
    brand: str | None = None
    category_paths: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)


class BlindPagePair(EvalContract):
    query_id: str
    text: str
    scenario: ScenarioName
    primary_department: DepartmentName
    expected_intent: ExpectedIntent
    page_x_total: int
    page_y_total: int
    page_x_items: list[BlindPageItemView]
    page_y_items: list[BlindPageItemView]


class BlindPageBatch(EvalContract):
    batch_id: str
    pairs: list[BlindPagePair]


class UnblindItemMapping(EvalContract):
    anon_item_id: str
    item_id: str
    rank_in_a: int | None = None
    rank_in_b: int | None = None


class UnblindPageMapping(EvalContract):
    page_x_config: Literal["A_lexical", "B_category"]
    page_y_config: Literal["A_lexical", "B_category"]


class UnblindKeyMap(EvalContract):
    """Sealed mapping held back from AI semantic judges during evaluation."""

    schema_version: Literal["1.0"] = "1.0"
    seed: str
    items_by_query: dict[str, list[UnblindItemMapping]]
    pages_by_query: dict[str, UnblindPageMapping]


class ItemRelevanceJudgment(EvalContract):
    """Independent 0..4 semantic relevance judgment for one blind pooled product."""

    query_id: str
    anon_item_id: str
    grade: GradeValue
    grade_label: GradeLabel
    primary_type_match: bool
    attribute_match: Literal[
        "satisfied",
        "partial",
        "mismatch",
        "missing_evidence",
        "not_applicable",
    ]
    uncertain: bool = False
    uncertainty_reason: str | None = None
    explanation: str = Field(min_length=6)
    assessor_kind: Literal["ai_semantic"] = "ai_semantic"
    review_status: Literal["ai_draft", "human_verified"] = "ai_draft"

    @model_validator(mode="after")
    def validate_grade_and_uncertainty(self) -> ItemRelevanceJudgment:
        expected_label = GRADE_LABELS[int(self.grade)]
        if self.grade_label != expected_label:
            raise ValueError(f"grade={self.grade} requires grade_label={expected_label!r}")
        if self.uncertain and not self.uncertainty_reason:
            raise ValueError("Uncertain judgment must record uncertainty_reason")
        return self


class PageDimensionScores(EvalContract):
    understanding_of_intent: float = Field(ge=0.0, le=10.0)
    product_relevance: float = Field(ge=0.0, le=10.0)
    attribute_satisfaction: float = Field(ge=0.0, le=10.0)
    ranking_quality: float = Field(ge=0.0, le=10.0)
    top3_quality: float = Field(ge=0.0, le=10.0)
    useful_variety: float = Field(ge=0.0, le=10.0)
    absence_of_distractors: float = Field(ge=0.0, le=10.0)
    overall_satisfaction: float = Field(ge=0.0, le=10.0)


class BlindPageJudgment(EvalContract):
    """Independent blind top-10 page evaluation for Page X vs Page Y."""

    query_id: str
    page_x_scores: PageDimensionScores
    page_y_scores: PageDimensionScores
    preference: Literal[
        "X_better",
        "Y_better",
        "equivalent",
        "both_poor",
        "insufficient_evidence",
    ]
    rationale: str = Field(min_length=8)
    uncertain: bool = False
    uncertainty_reason: str | None = None
    assessor_kind: Literal["ai_semantic"] = "ai_semantic"
    review_status: Literal["ai_draft", "human_verified"] = "ai_draft"

    @model_validator(mode="after")
    def validate_uncertainty(self) -> BlindPageJudgment:
        if self.uncertain and not self.uncertainty_reason:
            raise ValueError("Uncertain page judgment must record uncertainty_reason")
        return self
