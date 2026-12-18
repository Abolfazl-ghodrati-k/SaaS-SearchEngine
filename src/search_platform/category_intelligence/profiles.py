"""Deterministic, tenant-scoped lexical evidence profiles, built outside requests."""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from types import MappingProxyType
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, Field, ValidationError, model_validator

from search_platform.category_intelligence.contracts import (
    CatalogScope,
    CategoryBinding,
    CategoryProfileManifest,
    CategorySnapshot,
    Contract,
    Digest,
    Identifier,
    Label,
    TaxonomySnapshot,
    fingerprint,
    unicode_text,
)
from search_platform.category_intelligence.measurements import (
    MEASUREMENT_RECIPE,
    UNIT_ALIASES,
    extract_measurements,
)
from search_platform.category_intelligence.title_evidence import (
    TITLE_RECIPE,
    TitlePhrase,
    TitleStatistics,
)
from search_platform.search.normalization import normalize_query_text

RecipeVersion = Literal[
    "category-lexical-1", "category-lexical-2", "category-lexical-3", "category-lexical-4"
]
RECIPE_VERSION: RecipeVersion = "category-lexical-4"
SCHEMAS: dict[RecipeVersion, Literal["1.0", "1.1", "1.2", "1.3"]] = {
    "category-lexical-1": "1.0",
    "category-lexical-2": "1.1",
    "category-lexical-3": "1.2",
    "category-lexical-4": "1.3",
}
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
CONTENT_ATTRIBUTES = ("brand", "model", "color", "size", "material")
STOP_WORDS = frozenset(
    (
        "و",
        "با",
        "از",
        "در",
        "به",
        "برای",
        "مدل",
        "طرح",
        "بسته",
        "عدد",
        "عددی",
        "سایز",
        "رنگ",
        "مجموعه",
        "کد",
        "the",
        "and",
        "for",
        "of",
        "with",
        "model",
        "pack",
    )
)
LETTER_FOLD = str.maketrans(
    {"ك": "ک", "ي": "ی", "ى": "ی", "أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ۀ": "ه", "\u200c": " "}
)
ARABIC_MARKS = re.compile("[\u0640\u064b-\u065f\u0670]")
WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
CODE_PUNCTUATION = frozenset("_-/.:\\")
Text = Annotated[
    str, Field(min_length=1, max_length=1024, pattern=r"^[^\x00]*$"), AfterValidator(unicode_text)
]
Token = Annotated[str, Field(min_length=2, max_length=64), AfterValidator(unicode_text)]
Count = Annotated[int, Field(ge=0, le=2_000_000)]


class ProfileBuildError(ValueError):
    """Invalid source evidence or an exceeded explicit offline build budget."""


class ProfileArtifactError(ValueError):
    """Artifact integrity or compatibility failed; callers retain lexical search."""


def fold_text(text: str) -> str:
    return ARABIC_MARKS.sub("", normalize_query_text(text).casefold().translate(LETTER_FOLD))


def profile_tokens(text: str) -> tuple[str, ...]:
    """Private feature recipe, not an OpenSearch analyzer or a query rewrite.

    Skip complete numeric/code spans before tokenization. Raw titles and queries
    retain their spelling; these folds exist only in derived lexical features.
    """
    text = fold_text(text)
    result: list[str] = []
    for span in text.split():
        if any(c.isnumeric() or c in CODE_PUNCTUATION for c in span):
            continue
        for token in WORD.findall(span):
            if 2 <= len(token) <= 64 and token not in STOP_WORDS:
                result.append(token)
    return tuple(result)


