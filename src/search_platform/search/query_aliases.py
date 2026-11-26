"""Bounded one-hop text interpretation, independent of filters and engine I/O."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from search_platform.contracts.profile_search import ProtectedIdentifier
from search_platform.search.normalization import normalize_query_text


@dataclass(frozen=True)
class AliasExpansion:
    queries: tuple[str, ...]
    rule_ids: tuple[str, ...] = ()

    def interpretation(self) -> dict[str, Any] | None:
        if not self.rule_ids:
            return None
        return {
            "original_query": self.queries[0],
            "expanded_queries": list(self.queries[1:]),
            "alias_rule_ids": list(self.rule_ids),
        }


def _projection(value: str) -> tuple[str, list[tuple[int, int]]]:
    """Retain offsets through casefold expansions and collapsed whitespace."""
    characters: list[str] = []
    offsets: list[tuple[int, int]] = []
    for i, character in enumerate(value):
        if character.isspace() or character == "\u200c":
            if characters and characters[-1] == " ":
                offsets[-1] = (offsets[-1][0], i + 1)
                continue
            folded = " "
        else:
            folded = unicodedata.normalize("NFC", character.casefold())
        characters.extend(folded)
        offsets.extend([(i, i + 1)] * len(folded))
    return "".join(characters), offsets


def _word(character: str) -> bool:
    return unicodedata.category(character)[0] in ("L", "M", "N") or character == "_"


def expand_query(
    query: str,
    rules: Sequence[dict[str, Any]],
    protected_identifiers: Sequence[ProtectedIdentifier] = (),
) -> AliasExpansion:
    """Apply at most eight leftmost-longest matches, with no recursive expansion.

    The preferred replacements form one complete query; second alternatives
    form at most one additional complete query. No Cartesian product is built.
    Keeping the original first preserves existing text retrieval.
    Numeric/code spans and explicitly selected identifiers are never replaced.
    """
    original = normalize_query_text(query)
    if not rules or not original:
        return AliasExpansion((original,))
    folded, offsets = _projection(original)
    blocked: list[tuple[int, int]] = []
    for token in re.finditer(r"\S+", original):
        text = token.group()
        if any(c.isnumeric() for c in text) or any(c in "_-/.:\\" for c in text):
            blocked.append(token.span())
    for selection in protected_identifiers:
        protected, _ = _projection(normalize_query_text(selection.value))
        start = 0
        while protected and (position := folded.find(protected, start)) >= 0:
            blocked.append((offsets[position][0], offsets[position + len(protected) - 1][1]))
            start = position + len(protected)
    matches: list[tuple[int, int, str, dict[str, Any]]] = []
    for rule in rules:
        source = rule["source"]
        start = 0
        while (position := folded.find(source, start)) >= 0:
            end = position + len(source)
            start = position + 1
            if position and _word(folded[position - 1]) or end < len(folded) and _word(folded[end]):
                continue
            first, last = offsets[position][0], offsets[end - 1][1]
            if any(first < right and last > left for left, right in blocked):
                continue
            matches.append((first, -last, rule["id"], rule))
    chosen: list[tuple[int, int, dict[str, Any]]] = []
    previous_end = 0
    for first, negative_last, _, rule in sorted(matches, key=lambda match: match[:3]):
        if first < previous_end:
            continue
        previous_end = -negative_last
        chosen.append((first, previous_end, rule))
        if len(chosen) == 8:
            break
    alternatives: list[str] = []
    for variant in (0, 1):
        pieces: list[str] = []
        previous_end = 0
        for first, last, rule in chosen:
            values = rule["alternatives"]
            pieces.extend((original[previous_end:first], values[min(variant, len(values) - 1)]))
            previous_end = last
        pieces.append(original[previous_end:])
        alternative = "".join(pieces)
        if alternative != original and len(alternative) <= 256 and alternative not in alternatives:
            alternatives.append(alternative)
    if alternatives:
        return AliasExpansion(
            (original, *alternatives), tuple(dict.fromkeys(rule["id"] for _, _, rule in chosen))
        )
    return AliasExpansion((original,))
