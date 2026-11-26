"""Explicit, bounded spelling alternatives from the same visible indexed snapshot.

Candidate collection preserves the compiled scope; it never uses the engine's
unfiltered term dictionary and never changes the original search query.
"""

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from search_platform.contracts.contextual_facets import ContextualFirst, CorrectionReason
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.word_safety import word_script as script
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import complete_shards
from search_platform.search.normalization import normalize_query_text

AGGREGATION = "query_correction"
CANDIDATE_LIMIT = 16
SOURCE = [
    "tenant_id",
    "item_id",
    "incarnation",
    "canonical_revision",
    "projection_revision",
    "projection_hash",
    "title",
]


@dataclass(frozen=True)
class Token:
    original: str
    start: int
    end: int
    script: str


def plan(
    artifact: CompiledLexicalRegistry, request: ContextualFirst
) -> tuple[list[Token], CorrectionReason]:
    if request.text_mode != "any_words":
        return [], "unsupported_query"
    if request.protected_identifiers:
        return [], "protected_query"
    if request.grouping != "none" or not any(
        f.path == "title" and f.query_mode == "match" for f in artifact.search_contract.fields
    ):
        return [], "unsupported_query"
    words = list(re.finditer(r"\S+", normalize_query_text(request.q)))
    if len(words) > 8:
        return [], "unsupported_query"
    tokens = [
        Token(m.group(), m.start(), m.end(), kind)
        for m in words
        if (kind := script(m.group())) is not None
    ][:2]
    return tokens, "unsupported_query" if not tokens else "no_candidate"


def aggregation(body: dict[str, Any], query: str, tokens: list[Token]) -> dict[str, Any]:
    """Use the pre-retrieval, frozen scope; no optional inner-hit work is copied."""
    scope = deepcopy(body["query"]["bool"])
    scope.pop("should", None)
    scope.pop("minimum_should_match", None)
    buckets = {}
    for i, token in enumerate(tokens):
        predicates: list[dict[str, Any]] = [
            {
                "match": {
                    "title": {
                        "query": token.original,
                        "fuzziness": 1,
                        "prefix_length": 2,
                        "max_expansions": 16,
                        "fuzzy_transpositions": False,
                        "operator": "and",
                    }
                }
            }
        ]
        rest = query[: token.start] + " " + query[token.end :]
        if rest.strip():
            predicates.append({"match": {"title": {"query": rest, "operator": "and"}}})
        scoped = {**deepcopy(scope), "must": [*scope.get("must", []), *predicates]}
        buckets[f"t{i}"] = {
            "filter": {"bool": scoped},
            "aggs": {
                "candidates": {
                    "top_hits": {
                        "size": CANDIDATE_LIMIT,
                        "sort": [{"item_id": "asc"}],
                        "_source": SOURCE,
                    }
                }
            },
        }
    return {"global": {}, "aggs": buckets}


def one_edit(left: str, right: str) -> bool:
    """Exactly one insertion, deletion or substitution, with a stable prefix."""
    left, right = left.casefold(), right.casefold()
    if left == right or left[:2] != right[:2] or abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right, strict=True)) == 1
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    offset = next((i for i, (a, b) in enumerate(zip(shorter, longer)) if a != b), len(shorter))
    return shorter[offset:] == longer[offset + 1 :]


def result(
    reason: CorrectionReason, suggestions: list[dict[str, str]] | None = None
) -> dict[str, Any]:
    return {
        "status": "suggested" if suggestions else "abstained",
        "reason": "unique_single_edit" if suggestions else reason,
        "automatic": False,
        "suggestions": suggestions or [],
    }


def parse(
    adapter: OpenSearch,
    payload: dict[str, Any],
    tenant: str,
    query: str,
    tokens: list[Token],
    reason: CorrectionReason,
    item_total: int,
) -> dict[str, Any]:
    if item_total:
        return result("results_present")
    if not tokens:
        return result(reason)
    complete_shards(payload)
    suggestions = []
    try:
        root = payload["aggregations"][AGGREGATION]
        for i, token in enumerate(tokens):
            bucket = root[f"t{i}"]
            count = bucket["doc_count"]
            hits = bucket["candidates"]["hits"]
            total = hits["total"]
            if (
                type(count) is not int
                or count < 0
                or not isinstance(hits["hits"], list)
                or total != {"value": count, "relation": "eq"}
                or type(total["value"]) is not int
                or len(hits["hits"]) != min(count, CANDIDATE_LIMIT)
            ):
                raise ValueError
            # Validate the bounded identity envelope even on overflow.
            candidates = adapter.parse_candidate_payload(
                {"timed_out": payload["timed_out"], "_shards": payload["_shards"], "hits": hits},
                CANDIDATE_LIMIT,
                tenant,
            )
            if count > CANDIDATE_LIMIT:
                return result("candidate_limit")
            replacements: dict[str, str] = {}
            for candidate in candidates:
                for word in re.findall(r"\S+", candidate["title"]):
                    if script(word) == token.script and one_edit(token.original, word):
                        replacements.setdefault(word.casefold(), word)
            if len(replacements) > 1:
                return result("ambiguous")
            if replacements:
                replacement = next(iter(replacements.values()))
                alternative = query[: token.start] + replacement + query[token.end :]
                if len(alternative) <= 256:
                    suggestions.append(
                        {"q": alternative, "original": token.original, "replacement": replacement}
                    )
        return result("no_candidate", suggestions)
    except (KeyError, TypeError, ValueError) as exc:
        raise EngineFailure("ENGINE_CORRECTION_RESPONSE_INVALID") from exc