class ProfileRecipe(Contract):
    version: RecipeVersion = RECIPE_VERSION
    min_document_count: Annotated[int, Field(ge=1, le=1000)] = 2
    max_terms: Annotated[int, Field(ge=1, le=256)] = 128
    examples_per_category: Annotated[int, Field(ge=0, le=8)] = 3
    max_product_tokens: Annotated[int, Field(ge=1, le=128)] = 64

    @cached_property
    def definition_sha256(self) -> str:
        return fingerprint(
            {
                **(
                    {"title_measurements": MEASUREMENT_RECIPE}
                    if self.version in ("category-lexical-3", "category-lexical-4")
                    else {}
                ),
                **({"title_phrases": TITLE_RECIPE} if self.version == "category-lexical-4" else {}),
                "parameters": self.model_dump(mode="json"),
                "attributes": CONTENT_ATTRIBUTES,
                "stop_words": sorted(STOP_WORDS),
                "letter_folds": sorted(LETTER_FOLD.items()),
                "marks": ARABIC_MARKS.pattern,
                "word_pattern": WORD.pattern,
                "code_punctuation": sorted(CODE_PUNCTUATION),
                "feature_order": "title-then-attributes-first-distinct-tokens",
                "term_order": "category-df/(corpus-df+1),category-df,lexical",
                "example_order": "sha256(source,item),source,item",
                "product_digest": "tenant,source,generation,item,title,assigned-categories,selected-attributes",
            }
        )


class ProfileBuildLimits(Contract):
    max_products: Annotated[int, Field(ge=1, le=2_000_000)] = 200_000
    max_brands: Annotated[int, Field(ge=1, le=200_000)] = 100_000
    max_unique_terms: Annotated[int, Field(ge=1, le=1_000_000)] = 200_000
    max_category_term_pairs: Annotated[int, Field(ge=1, le=10_000_000)] = 2_000_000
    max_term_updates: Annotated[int, Field(ge=1, le=500_000_000)] = 50_000_000


class ProfileAttribute(Contract):
    key: Identifier
    values: Annotated[tuple[Label, ...], Field(min_length=1, max_length=16)]


class ProfileProduct(Contract):
    tenant_id: Identifier
    source_id: Identifier
    generation_id: UUID
    item_id: Identifier
    title: Text
    category_ids: Annotated[tuple[Identifier, ...], Field(max_length=32)] = ()
    attributes: Annotated[tuple[ProfileAttribute, ...], Field(max_length=64)] = ()

    @model_validator(mode="after")
    def unique_evidence(self) -> Self:
        if not self.title.strip():
            raise ValueError("Product titles must be nonblank")
        if len(set(self.category_ids)) != len(self.category_ids):
            raise ValueError("Assigned categories must be unique")
        if len({a.key for a in self.attributes}) != len(self.attributes):
            raise ValueError("Product attribute keys must be unique")
        return self

    def feature_document(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "generation_id": str(self.generation_id),
            "item_id": self.item_id,
            "source_id": self.source_id,
            "title": normalize_query_text(self.title),
            "category_ids": sorted(self.category_ids),
            "attributes": {
                a.key: sorted({normalize_query_text(value) for value in a.values})
                for a in sorted(self.attributes, key=lambda a: a.key)
                if a.key in CONTENT_ATTRIBUTES
            },
        }


class ReviewedCategoryAlias(Contract):
    tenant_id: Identifier
    source_id: Identifier
    taxonomy_version: Digest
    category_id: Identifier
    alias_id: Identifier
    review_revision: Identifier
    text: Label


class ProfilePhrase(Contract):
    text: Label
    kind: Literal["category_label", "reviewed_alias"]
    tokens: Annotated[tuple[Token, ...], Field(max_length=128)]
    alias_id: Identifier | None = None
    review_revision: Identifier | None = None

    @model_validator(mode="after")
    def provenance(self) -> Self:
        if (self.kind == "reviewed_alias") != (
            self.alias_id is not None and self.review_revision is not None
        ):
            raise ValueError("Alias phrases require explicit review provenance")
        if self.kind == "category_label" and (
            self.alias_id is not None or self.review_revision is not None
        ):
            raise ValueError("Category labels cannot claim alias review provenance")
        if self.tokens != profile_tokens(self.text):
            raise ValueError("Phrase tokens do not match the recipe")
        return self


class ProfileTerm(Contract):
    term: Token
    document_count: Annotated[int, Field(ge=1, le=2_000_000)]
    corpus_document_count: Annotated[int, Field(ge=1, le=2_000_000)]

    @model_validator(mode="after")
    def support(self) -> Self:
        if self.document_count > self.corpus_document_count or profile_tokens(self.term) != (
            self.term,
        ):
            raise ValueError("Term support or normalized spelling is invalid")
        return self


