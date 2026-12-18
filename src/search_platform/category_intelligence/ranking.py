"""Optional V2 ranking decisions, pinned once and replayed without inference."""

import json
import logging
import re
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from anyio import from_thread
from pydantic import Field, ValidationError, model_validator
from sqlalchemy import Connection, text

from search_platform.category_intelligence.compounds import spacing_key
from search_platform.category_intelligence.contracts import (
    CalibratedConfidence,
    CategoryBinding,
    CategoryPrediction,
    CategoryQuery,
    Contract,
    Digest,
    HeuristicConfidence,
    Identifier,
    ResolverIdentity,
    ResolverInput,
    Revision,
)
from search_platform.category_intelligence.lexical_resolver import (
    CONTEXT_ALIASES,
    MODIFIER_PATTERN,
    PersianCategoryResolver,
    category_tokens,
    spelling_forms,
)
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.profiles import LoadedCategoryProfiles, fold_text
from search_platform.category_intelligence.resolver import CategoryResolverRunner
from search_platform.category_intelligence.title_classifier import SPELLINGS
from search_platform.category_intelligence.vocabulary import ACCESSORIES, NEGATIONS, REFINEMENTS
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.tenancy.authentication import Claims

logger = logging.getLogger(__name__)
PLAN_LIMIT = 4096
CONTEXT_PATTERN = r"^[a-zء-غف-يپچژکگۀی]{2,64}( [a-zء-غف-يپچژکگۀی]{2,64}){0,7}$"
CONTEXT_PLANS = ("category-priority-4", "category-corrected-1")
SPELLING_PATTERN = r"^[ء-غف-يپچژکگۀی]{2,64}( [ء-غف-يپچژکگۀی]{2,64}){0,2}$"
SCRIPT = (
    "double base = _score / (1.0 + _score); "
    "return base + (doc['category_ids'].contains(params.category) ? params.weight : 0.0);"
)
MODIFIER_SCRIPT = "return 0.125 * _score / (1.0 + _score);"
PRIORITY_SCRIPT = "return 0.5 * _score / (1.0 + _score);"


class ProfileRegistration(Contract):
    directory: Annotated[str, Field(min_length=1, max_length=4096)]
    expected: CategoryBinding


class RankingDeployment(Contract):
    schema_version: Literal["1.0"] = "1.0"
    revision: Identifier
    bundles: Annotated[tuple[ProfileRegistration, ...], Field(max_length=32)]


class CategoryProof(Contract):
    category_id: Identifier
    incarnation: UUID
    head_revision: Revision


