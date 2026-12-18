"""Private product-side suggestions with explicit uncertainty and review decisions."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from search_platform.category_intelligence.contracts import (
    CategoryBinding,
    Contract,
    Digest,
    HeuristicConfidence,
    Identifier,
    fingerprint,
)
from search_platform.category_intelligence.profiles import (
    LoadedCategoryProfiles,
    ProfileProduct,
    profile_tokens,
)
from search_platform.category_intelligence.vocabulary import (
    ACCESSORIES,
    DEFAULT_RULES,
    NEUTRAL_WORDS,
    REFINEMENTS,
)
from search_platform.product_intelligence.product_model import (
    ProductScores,
    ProductTextModel,
    TrainingPolicy,
    product_features,
)

Mode = Literal["rules", "cosine", "linear", "combined"]
MODES: tuple[Mode, ...] = ("rules", "cosine", "linear", "combined")
Reason = Literal[
    "category_label",
    "coordinated_label",
    "reviewed_alias",
    "prototype",
    "linear",
    "parent_fallback",
]
Action = Literal["suggest", "review", "consistent", "keep_assigned", "ambiguous", "abstain"]


class ProductCandidate(Contract):
    category_id: Identifier
    path: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=32)]
    confidence: HeuristicConfidence
    score: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    training_support: Annotated[int, Field(ge=0)]
    reasons: Annotated[tuple[Reason, ...], Field(min_length=1, max_length=5)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (
            self.path[-1] != self.category_id
            or len(set(self.path)) != len(self.path)
            or len(self.reasons) != len(set(self.reasons))
        ):
            raise ValueError("Invalid suggestion path or evidence")
        return self


class ProductSuggestion(Contract):
    schema_version: Literal["product-suggestion-1"] = "product-suggestion-1"
    binding: CategoryBinding
    source_id: Identifier
    item_id: Identifier
    input_sha256: Digest
    model_revision: Digest
    mode: Mode
    assigned_category_ids: Annotated[tuple[Identifier, ...], Field(max_length=32)]
    action: Action
    candidates: Annotated[tuple[ProductCandidate, ...], Field(max_length=3)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (
            self.binding.scope.source_ids != (self.source_id,)
            or not self.binding.taxonomy_version
            or not self.binding.profile_version
            or len(set(self.assigned_category_ids)) != len(self.assigned_category_ids)
            or len({c.category_id for c in self.candidates}) != len(self.candidates)
            or any(a.score < b.score for a, b in zip(self.candidates, self.candidates[1:]))
        ):
            raise ValueError("Invalid suggestion binding or candidate order")
        if self.action == "abstain":
            valid = not self.candidates
        elif self.action == "ambiguous":
            valid = len(self.candidates) >= 2 and self.candidates[0].confidence.strength == "low"
        elif not self.candidates or self.candidates[0].confidence.strength == "low":
            valid = False
        elif self.action == "suggest":
            valid = not self.assigned_category_ids
        else:
            valid = bool(self.assigned_category_ids)
            if self.action == "review":
                valid = (
                    valid
                    and self.candidates[0].confidence.strength == "high"
                    and not set(self.assigned_category_ids).intersection(self.candidates[0].path)
                )
        if not valid:
            raise ValueError("Inconsistent suggestion action")
        return self


@dataclass(frozen=True)
class _Rule:
    category_id: str
    tokens: tuple[str, ...]
    kind: Literal["category_label", "reviewed_alias"]


def _positive(scores: dict[str, float]) -> str | None:
    return min(scores, key=lambda c: (-scores[c], c)) if scores else None


class ProductSuggester:
    """Use only the taxonomy labels and reviewed aliases from a verified bundle.

    Profile support, examples and statistics may contain holdout products. Rebuild
    all statistical evidence from the caller's separate training partition.
    """

    def __init__(
        self,
        bundle: LoadedCategoryProfiles,
        training: Iterable[ProfileProduct] = (),
        policy: TrainingPolicy = TrainingPolicy(),
    ) -> None:
        self.snapshot = bundle.snapshot
        self.model = ProductTextModel(self.snapshot, training, policy)
        self.paths = MappingProxyType({p.category_id: p.path for p in bundle.artifact.profiles})
        parents = {node.parent_id for node in self.snapshot.taxonomy.nodes}
        self._rare_leaves = frozenset(
            c
            for c in self.paths
            if c not in parents and self.model.support.get(c, 0) < policy.min_support
        )
        rules: dict[str, list[_Rule]] = defaultdict(list)
        compatibility: dict[str, set[str]] = defaultdict(set)
        coordinated: dict[str, tuple[tuple[str, ...], str]] = {}
        supported = {
            (profile_tokens(source), profile_tokens(target))
            for entry in DEFAULT_RULES
            if entry.coherent_variants
            for source in entry.sources
            for target in entry.targets
        }
        for profile in bundle.artifact.profiles:
            for phrase in profile.phrases:
                if phrase.tokens and len(phrase.tokens) <= 12:
                    rules[phrase.tokens[0]].append(
                        _Rule(profile.category_id, phrase.tokens, phrase.kind)
                    )
                    if not ACCESSORIES.intersection(phrase.tokens):
                        compatibility[phrase.tokens[0]].add(profile.category_id)
                    if phrase.kind == "category_label" and " و " in phrase.text:
                        prefix = profile_tokens(phrase.text.split(" و ", 1)[0])
                        if prefix and (prefix, phrase.tokens) in supported:
                            coordinated[prefix[0]] = (prefix, profile.category_id)
        self._rules = {k: tuple(v) for k, v in rules.items()}
        self._compatibility = {k: frozenset(v) for k, v in compatibility.items()}
        self._coordinated = {
            k: v for k, v in coordinated.items() if {r.category_id for r in rules[k]} == {v[1]}
        }
        self.revision = fingerprint(
            {
                "policy": "product-suggestions-5",
                "model": self.model.revision,
                "supported": sorted(supported),
                "accessories": sorted(ACCESSORIES),
                "ignore": sorted(NEUTRAL_WORDS | REFINEMENTS),
            }
        )

    def _phrases(self, product: ProfileProduct) -> dict[str, tuple[float, Reason]]:
        title = profile_tokens(product.title)
        result: dict[str, tuple[float, Reason]] = {}
        for i, token in enumerate(title[:4]):
            for rule in self._rules.get(token, ()):
                width = len(rule.tokens)
                if title[i : i + width] != rule.tokens or (
                    i > 0 and (width == 1 or set(title[:i]) & ACCESSORIES)
                ):
                    continue
                value = min(1.0, 0.65 + 0.12 * (width - 1) + (0.1 if i == 0 else 0.0))
                if rule.category_id not in result or result[rule.category_id][0] < value:
                    result[rule.category_id] = (value, rule.kind)
        # A prefix alone is unsafe. Require an explicit vocabulary mapping to
        # the full coordinated label and a unique local head.
        if not result and title and title[0] in self._coordinated:
            prefix, identifier = self._coordinated[title[0]]
            if title[: len(prefix)] == prefix:
                result[identifier] = (0.6, "coordinated_label")
        return result

    def _decision(
        self,
        product: ProfileProduct,
        mode: Mode,
        stats: ProductScores,
        rules: dict[str, tuple[float, Reason]],
    ) -> ProductSuggestion:
        use_rules = mode in ("rules", "combined")
        use_cosine = mode in ("cosine", "combined")
        use_linear = mode in ("linear", "combined")
        # Never suggest a type from a brand/attribute or a few character fragments alone.
        cosine = (
            {k: min(1.0, v) for k, v in stats.cosine.items() if v >= 0.16}
            if use_cosine and stats.known_title_words
            else {}
        )
        linear = (
            {k: v / (1.0 + v) for k, v in stats.linear.items() if v >= 0.18}
            if use_linear and stats.known_title_words
            else {}
        )
        if not use_rules:
            rules = {}
        title = profile_tokens(product.title)
        if not set(title) - NEUTRAL_WORDS - REFINEMENTS:
            rules, cosine, linear = {}, {}, {}
        elif title[0] in ACCESSORIES:
            # A later noun can describe compatibility. Suppress the standalone
            # product it names, while retaining broad accessory departments.
            blocked = {c for t in title[1:5] for c in self._compatibility.get(t, ())} - rules.keys()
            # Some merchants intentionally group the accessory with its device.
            blocked = {c for c in blocked if (title[0], c) not in self.model.observed_accessories}
            cosine = {c: v for c, v in cosine.items() if c not in blocked}
            linear = {c: v for c, v in linear.items() if c not in blocked}
        scores: dict[str, float] = {}
        reasons: dict[str, tuple[Reason, ...]] = {}
        for c in set(cosine) | set(linear) | set(rules):
            evidence: list[Reason] = []
            rule = 0.0
            if c in rules:
                rule, kind = rules[c]
                evidence.append(kind)
            if c in cosine:
                evidence.append("prototype")
            if c in linear:
                evidence.append("linear")
            model_score = 0.45 * cosine.get(c, 0) + 0.55 * linear.get(c, 0)
            if mode == "combined" and c in self._rare_leaves and rule >= 0.75:
                # A class below the training threshold cannot win a learned vote.
                # Keep its full label or reviewed alias eligible at rule strength.
                score = rule
            elif mode == "combined" and (cosine or linear):
                # Rules reinforce matching learned evidence but a generic parent
                # label alone should not dominate a well-supported subtype.
                score = 0.75 * model_score + 0.25 * rule if rules else model_score
            else:
                score = max(rule, cosine.get(c, 0), linear.get(c, 0))
            scores[c] = score
            reasons[c] = tuple(evidence)
        order = sorted(scores, key=lambda c: (-scores[c], c))
        candidates: list[ProductCandidate] = []
        action: Action = "abstain"
        if order:
            best = order[0]
            gap = scores[best] - (scores[order[1]] if len(order) > 1 else 0.0)
            close = [c for c in order if scores[best] - scores[c] < 0.04]
            ambiguous = len(close) > 1
            if ambiguous:
                # A tied sibling group can retreat one level only to a supported parent.
                parents = {self.snapshot.taxonomy.by_id[c].parent_id for c in close}
                parent = next(iter(parents)) if len(parents) == 1 else None
                if parent is not None and parent in rules:
                    scores[parent] = scores[best]
                    reasons[parent] = (rules[parent][1], "parent_fallback")
                    order = [parent] + [c for c in order if c != parent]
                    best = parent
                    ambiguous = False
            both = _positive(cosine) == _positive(linear) == best
            strong = both and gap >= 0.12 and scores[best] >= 0.42
            if len(close) > 3 and ambiguous:
                order = []
            elif scores[best] < 0.18 and not ambiguous:
                order = []
            elif ambiguous:
                action = "ambiguous"
            elif not product.category_ids:
                action = "suggest"
            elif any(a in self.paths[best] or best in self.paths[a] for a in product.category_ids):
                action = "consistent"
            elif strong:
                action = "review"
            else:
                action = "keep_assigned"
            for index, c in enumerate(order[:3]):
                candidates.append(
                    ProductCandidate(
                        category_id=c,
                        path=self.paths[c],
                        score=scores[c],
                        reasons=reasons[c],
                        training_support=self.model.support.get(c, 0),
                        confidence=HeuristicConfidence(
                            strength="low" if index or ambiguous else "high" if strong else "medium"
                        ),
                    )
                )
        return ProductSuggestion(
            binding=self.snapshot.binding,
            source_id=product.source_id,
            item_id=product.item_id,
            input_sha256=fingerprint(
                [product.source_id, product.item_id, product_features(product)]
            ),
            model_revision=self.revision,
            mode=mode,
            assigned_category_ids=tuple(sorted(product.category_ids)),
            action=action,
            candidates=tuple(candidates),
        )

    def predict(
        self, product: ProfileProduct, expected: CategoryBinding, mode: Mode = "combined"
    ) -> ProductSuggestion:
        if expected != self.snapshot.binding or mode not in MODES:
            raise ValueError("Unregistered profile binding or mode")
        return self._decision(product, mode, self.model.score(product), self._phrases(product))

    def compare_models(
        self, product: ProfileProduct, expected: CategoryBinding
    ) -> tuple[ProductSuggestion, ...]:
        if expected != self.snapshot.binding:
            raise ValueError("Unregistered profile binding")
        scores = self.model.score(product)
        rules = self._phrases(product)
        return tuple(self._decision(product, mode, scores, rules) for mode in MODES)