class ProfileExample(Contract):
    item_id: Identifier
    source_id: Identifier
    title: Text
    assigned_category_ids: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=32)]
    input_sha256: Digest


class CategoryProfile(Contract):
    category_id: Identifier
    path: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=32)]
    phrases: Annotated[tuple[ProfilePhrase, ...], Field(min_length=1, max_length=17)]
    direct_products: Count
    subtree_products: Count
    terms: Annotated[tuple[ProfileTerm, ...], Field(max_length=256)] = ()
    examples: Annotated[tuple[ProfileExample, ...], Field(max_length=8)] = ()

    @property
    def evidence_kind(self) -> Literal["names_only", "catalog"]:
        return "catalog" if self.subtree_products else "names_only"


def term_order(term: ProfileTerm) -> tuple[Fraction, int, str]:
    return (
        -Fraction(term.document_count, term.corpus_document_count + 1),
        -term.document_count,
        term.term,
    )


def example_order(example: ProfileExample) -> tuple[str, str, str]:
    return (fingerprint([example.source_id, example.item_id]), example.source_id, example.item_id)


class MeasuredTerm(Contract):
    """Directly assigned products with both a term and a measurement in their title."""

    category_id: Identifier
    term: Token
    unit: Token
    document_count: Annotated[int, Field(ge=1, le=2_000_000)]


class CategoryProfileArtifact(Contract):
    schema_version: Literal["1.0", "1.1", "1.2", "1.3"] = "1.0"
    scope: CatalogScope
    taxonomy_version: Digest
    corpus_revision: Identifier
    corpus_sha256: Digest
    aliases_sha256: Digest
    recipe: ProfileRecipe
    recipe_definition_sha256: Digest
    products: Count
    labeled_products: Count
    brands: Annotated[tuple[Label, ...], Field(max_length=200_000)] | None = None
    title_phrases: Annotated[tuple[TitlePhrase, ...], Field(max_length=10_000_000)] | None = None
    measured_terms: Annotated[tuple[MeasuredTerm, ...], Field(max_length=10_000_000)] | None = None
    profiles: Annotated[tuple[CategoryProfile, ...], Field(max_length=20_000)]

    @cached_property
    def by_category(self) -> Mapping[str, CategoryProfile]:
        return MappingProxyType({profile.category_id: profile for profile in self.profiles})

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (
            self.schema_version != SCHEMAS[self.recipe.version]
            or (self.brands is None) != (self.schema_version == "1.0")
            or (self.measured_terms is None) != (self.schema_version in ("1.0", "1.1"))
            or (self.title_phrases is not None) != (self.schema_version == "1.3")
        ):
            raise ValueError("Profile fields and schema must match the recipe")
        if self.brands is not None and (
            len(self.brands) > 16 * self.products
            or tuple(sorted({normalize_query_text(b) for b in self.brands})) != self.brands
        ):
            raise ValueError("Brand names must be unique, sorted and supported by the corpus")
        if (
            self.labeled_products > self.products
            or self.recipe_definition_sha256 != self.recipe.definition_sha256
        ):
            raise ValueError("Corpus counts or recipe identity are inconsistent")
        ids = tuple(p.category_id for p in self.profiles)
        if ids != tuple(sorted(set(ids))):
            raise ValueError("Profiles must have unique, sorted category IDs")
        last_phrase: tuple[str, ...] = ()
        for phrase in self.title_phrases or ():
            postings = phrase.support
            categories = tuple(r.category_id for r in postings)
            heads = tuple((c.category_id, c.head) for c in phrase.contexts)
            trailing: Counter[str] = Counter()
            for occurrence in phrase.contexts:
                trailing[occurrence.category_id] += occurrence.documents
            if (
                phrase.words <= last_phrase
                or profile_tokens(" ".join(phrase.words)) != phrase.words
                or categories != tuple(sorted(set(categories)))
                or any(
                    r.category_id not in self.by_category
                    or r.documents > self.by_category[r.category_id].direct_products
                    for r in postings
                )
                or heads != tuple(sorted(set(heads)))
                or any(profile_tokens(w) != (w,) or w == phrase.words[0] for _, w in heads)
                or (
                    len(phrase.words) == 1
                    and trailing
                    != {
                        r.category_id: r.documents - r.first
                        for r in postings
                        if r.documents > r.first
                    }
                )
                or (len(phrase.words) > 1 and heads)
                or max(r.documents if len(phrase.words) == 1 else r.first for r in postings)
                < max(2, self.recipe.min_document_count)
            ):
                raise ValueError("Invalid title phrase order, vocabulary or support")
            last_phrase = phrase.words
        previous = None
        for row in self.measured_terms or ():
            key = row.category_id, row.term, row.unit
            owner = self.by_category.get(row.category_id)
            if (
                previous is not None
                and previous >= key
                or owner is None
                or not self.recipe.min_document_count <= row.document_count <= owner.direct_products
                or row.unit not in UNIT_ALIASES.values()
                or profile_tokens(row.term) != (row.term,)
            ):
                raise ValueError("Invalid measured term order, vocabulary or support")
            previous = key
        for profile in self.profiles:
            if (
                not 0
                <= profile.direct_products
                <= profile.subtree_products
                <= self.labeled_products
            ):
                raise ValueError("Category support exceeds corpus support")
            if len(profile.terms) > self.recipe.max_terms or len(profile.examples) > min(
                self.recipe.examples_per_category, profile.subtree_products
            ):
                raise ValueError("Profile exceeds its feature/example budget")
            if (
                len({t.term for t in profile.terms}) != len(profile.terms)
                or tuple(sorted(profile.terms, key=term_order)) != profile.terms
            ):
                raise ValueError("Profile terms must be unique and canonically ranked")
            if any(
                not self.recipe.min_document_count <= t.document_count <= profile.subtree_products
                or t.corpus_document_count > self.labeled_products
                for t in profile.terms
            ):
                raise ValueError("Term support is outside its category/corpus")
            if (
                len({e.item_id for e in profile.examples}) != len(profile.examples)
                or tuple(sorted(profile.examples, key=example_order)) != profile.examples
            ):
                raise ValueError("Examples must be unique and canonically sampled")
            if not profile.subtree_products and (profile.terms or profile.examples):
                raise ValueError("Names-only categories cannot invent product evidence")
        return self


