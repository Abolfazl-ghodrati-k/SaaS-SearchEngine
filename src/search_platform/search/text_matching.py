"""Bounded explicit V2 lexical choices, without fallback or new engine requests."""

from collections.abc import Sequence
from typing import Any

from search_platform.contracts.lexical_registry import CompiledSearchField
from search_platform.contracts.profile_search import ProtectedIdentifier
from search_platform.contracts.text_matching import TextMode
from search_platform.contracts.word_safety import word_script
from search_platform.search.normalization import normalize_query_text
from search_platform.search.query_aliases import AliasExpansion, expand_query


def expansion(
    query: str,
    rules: Sequence[dict[str, Any]],
    identifiers: Sequence[ProtectedIdentifier],
    mode: TextMode = "any_words",
) -> AliasExpansion:
    if mode in ("any_words", "all_words"):
        return expand_query(query, rules, identifiers)
    return AliasExpansion((normalize_query_text(query),))


def clause(
    field: CompiledSearchField, query: str, mode: TextMode, *, minimum_terms: int = 1
) -> dict[str, Any]:
    # Keyword identity fields always receive the unmodified complete query.
    if field.query_mode == "term":
        return {"term": {field.path: {"value": query, "boost": field.boost}}}
    value: dict[str, Any] = {"query": query, "boost": field.boost}
    if mode == "any_words":
        if minimum_terms > 1:
            # A single analyzed term remains searchable. Longer queries need
            # multiple matching terms in the same analyzed field.
            value["minimum_should_match"] = f"1<{minimum_terms}"
        return {"match": {field.path: value}}
    if mode == "all_words":
        return {"match": {field.path: {**value, "operator": "and"}}}
    if mode == "phrase":
        return {"match_phrase": {field.path: {**value, "slop": 0}}}
    if mode == "last_prefix":
        return {"match_phrase_prefix": {field.path: {**value, "slop": 0, "max_expansions": 16}}}
    if mode != "fuzzy":
        raise ValueError("Unsupported text matching mode")
    words = []
    changed = 0
    for word in query.split():
        parameters: dict[str, Any] = {"query": word, "operator": "and"}
        if changed < 2 and word_script(word) is not None:
            parameters.update(
                fuzziness=1, prefix_length=2, max_expansions=16, fuzzy_transpositions=False
            )
            changed += 1
        words.append({"match": {field.path: parameters}})
    return {"bool": {"must": words, "boost": field.boost}}
