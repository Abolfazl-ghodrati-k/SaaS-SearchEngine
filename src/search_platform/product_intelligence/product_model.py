"""Small, deterministic CPU product classifiers. Train only on supplied assignments."""

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated

from pydantic import Field

from search_platform.category_intelligence.contracts import CategorySnapshot, Contract, fingerprint
from search_platform.category_intelligence.profiles import ProfileProduct, profile_tokens
from search_platform.category_intelligence.vocabulary import ACCESSORIES
from search_platform.product_intelligence.attributes import check_product, words

Vector = dict[str, float]
Matrix = dict[str, Vector]


class TrainingPolicy(Contract):
    min_support: Annotated[int, Field(ge=2, le=500)] = 4
    epochs: Annotated[int, Field(ge=1, le=5)] = 2
    max_products: Annotated[int, Field(ge=1, le=200_000)] = 50_000
    max_terms: Annotated[int, Field(ge=1, le=250_000)] = 80_000
    max_features: Annotated[int, Field(ge=8, le=256)] = 96
    max_features_total: Annotated[int, Field(ge=1, le=12_000_000)] = 5_000_000
    max_coefficients: Annotated[int, Field(ge=1, le=8_000_000)] = 2_000_000


def product_features(product: ProfileProduct) -> dict[str, object]:
    # Label paths, source category fields and identifiers cannot become model features.
    return {
        "title": product.title,
        "attributes": {
            a.key: sorted(set(a.values))
            for a in product.attributes
            if a.key in ("brand", "model", "material")
        },
    }


def _terms(product: ProfileProduct, limit: int) -> tuple[str, ...]:
    title = profile_tokens(product.title)[:32]
    features = dict.fromkeys("w:" + t for t in title)
    for a in sorted(product.attributes, key=lambda x: x.key):
        if a.key not in ("brand", "material", "model"):
            continue
        for value in sorted(set(a.values))[:4]:
            label = " ".join(words(value))
            if label and label not in {"متفرقه", "generic", "no brand", "نامشخص"}:
                features[a.key + ":" + label] = None
    for a_token, b_token in zip(title, title[1:]):
        features["b:" + a_token + " " + b_token] = None
    for token in title:
        word = "^" + token + "$"
        for start in range(len(word) - 2):
            features["c:" + word[start : start + 3]] = None
            if len(features) >= limit:
                return tuple(features)[:limit]
    return tuple(features)[:limit]


def _unit(values: Vector) -> Vector:
    norm = math.sqrt(math.fsum(v * v for v in values.values()))
    return {k: v / norm for k, v in values.items()} if norm else {}


def _dot(weights: Matrix, vector: Vector) -> Vector:
    # Feature-major layout visits only classes with a nonzero coefficient.
    scores: Vector = defaultdict(float)
    for term, x in vector.items():
        for label, y in weights.get(term, {}).items():
            scores[label] += x * y
    return dict(scores)


def _train(
    rows: list[tuple[tuple[str, ...], Vector]], policy: TrainingPolicy
) -> tuple[Matrix, Matrix]:
    """TF-IDF class centroids and a separately trained L2-regularized linear margin model."""
    sums: Matrix = defaultdict(dict)
    coefficients = 0
    for labels, x in rows:
        for label in labels:
            row = sums[label]
            before = len(row)
            for term, v in x.items():
                row[term] = row.get(term, 0.0) + v
            coefficients += len(row) - before
            if coefficients > policy.max_coefficients:
                raise ValueError("Prototype coefficient budget exceeded")
    cosine: Matrix = defaultdict(dict)
    for label in sorted(sums):
        for term, v in _unit(sums[label]).items():
            cosine[term][label] = v
    classes = sorted(sums)
    sums.clear()
    linear: Matrix = defaultdict(dict)
    if len(classes) < 2:
        return cosine, linear
    coefficients = 0
    scale = 1.0
    # Sparse multiclass hinge updates. A shared scale applies L2 shrinkage even to
    # weights outside the current document. Ties follow stable class identifiers.
    for epoch in range(policy.epochs):
        for labels, x in rows:
            if not x or len(labels) == len(classes):
                continue
            scores = _dot(linear, x)
            positive = min(labels, key=lambda label: (scores.get(label, 0.0), label))
            negative = min(
                (c for c in scores if c not in labels), key=lambda c: (-scores[c], c), default=None
            )
            if negative is None or scores[negative] <= 0:
                unseen = next((c for c in classes if c not in scores and c not in labels), None)
                if unseen is not None:
                    negative = unseen
            if negative is None:
                continue
            eta = 0.25 / (epoch + 1)
            margin = scale * (scores.get(positive, 0.0) - scores.get(negative, 0.0))
            scale *= 1.0 - eta * 0.0001
            if margin >= 1.0:
                continue
            for term, v in x.items():
                weights = linear[term]
                before = len(weights)
                adjustment = eta * v / scale
                weights[positive] = weights.get(positive, 0.0) + adjustment
                weights[negative] = weights.get(negative, 0.0) - adjustment
                coefficients += len(weights) - before
            if coefficients > policy.max_coefficients:
                raise ValueError("Linear coefficient budget exceeded")
    for weights in linear.values():
        for label in weights:
            weights[label] *= scale
    return cosine, linear