class CategoryBoostPlan(Contract):
    schema_version: Literal[
        "category-soft-1",
        "category-priority-1",
        "category-priority-2",
        "category-priority-3",
        "category-priority-4",
        "category-corrected-1",
        "category-meanings-1",
    ] = "category-priority-1"
    binding: CategoryBinding
    input_sha256: Digest
    resolver: ResolverIdentity
    modifier: Annotated[str, Field(pattern=MODIFIER_PATTERN)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    title_context: Annotated[str, Field(pattern=CONTEXT_PATTERN)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    title_spelling: Annotated[str, Field(pattern=SPELLING_PATTERN)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    category_id: Identifier | None = Field(default=None, exclude_if=lambda value: value is None)
    category_ids: Annotated[tuple[Identifier, ...], Field(max_length=16)] = Field(
        default=(), exclude_if=lambda value: not value
    )
    proofs: Annotated[tuple[CategoryProof, ...], Field(min_length=1, max_length=32)]
    weight: Annotated[float, Field(gt=0, le=1)] = 1.0

    @model_validator(mode="after")
    def bounded(self) -> Self:
        ids = [p.category_id for p in self.proofs]
        if (
            len(set(ids)) != len(ids)
            or self.binding.taxonomy_version is None
            or self.binding.profile_version is None
        ):
            raise ValueError("Invalid category boost path")
        if (self.schema_version == "category-priority-2") != (self.modifier is not None) or (
            self.modifier is not None and len(self.category_ids) != 1
        ):
            raise ValueError("A title modifier requires a single versioned category")
        if (self.schema_version == "category-priority-3") != (self.title_spelling is not None) or (
            self.title_spelling is not None and len(self.category_ids) != 1
        ):
            raise ValueError("A title spelling requires a single versioned category")
        if (self.schema_version in CONTEXT_PLANS) != (self.title_context is not None):
            raise ValueError("A title context requires a versioned plan")
        if self.schema_version == "category-soft-1":
            if self.category_ids or ids[-1] != self.category_id or self.weight > 0.10:
                raise ValueError("Invalid legacy soft category plan")
        elif (
            self.category_id is not None
            or not self.category_ids
            or len(set(self.category_ids)) != len(self.category_ids)
            or (
                not 2 <= len(self.category_ids) <= 3
                if self.schema_version == "category-meanings-1"
                else self.category_ids != tuple(sorted(self.category_ids))
            )
            or not set(self.category_ids) <= set(ids)
            or self.weight != 1.0
        ):
            raise ValueError("Invalid category priority plan")
        if len(json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode()) > PLAN_LIMIT:
            raise ValueError("Category ranking plan exceeds its context budget")
        return self


def supported(artifact: CompiledLexicalRegistry, request: ContextualFirst) -> bool:
    return (
        not request.protected_identifiers
        and not request.category_scopes
        and request.sort is None
        and request.grouping == "none"
        and request.text_mode == "any_words"
        and any(
            p.path == "category_ids" and p.indexed_type == "keyword" and p.doc_values
            for p in artifact.index_contract.properties
        )
    )


def _searches_title(artifact: CompiledLexicalRegistry) -> bool:
    return any(
        f.path == "title" and f.query_mode == "match" for f in artifact.search_contract.fields
    )


def _key(claims: Claims, generation: dict[str, Any]) -> tuple[str, str, UUID, int, int]:
    return (
        claims.tenant_id,
        claims.source_id,
        UUID(str(generation["generation_id"])),
        generation["version"],
        generation["epoch"],
    )


def _confident(prediction: CategoryPrediction) -> bool:
    if prediction.status != "predicted":
        return False
    members = prediction.family.members if prediction.family else prediction.candidates
    if not prediction.family and len(members) != 1 and prediction.schema_version != "1.2":
        return False
    return all(
        (
            isinstance(c.confidence, HeuristicConfidence)
            and c.confidence.strength in ("high", "medium")
        )
        or (isinstance(c.confidence, CalibratedConfidence) and c.confidence.probability >= 0.70)
        for c in members
    )


class CategoryRankingService:
    """One app-loop runner and immutable profiles, selected by an operator manifest."""

    def __init__(self, bundles: Iterable[LoadedCategoryProfiles]) -> None:
        registry = {}
        for bundle in bundles:
            scope = bundle.snapshot.profiles.scope
            if len(scope.source_ids) != 1:
                raise ValueError("V2 ranking requires a single-source profile binding")
            key = (
                scope.tenant_id,
                scope.source_ids[0],
                scope.generation_id,
                scope.generation_version,
                scope.generation_epoch,
            )
            if key in registry:
                raise ValueError("One profile version must be selected per serving scope")
            registry[key] = bundle
        self._bundles = MappingProxyType(registry)
        self._resolver = PersianCategoryResolver(registry.values())
        self._runner = CategoryResolverRunner(self._resolver)

    @classmethod
    def load(cls, manifest: Path) -> "CategoryRankingService":
        # This is deployment input, never a request-supplied path or self-pinned bundle.
        try:
            with manifest.open("rb") as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError("Ranking deployment exceeds its byte budget")
            deployment = RankingDeployment.model_validate_json(raw)
            bundles = [
                load_profile_bundle(manifest.parent / entry.directory, entry.expected)
                for entry in deployment.bundles
            ]
            return cls(bundles)
        except (OSError, ValueError):
            logger.warning("category_ranking_deployment_unavailable")
            return cls(())

    async def resolve(
        self,
        claims: Claims,
        generation: dict[str, Any],
        request: ContextualFirst,
        searches_title: bool = True,
    ) -> CategoryBoostPlan | None:
        if (
            request.protected_identifiers
            or request.category_scopes
            or request.sort is not None
            or request.grouping != "none"
            or request.text_mode != "any_words"
        ):
            return None
        bundle = self._bundles.get(_key(claims, generation))
        if bundle is None:
            return None
        query = CategoryQuery(text=request.q)
        answer = await self._runner.resolve(claims, query, bundle.snapshot.binding, bundle.snapshot)
        if not _confident(answer) or answer.resolver is None:
            if answer.reason in {"timeout", "busy", "unavailable", "invalid_result"}:
                logger.warning("category_ranking_fallback reason=%s", answer.reason)
            return None
        candidates = answer.family.members if answer.family else answer.candidates
        identifiers = sorted({i for c in candidates for i in c.path})
        modifier = (
            self._resolver.title_modifier(answer.binding, request.q, candidates[0].category_id)
            if len(candidates) == 1
            else None
        )
        # For a compound product, protect the complete title across
        # compatible branches before considering adjective/base variants.
        if (
            searches_title
            and modifier
            and len(category_tokens(request.q)) >= 3
            and re.fullmatch(CONTEXT_PATTERN, fold_text(request.q))
        ):
            modifier = None
        spelling = (
            self._resolver.title_spelling(answer.binding, request.q, candidates[0].category_id)
            if searches_title and not modifier and len(candidates) == 1
            else None
        )
        meanings = answer.schema_version == "1.2"
        category_ids = tuple(c.category_id for c in candidates)
        context = None
        corrected = False
        if searches_title and not (meanings or modifier or spelling):
            literal = " ".join(fold_text(request.q).split())
            if re.fullmatch(CONTEXT_PATTERN, literal) and not set(literal.split()) & NEGATIONS:
                alternate = self._resolver.retrieval_variant(
                    answer.binding, request.q, category_ids
                )
                if alternate and re.fullmatch(CONTEXT_PATTERN, alternate):
                    context = alternate
                    corrected = True
                elif len(category_ids) == 1 and " " in literal and bundle.artifact.title_phrases:
                    label = bundle.snapshot.taxonomy.by_id[category_ids[0]].label
                    # A query covering both sides of a compound label should
                    # retain lexical order between the two product types.
                    if "و" in label.split() and category_tokens(label) == category_tokens(literal):
                        context = None
                    else:
                        context = literal
        try:
            return CategoryBoostPlan(
                title_context=context,
                schema_version="category-corrected-1"
                if corrected
                else "category-priority-4"
                if context
                else "category-meanings-1"
                if meanings
                else "category-priority-3"
                if spelling
                else ("category-priority-2" if modifier else "category-priority-1"),
                title_spelling=spelling,
                modifier=modifier,
                binding=answer.binding,
                input_sha256=answer.input_sha256,
                resolver=answer.resolver,
                category_ids=category_ids if meanings else tuple(sorted(category_ids)),
                proofs=tuple(
                    CategoryProof(
                        category_id=i,
                        incarnation=bundle.snapshot.taxonomy.by_id[i].incarnation,
                        head_revision=bundle.snapshot.taxonomy.by_id[i].head_revision,
                    )
                    for i in identifiers
                ),
            )
        except ValidationError:
            return None

    def plan(
        self,
        claims: Claims,
        generation: dict[str, Any],
        artifact: CompiledLexicalRegistry,
        request: ContextualFirst,
    ) -> CategoryBoostPlan | None:
        if not supported(artifact, request) or _key(claims, generation) not in self._bundles:
            return None
        return from_thread.run(self.resolve, claims, generation, request, _searches_title(artifact))

    def suggestion_labels(
        self, claims: Claims, generation: dict[str, Any], plan: CategoryBoostPlan
    ) -> dict[str, str]:
        """Only expose labels from the exact profile that supplied this accepted plan."""
        bundle = self._bundles.get(_key(claims, generation))
        if (
            plan.schema_version != "category-meanings-1"
            or not bundle
            or bundle.snapshot.binding != plan.binding
        ):
            return {}
        nodes = bundle.snapshot.taxonomy.by_id
        labels = {i: nodes[i].label.strip() for i in plan.category_ids}
        # Disambiguate repeated leaf names with their nearest distinct ancestor.
        for label in set(labels.values()):
            ids = [i for i in plan.category_ids if nodes[i].label.strip() == label]
            if len(ids) < 2:
                continue
            paths = [bundle.snapshot.taxonomy.path(i)[:-1] for i in ids]
            for depth in range(1, max(map(len, paths)) + 1):
                parents = [
                    nodes[path[-depth]].label.strip() if len(path) >= depth else ""
                    for path in paths
                ]
                if len(set(parents)) == len(ids):
                    for i, parent in zip(ids, parents, strict=True):
                        if parent:
                            labels[i] = f"{label} · {parent}"
                    break
        return labels if len(set(labels.values())) == len(labels) else {}

    async def aclose(self) -> bool:
        return await self._runner.aclose()


def current_path(connection: Connection, claims: Claims, plan: CategoryBoostPlan) -> bool:
    """A bounded read inside the existing authenticated preparation transaction.

    All referenced ancestors must retain their pinned incarnation/head. Taxonomy
    references must still resolve to live identities. A changed path removes the
    optional boost; later PIT pages reuse their already accepted snapshot instead.
    """
    rows = (
        connection.execute(
            text("""SELECT i.entity_id,i.incarnation,i.head_revision
          FROM platform.catalog_identity i
          JOIN platform.catalog_category c USING(tenant_id,source_id,entity_type,entity_id)
          JOIN platform.catalog_identity t ON t.tenant_id=c.tenant_id AND t.source_id=c.source_id
            AND t.entity_type='taxonomy' AND t.entity_id=c.taxonomy->>'id'
            AND t.incarnation::text=c.taxonomy->>'incarnation' AND t.lifecycle='active'
          WHERE i.tenant_id=:tenant AND i.source_id=:source AND i.entity_type='category'
            AND i.entity_id=ANY(:ids) AND i.lifecycle='active' LIMIT 32"""),
            {
                "tenant": claims.tenant_id,
                "source": claims.source_id,
                "ids": [p.category_id for p in plan.proofs],
            },
        )
        .mappings()
        .all()
    )
    return {r["entity_id"]: (r["incarnation"], r["head_revision"]) for r in rows} == {
        p.category_id: (p.incarnation, p.head_revision) for p in plan.proofs
    }


def replay_plan(
    value: Any,
    claims: Claims,
    generation: dict[str, Any],
    artifact: CompiledLexicalRegistry,
    request: ContextualFirst,
) -> CategoryBoostPlan:
    # Corrupt replay state must fail the cursor, never silently change its order.
    plan = CategoryBoostPlan.model_validate_json(json.dumps(value))
    scope = plan.binding.scope
    if plan.title_context is not None:
        source = tuple(fold_text(request.q).split())
        target = tuple(plan.title_context.split())
        if not source or not _searches_title(artifact) or set(source) & NEGATIONS:
            raise ValueError("Invalid title context")
        if plan.schema_version == "category-corrected-1":
            alias = CONTEXT_ALIASES.get(source[:2])
            if not (
                (alias and target == alias + source[2:])
                or (SPELLINGS.get(source[0]) == target[0] and target[1:] == source[1:])
                or (target[0] in spelling_forms(source[0]) and target[1:] == source[1:])
            ):
                raise ValueError("Invalid title correction")
        elif source != target:
            raise ValueError("Title context changed")
    if plan.title_spelling is not None:
        original = tuple(fold_text(request.q).split())
        alternative = tuple(plan.title_spelling.split())
        if (
            not _searches_title(artifact)
            or original == alternative
            or spacing_key(original) != spacing_key(alternative)
        ):
            raise ValueError("Category title spelling changed")
    if (
        not supported(artifact, request)
        or (plan.modifier is not None and plan.modifier not in category_tokens(request.q))
        or scope.tenant_id != claims.tenant_id
        or scope.source_ids != (claims.source_id,)
        or scope.generation_id != UUID(str(generation["generation_id"]))
        or plan.input_sha256
        != ResolverInput(binding=plan.binding, query=CategoryQuery(text=request.q)).input_sha256
    ):
        raise ValueError("Category ranking context binding changed")
    return plan


def _title_weights(
    query: dict[str, Any], plan: CategoryBoostPlan, membership: dict[str, Any]
) -> list[dict[str, Any]]:
    """Reward precise matches across branches while keeping the lexical score within tiers."""
    context = plan.title_context
    assert context is not None
    words = context.split()
    head = words[0]
    complete = {"match": {"title": {"query": context, "operator": "and"}}}
    product = {"match": {"title": head}}
    if plan.schema_version == "category-corrected-1":
        lexical = query["bool"]
        if lexical.get("minimum_should_match") != 1 or not lexical.get("should"):
            raise ValueError("Expected the compiled V2 lexical query")
        # A supported correction can admit a title only in its selected branch.
        # Audience and accessory constraints stay required in the added clause.
        prefix = next((p for p in CONTEXT_ALIASES.values() if tuple(words[:2]) == p), None)
        required = list(prefix or (head,))
        required.extend(w for w in words[len(required) :] if w in REFINEMENTS | ACCESSORIES)
        lexical["should"].append(
            {
                "bool": {
                    "filter": [membership],
                    "must": [
                        {"match": {"title": {"query": " ".join(required), "operator": "and"}}}
                    ],
                    "should": [complete],
                }
            }
        )
    accessory = len(words) > 1 and (
        head in (ACCESSORIES - {"کیف"}) | {"سیم", "بند"}
        or words[:2] in (["کیف", "لپ"], ["کیف", "گوشی"], ["کیف", "تبلت"])
    )
    # A shared category is insufficient evidence of fit. A handle or
    # replacement part should not outrank a complete literal product.
    parts = {"دسته", "پایه", "یدکی", "قطعه", "میخ", "توری"}
    excluded = set() if accessory or set(words) & parts else parts
    if "طرح" not in words:
        excluded = excluded | {"طرح"}
    if "زنانه" in words and "مردانه" not in words:
        excluded = excluded | {"مردانه"}
    if "مردانه" in words and "زنانه" not in words:
        excluded = excluded | {"زنانه"}
    weights: list[dict[str, Any]] = [{"weight": 0.0}]

    def tier(weight: float, *filters: dict[str, Any]) -> None:
        clause: dict[str, Any] = {"filter": list(filters)}
        if excluded:
            clause["must_not"] = [{"match": {"title": " ".join(sorted(excluded))}}]
        weights.append({"filter": {"bool": clause}, "weight": weight})

    tier(1.0, complete)
    # For explicit audiences, body areas and design motifs a bare product
    # or partial category match can contradict the requested use.
    constrained = set(words) & {"کودک", "نوزاد", "زانو", "مچ", "گردن", "کمر", "طرح"}
    if accessory or constrained:
        return weights
    # Do not let membership displace lexical matches for a named series,
    # a material or a compound colour when the title lacks that detail.
    materials = [
        w for w in words if w in {"چرم", "طبیعی", "مصنوعی", "چرمی", "نخی", "حریر", "نقره", "طلا"}
    ]
    latin = any(w.isascii() for w in words)
    if not latin and len(words) >= 4 and len(materials) >= 2:
        specific = " ".join(dict.fromkeys([*words[:2], *materials]))
        tier(0.9, {"match": {"title": {"query": specific, "operator": "and"}}})
        return weights
    compound_color = any(
        a in {"سرمه", "سورمه", "فیروزه", "قهوه"} and b == "ای"
        for a, b in zip(words, words[1:], strict=False)
    )
    if materials or latin or compound_color:
        # A size or fabric alone can match a completely different product.
        # Require the selected type and explicit audience for a weaker boost.
        audience = [w for w in words if w in {"مردانه", "زنانه", "دخترانه", "پسرانه", "بارداری"}]
        if audience:
            target = {"match": {"title": {"query": " ".join(audience), "operator": "and"}}}
            tier(0.5, membership, product, target)
            tier(0.2, membership, target)
        elif compound_color and len(words) == 3 and not materials and not latin:
            tier(0.5, membership, product)
        return weights
    if len(words) >= 3:
        partial = {"match": {"title": {"query": context, "minimum_should_match": "75%"}}}
        tier(0.75, membership, product, partial)
    tier(0.5, membership, product)
    tier(0.2, membership)
    return weights


def apply_boost(body: dict[str, Any], plan: CategoryBoostPlan) -> dict[str, Any]:
    result = deepcopy(body)
    if plan.schema_version != "category-soft-1":
        membership = {"terms": {"category_ids": list(plan.category_ids)}}
        if plan.title_spelling is not None:
            # V2 compiles all eligibility filters outside the lexical should list.
            # Require both title adjacency and membership for the extra branch.
            lexical = result["query"]["bool"]
            if lexical.get("minimum_should_match") != 1 or not lexical.get("should"):
                raise ValueError("Expected the compiled V2 lexical query")
            lexical["should"].append(
                {
                    "bool": {
                        "filter": [membership],
                        "must": [
                            {"match_phrase": {"title": {"query": plan.title_spelling, "slop": 0}}}
                        ],
                    }
                }
            )
        functions: list[dict[str, Any]] = [{"filter": membership, "weight": 1.0}, {"weight": 0.0}]
        script = PRIORITY_SCRIPT
        ceiling = 1.0
        if plan.title_context is not None:
            functions = _title_weights(result["query"], plan, membership)
            script = MODIFIER_SCRIPT
        if plan.modifier is not None:
            # Score bands stay inside [1, 1.5) and cannot admit new hits.
            # The exact adjective outranks an attested base, then other matches.
            script = MODIFIER_SCRIPT
            ceiling = 1.36
            for term, weight in ((plan.modifier, ceiling), (plan.modifier[:-1], 1.18)):
                functions.append(
                    {
                        "filter": {"bool": {"filter": [membership, {"match": {"title": term}}]}},
                        "weight": weight,
                    }
                )
        # Native filters evaluate membership. Only the lexical score is scripted,
        # so scoring never needs script access to a nested hit's field lookup.
        result["query"] = {
            "bool": {
                "must": [
                    {
                        "function_score": {
                            "query": {
                                "script_score": {
                                    "query": result["query"],
                                    "script": {"lang": "painless", "source": script},
                                }
                            },
                            "functions": functions,
                            "score_mode": "max",
                            "boost_mode": "sum",
                            "max_boost": ceiling,
                        }
                    }
                ]
            }
        }
        return result
    result["query"] = {
        "bool": {
            "must": [
                {
                    "script_score": {
                        "query": result["query"],
                        "script": {
                            "lang": "painless",
                            "source": SCRIPT,
                            "params": {"category": plan.category_id, "weight": plan.weight},
                        },
                    }
                }
            ]
        }
    }
    return result
