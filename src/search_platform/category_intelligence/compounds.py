"""Tenant-local compound label evidence derived from the verified title postings."""

import re
from collections import Counter
from collections.abc import Callable, Mapping

from search_platform.category_intelligence.title_evidence import TitlePhrase

Words = tuple[str, ...]
SEPARATOR = re.compile(r"[،,]|(?<!\w)و(?!\w)")
PERSIAN = re.compile(r"[ء-غف-يپچژکگۀی]+")
MAX_PARTS = 4


def spacing_key(words: Words) -> str | None:
    """A complete Persian span, never a substring or mixed-script identifier."""
    if not 1 <= len(words) <= MAX_PARTS:
        return None
    joined = "".join(words)
    return joined if PERSIAN.fullmatch(joined) else None


def label_parts(folded: str, tokenize: Callable[[str], Words]) -> tuple[Words, ...]:
    # The ordinary feature tokenizer drops conjunctions. Split before that step.
    parts = tuple(tokenize(piece) for piece in SEPARATOR.split(folded) if piece.strip())
    return parts if len(parts) > 1 and all(parts) else ()


class TitleStarts:
    """Aggregate observed spellings without counting a title twice per prefix."""

    def __init__(self, phrases: tuple[TitlePhrase, ...], categories: set[str]) -> None:
        self.counts: Counter[tuple[str, str]] = Counter()
        self.varied: set[tuple[str, str]] = set()
        for phrase in phrases:
            key = spacing_key(phrase.words)
            if not key:
                continue
            for row in phrase.support:
                if row.category_id in categories and row.first:
                    pair = row.category_id, key
                    if row.varied or pair in self.counts:
                        self.varied.add(pair)
                    self.counts[pair] += row.first

    def independent(
        self,
        category: str,
        words: Words,
        continuation: str | None,
        followers: Mapping[tuple[str, str, str], int],
        minimum: int,
    ) -> bool:
        key = spacing_key(words)
        if not key or (category, key) not in self.varied:
            return False
        count = self.counts[category, key]
        if continuation:
            # First-position counts alone would promote the left half of a
            # fixed expression. Require starts outside the longer expression.
            extended = self.counts[category, key + continuation]
            if continuation != words[0]:
                extended = max(extended, followers.get((category, words[0], continuation), 0))
            count -= extended
        return count >= minimum