@dataclass(frozen=True)
class ProductScores:
    cosine: Mapping[str, float]
    linear: Mapping[str, float]
    known_title_words: int


class ProductTextModel:
    """One build per source and snapshot. No deserialization of executable model objects."""

    def __init__(
        self,
        snapshot: CategorySnapshot,
        training: Iterable[ProfileProduct] = (),
        policy: TrainingPolicy = TrainingPolicy(),
    ) -> None:
        if len(snapshot.profiles.scope.source_ids) != 1:
            raise ValueError("Select exactly one source for product prediction")
        self.snapshot = snapshot
        self.policy = policy
        examples: dict[str, ProfileProduct] = {}
        support: Counter[str] = Counter()
        accessory_support: Counter[tuple[str, str]] = Counter()
        for p in training:
            check_product(snapshot, p)
            if p.item_id in examples or len(examples) >= policy.max_products:
                raise ValueError("Duplicate training item or product limit exceeded")
            if not p.category_ids:
                raise ValueError("Training requires supplied category assignments")
            examples[p.item_id] = p
            support.update(p.category_ids)
            tokens = profile_tokens(p.title)
            if tokens and tokens[0] in ACCESSORIES:
                accessory_support.update((tokens[0], c) for c in p.category_ids)
        self.support = MappingProxyType(dict(support))
        self.observed_accessories = frozenset(
            pair for pair, n in accessory_support.items() if n >= policy.min_support
        )
        self.training_ids = frozenset(examples)
        records = []
        document_counts: Counter[str] = Counter()
        documents = []
        slots = 0
        # Hash ordering avoids dependence on ingestion order or category-sorted item IDs.
        for item in sorted(examples, key=lambda key: (fingerprint(key), key)):
            p = examples[item]
            labels = tuple(sorted(c for c in p.category_ids if support[c] >= policy.min_support))
            records.append((item, fingerprint([product_features(p), sorted(p.category_ids)])))
            if not labels:
                continue
            terms = _terms(p, policy.max_features)
            slots += len(terms)
            if slots > policy.max_features_total:
                raise ValueError("Document feature budget exceeded")
            document_counts.update(terms)
            if len(document_counts) > policy.max_terms * 4:
                raise ValueError("Training vocabulary budget exceeded")
            documents.append((labels, terms))
        self.revision = fingerprint(
            {
                "recipe": "product-word-char-tfidf-1",
                "policy": policy.model_dump(mode="json"),
                "binding": snapshot.binding.model_dump(mode="json"),
                "records": records,
            }
        )
        # Binary TF prevents repetitions of a word in the same title dominating its score.
        self._idf = {
            term: (math.log((1 + len(documents)) / (1 + count)) + 1.0)
            * (0.35 if term.startswith("c:") else 1.0)
            for term, count in sorted(document_counts.items(), key=lambda kv: (-kv[1], kv[0]))[
                : policy.max_terms
            ]
            if count >= 2
        }
        rows = [(labels, self._vector(terms)) for labels, terms in documents]
        self._cosine, self._linear = _train(rows, policy)

    def _vector(self, terms: tuple[str, ...]) -> Vector:
        return _unit({term: self._idf[term] for term in terms if term in self._idf})

    def score(self, product: ProfileProduct) -> ProductScores:
        check_product(self.snapshot, product)
        if product.item_id in self.training_ids:
            raise ValueError("Use an out-of-sample model for review or evaluation")
        vector = self._vector(_terms(product, self.policy.max_features))
        return ProductScores(
            _dot(self._cosine, vector),
            _dot(self._linear, vector),
            sum(k.startswith("w:") for k in vector),
        )