def artifact_bytes(artifact: CategoryProfileArtifact) -> bytes:
    # Older pinned deployments omitted fields introduced by later recipes.
    absent = {
        name
        for name in ("brands", "measured_terms", "title_phrases")
        if getattr(artifact, name) is None
    }
    return json.dumps(
        artifact.model_dump(mode="json", exclude=absent),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def validate_artifact(artifact: CategoryProfileArtifact, snapshot: CategorySnapshot) -> None:
    if (
        artifact.scope != snapshot.profiles.scope
        or artifact.taxonomy_version != snapshot.taxonomy.version
    ):
        raise ProfileArtifactError("Profile scope or taxonomy mismatch")
    if artifact.recipe.version != snapshot.profiles.recipe_version:
        raise ProfileArtifactError("Profile recipe does not match the manifest")
    if artifact.by_category.keys() != snapshot.taxonomy.by_id.keys():
        raise ProfileArtifactError("Profile category membership differs from the taxonomy")
    reviews: dict[str, ReviewedCategoryAlias] = {}
    if (
        not artifact.labeled_products
        <= sum(p.direct_products for p in artifact.profiles)
        <= 32 * artifact.labeled_products
    ):
        raise ProfileArtifactError("Direct assignments do not account for labeled products")
    for profile in artifact.profiles:
        node = snapshot.taxonomy.by_id[profile.category_id]
        if profile.path != snapshot.taxonomy.path(profile.category_id):
            raise ProfileArtifactError("Profile ancestry differs from the taxonomy")
        labels = tuple(p for p in profile.phrases if p.kind == "category_label")
        aliases = tuple(p for p in profile.phrases if p.kind == "reviewed_alias")
        if (
            len(labels) != 1
            or labels[0].text != node.label
            or profile.phrases != labels + tuple(sorted(aliases, key=lambda a: a.alias_id or ""))
        ):
            raise ProfileArtifactError("Profile labels or alias order differ from their provenance")
        if len({a.alias_id for a in aliases}) != len(aliases):
            raise ProfileArtifactError("Profile aliases must be unique")
        for alias in aliases:
            assert alias.alias_id is not None and alias.review_revision is not None
            if alias.alias_id in reviews:
                raise ProfileArtifactError("Alias IDs must be unique within the tenant")
            reviews[alias.alias_id] = ReviewedCategoryAlias(
                tenant_id=artifact.scope.tenant_id,
                source_id=node.source_id,
                taxonomy_version=artifact.taxonomy_version,
                category_id=node.category_id,
                alias_id=alias.alias_id,
                review_revision=alias.review_revision,
                text=alias.text,
            )
        if (
            node.parent_id is not None
            and profile.subtree_products > artifact.by_category[node.parent_id].subtree_products
        ):
            raise ProfileArtifactError("Child support exceeds parent support")
        for example in profile.examples:
            if example.source_id != node.source_id or len(
                set(example.assigned_category_ids)
            ) != len(example.assigned_category_ids):
                raise ProfileArtifactError("Example source or category assignment is invalid")
            for category in example.assigned_category_ids:
                assigned = snapshot.taxonomy.by_id.get(category)
                if assigned is None or assigned.source_id != example.source_id:
                    raise ProfileArtifactError("Example references a foreign category")
            if not any(
                profile.category_id in snapshot.taxonomy.path(c)
                for c in example.assigned_category_ids
            ):
                raise ProfileArtifactError("Example is outside this category subtree")
            if not profile.direct_products and profile.category_id in example.assigned_category_ids:
                raise ProfileArtifactError("Example contradicts direct category support")
    if (
        fingerprint([a.model_dump(mode="json") for _, a in sorted(reviews.items())])
        != artifact.aliases_sha256
    ):
        raise ProfileArtifactError("Alias provenance hash differs from the artifact")


@dataclass(frozen=True)
class LoadedCategoryProfiles:
    snapshot: CategorySnapshot
    artifact: CategoryProfileArtifact

    def __post_init__(self) -> None:
        validate_artifact(self.artifact, self.snapshot)
        if (
            "sha256:" + hashlib.sha256(artifact_bytes(self.artifact)).hexdigest()
            != self.snapshot.profiles.artifact_sha256
        ):
            raise ProfileArtifactError("Profile content hash differs from the manifest")


def load_profile_bytes(
    raw: bytes,
    manifest: CategoryProfileManifest,
    taxonomy: TaxonomySnapshot,
    expected: CategoryBinding,
) -> LoadedCategoryProfiles:
    if (
        manifest.scope != expected.scope
        or manifest.version != expected.profile_version
        or manifest.taxonomy_version != expected.taxonomy_version
    ):
        raise ProfileArtifactError("Profile manifest differs from the requested binding")
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ProfileArtifactError("Profile file exceeds its byte budget")
    if "sha256:" + hashlib.sha256(raw).hexdigest() != manifest.artifact_sha256:
        raise ProfileArtifactError("Profile file hash differs from the manifest")
    try:
        snapshot = CategorySnapshot(taxonomy=taxonomy, profiles=manifest)
        artifact = CategoryProfileArtifact.model_validate_json(raw)
    except ValidationError as exc:
        raise ProfileArtifactError("Invalid profile artifact or manifest") from exc
    if snapshot.binding != expected:
        raise ProfileArtifactError("Profile binding differs from the requested version")
    if artifact_bytes(artifact) != raw:
        raise ProfileArtifactError("Profile encoding must be canonical")
    return LoadedCategoryProfiles(snapshot, artifact)


def build_profiles(
    scope: CatalogScope,
    taxonomy: TaxonomySnapshot,
    products: Iterable[ProfileProduct],
    *,
    corpus_revision: str,
    revision: str,
    aliases: Iterable[ReviewedCategoryAlias] = (),
    recipe: ProfileRecipe | None = None,
    limits: ProfileBuildLimits | None = None,
) -> LoadedCategoryProfiles:
    recipe = ProfileRecipe.model_validate((recipe or ProfileRecipe()).model_dump())
    limits = ProfileBuildLimits.model_validate((limits or ProfileBuildLimits()).model_dump())
    if (taxonomy.tenant_id, taxonomy.source_ids) != (scope.tenant_id, scope.source_ids):
        raise ProfileBuildError("Taxonomy is outside the build scope")
    phrases = {
        node.category_id: [
            ProfilePhrase(text=node.label, kind="category_label", tokens=profile_tokens(node.label))
        ]
        for node in taxonomy.nodes
    }
    reviewed: dict[str, ReviewedCategoryAlias] = {}
    for alias in aliases:
        node = taxonomy.by_id.get(alias.category_id)
        if (
            alias.tenant_id != scope.tenant_id
            or alias.taxonomy_version != taxonomy.version
            or node is None
            or alias.source_id != node.source_id
        ):
            raise ProfileBuildError("Alias review is outside the exact tenant taxonomy")
        if alias.alias_id in reviewed or len(phrases[alias.category_id]) == 17:
            raise ProfileBuildError("Aliases must be unique and within the per-category budget")
        reviewed[alias.alias_id] = alias
        phrases[alias.category_id].append(
            ProfilePhrase(
                text=alias.text,
                kind="reviewed_alias",
                tokens=profile_tokens(alias.text),
                alias_id=alias.alias_id,
                review_revision=alias.review_revision,
            )
        )
    titles = TitleStatistics() if recipe.version == "category-lexical-4" else None
    measured_terms: Counter[tuple[str, str, str]] = Counter()
    corpus_terms: Counter[str] = Counter()
    category_terms: dict[str, Counter[str]] = {
        node.category_id: Counter() for node in taxonomy.nodes
    }
    direct: Counter[str] = Counter()
    subtree: Counter[str] = Counter()
    examples: dict[str, list[ProfileExample]] = {node.category_id: [] for node in taxonomy.nodes}
    records: dict[str, str] = {}
    brands: set[str] = set()
    labeled = 0
    slots = 0
    updates = 0
    for product in products:
        product = ProfileProduct.model_validate(product.model_dump())
        if (
            product.tenant_id != scope.tenant_id
            or product.generation_id != scope.generation_id
            or product.source_id not in scope.source_ids
        ):
            raise ProfileBuildError("Product is outside the build scope")
        if product.item_id in records or len(records) >= limits.max_products:
            raise ProfileBuildError("Duplicate product or product budget exceeded")
        document = product.feature_document()
        digest = fingerprint(document)
        records[product.item_id] = digest
        attributes = {a.key: a for a in product.attributes}
        if recipe.version != "category-lexical-1" and "brand" in attributes:
            brands.update(normalize_query_text(value) for value in attributes["brand"].values)
            if len(brands) > limits.max_brands:
                raise ProfileBuildError("Brand dictionary budget exceeded")
        categories: set[str] = set()
        for identifier in product.category_ids:
            node = taxonomy.by_id.get(identifier)
            if node is None or node.source_id != product.source_id:
                raise ProfileBuildError("Product references an unknown or foreign category")
            direct[identifier] += 1
            categories.update(taxonomy.path(identifier))
        if not categories:
            continue
        labeled += 1
        if recipe.version in ("category-lexical-3", "category-lexical-4"):
            unmeasured, units = extract_measurements(fold_text(product.title))
            if titles is not None:
                title_prefixes = tuple(
                    profile_tokens(value)
                    for key in ("brand", "model")
                    if key in attributes
                    for value in attributes[key].values
                )
                updates += titles.add(
                    profile_tokens(unmeasured)[: recipe.max_product_tokens],
                    title_prefixes,
                    product.category_ids,
                    fold_text(product.title),
                )
                if updates > limits.max_term_updates:
                    raise ProfileBuildError("Term update budget exceeded")
            if units:
                title_terms = tuple(dict.fromkeys(profile_tokens(unmeasured)))[
                    : recipe.max_product_tokens
                ]
                updates += len(title_terms) * len(units) * len(product.category_ids)
                if updates > limits.max_term_updates:
                    raise ProfileBuildError("Term update budget exceeded")
                for identifier in product.category_ids:
                    for word in title_terms:
                        for unit in units:
                            measured_terms[identifier, word, unit] += 1
                if (
                    slots + len(measured_terms) + (titles.pairs if titles else 0)
                    > limits.max_category_term_pairs
                ):
                    raise ProfileBuildError("Category vocabulary budget exceeded")
        text_fields = [normalize_query_text(product.title)]
        for key in CONTENT_ATTRIBUTES:
            if key in attributes:
                text_fields.extend(
                    sorted({normalize_query_text(value) for value in attributes[key].values})
                )
        tokens = tuple(
            dict.fromkeys(token for text in text_fields for token in profile_tokens(text))
        )[: recipe.max_product_tokens]
        updates += len(tokens) * len(categories)
        if updates > limits.max_term_updates:
            raise ProfileBuildError("Term update budget exceeded")
        corpus_terms.update(tokens)
        if len(corpus_terms) > limits.max_unique_terms:
            raise ProfileBuildError("Corpus vocabulary budget exceeded")
        example = ProfileExample(
            item_id=product.item_id,
            source_id=product.source_id,
            title=product.title,
            assigned_category_ids=tuple(sorted(product.category_ids)),
            input_sha256=digest,
        )
        for identifier in categories:
            subtree[identifier] += 1
            counter = category_terms[identifier]
            slots += sum(token not in counter for token in tokens)
            if (
                slots + len(measured_terms) + (titles.pairs if titles else 0)
                > limits.max_category_term_pairs
            ):
                raise ProfileBuildError("Category vocabulary budget exceeded")
            counter.update(tokens)
            if recipe.examples_per_category:
                examples[identifier] = sorted([*examples[identifier], example], key=example_order)[
                    : recipe.examples_per_category
                ]
    entries = []
    for identifier in sorted(taxonomy.by_id):
        terms = sorted(
            (
                ProfileTerm(
                    term=term, document_count=count, corpus_document_count=corpus_terms[term]
                )
                for term, count in category_terms[identifier].items()
                if count >= recipe.min_document_count
            ),
            key=term_order,
        )[: recipe.max_terms]
        category_phrases = phrases[identifier]
        entries.append(
            CategoryProfile(
                category_id=identifier,
                path=taxonomy.path(identifier),
                phrases=(
                    category_phrases[0],
                    *sorted(category_phrases[1:], key=lambda p: p.alias_id or ""),
                ),
                direct_products=direct[identifier],
                subtree_products=subtree[identifier],
                terms=tuple(terms),
                examples=tuple(examples[identifier]),
            )
        )
    artifact = CategoryProfileArtifact(
        schema_version=SCHEMAS[recipe.version],
        title_phrases=titles.finish(max(2, recipe.min_document_count)) if titles else None,
        measured_terms=tuple(
            MeasuredTerm(category_id=identifier, term=word, unit=unit, document_count=count)
            for (identifier, word, unit), count in sorted(measured_terms.items())
            if count >= recipe.min_document_count
        )
        if recipe.version in ("category-lexical-3", "category-lexical-4")
        else None,
        brands=tuple(sorted(brands)) if recipe.version != "category-lexical-1" else None,
        scope=scope,
        taxonomy_version=taxonomy.version,
        corpus_revision=corpus_revision,
        corpus_sha256=fingerprint(
            {"scope": scope.model_dump(mode="json"), "records": sorted(records.items())}
        ),
        aliases_sha256=fingerprint(
            [a.model_dump(mode="json") for _, a in sorted(reviewed.items())]
        ),
        recipe=recipe,
        recipe_definition_sha256=recipe.definition_sha256,
        products=len(records),
        labeled_products=labeled,
        profiles=tuple(entries),
    )
    raw = artifact_bytes(artifact)
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ProfileBuildError("Profile file exceeds its byte budget")
    manifest = CategoryProfileManifest(
        scope=scope,
        taxonomy_version=taxonomy.version,
        revision=revision,
        recipe_version=recipe.version,
        artifact_sha256="sha256:" + hashlib.sha256(raw).hexdigest(),
    )
    return LoadedCategoryProfiles(CategorySnapshot(taxonomy=taxonomy, profiles=manifest), artifact)
