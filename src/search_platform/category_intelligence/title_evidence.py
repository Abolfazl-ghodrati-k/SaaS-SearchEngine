"""Bounded title-position statistics. Built once from categorized tenant products."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import Field, model_validator

from search_platform.category_intelligence.contracts import Contract, Identifier

WINDOW = 12
MAX_PHRASE = 3
# Only introductory language, never product types.
INTRODUCTIONS = (
    ("فروش", "ویژه"),
    ("پیشنهاد", "ویژه"),
    ("جدید",),
    ("اصل",),
    ("اورجینال",),
    ("خرید",),
    ("برند",),
    ("مارک",),
)
TITLE_RECIPE = {
    "window": WINDOW,
    "max_phrase": MAX_PHRASE,
    "introductions": INTRODUCTIONS,
    "position": "first-occurrence-after-introductions-brand-model",
    "context": "leading-word-direct-category-title-count",
}
Count = Annotated[int, Field(ge=0, le=2_000_000)]


class TitleSupport(Contract):
    category_id: Identifier
    documents: Annotated[int, Field(ge=1, le=2_000_000)]
    first: Count
    second: Count
    varied: bool

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.first + self.second > self.documents or (self.varied and self.first < 2):
            raise ValueError("Invalid title position counts")
        return self


class TitleContext(Contract):
    category_id: Identifier
    head: Annotated[str, Field(min_length=2, max_length=64)]
    documents: Annotated[int, Field(ge=1, le=2_000_000)]


class TitlePhrase(Contract):
    words: Annotated[tuple[str, ...], Field(min_length=1, max_length=MAX_PHRASE)]
    contexts: Annotated[tuple[TitleContext, ...], Field(max_length=1_000_000)]
    support: Annotated[tuple[TitleSupport, ...], Field(min_length=1, max_length=20_000)]


@dataclass(slots=True)
class _Counts:
    documents: int = 0
    first: int = 0
    second: int = 0
    first_title: str | None = None
    varied: bool = False


class TitleStatistics:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, ...], dict[str, _Counts]] = defaultdict(dict)
        self.heads: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
        self.pairs = 0

    def add(
        self,
        tokens: tuple[str, ...],
        prefixes: tuple[tuple[str, ...], ...],
        categories: tuple[str, ...],
        title: str,
    ) -> int:
        # Structured brand and model prefixes are local to this product. A different
        # product may use the very same word as its type.
        while tokens:
            skip = max(
                (len(p) for p in (*INTRODUCTIONS, *prefixes) if p and tokens[: len(p)] == p),
                default=0,
            )
            if not skip:
                break
            tokens = tokens[skip:]
        tokens = tokens[:WINDOW]
        seen: set[tuple[str, ...]] = set()
        for start in range(len(tokens)):
            for size in range(1, min(MAX_PHRASE, len(tokens) - start) + 1):
                phrase = tokens[start : start + size]
                if phrase in seen:
                    continue
                seen.add(phrase)
                if start and size == 1:
                    heads = self.heads[phrase[0]]
                    for category in categories:
                        if (category, tokens[0]) not in heads:
                            self.pairs += 1
                        heads[category, tokens[0]] += 1
                rows = self.rows[phrase]
                for category in categories:
                    support = rows.get(category)
                    if support is None:
                        rows[category] = support = _Counts()
                        self.pairs += 1
                    support.documents += 1
                    if start == 0:
                        support.first += 1
                        if support.first_title is None:
                            support.first_title = title
                        elif support.first_title != title:
                            support.varied = True
                    elif start == 1:
                        support.second += 1
        return len(seen) * len(categories)

    def finish(self, minimum: int) -> tuple[TitlePhrase, ...]:
        result = []
        for words, rows in sorted(self.rows.items()):
            # A phrase must recur within a branch. Keep its weaker postings
            # too, so competing categories and modifier uses remain visible.
            if not any(r.documents >= minimum for r in rows.values()):
                continue
            if len(words) > 1 and not any(r.first >= minimum for r in rows.values()):
                continue
            result.append(
                TitlePhrase(
                    words=words,
                    contexts=tuple(
                        TitleContext(category_id=category, head=head, documents=count)
                        for (category, head), count in sorted(self.heads[words[0]].items())
                    )
                    if len(words) == 1
                    else (),
                    support=tuple(
                        TitleSupport(
                            category_id=identifier,
                            documents=r.documents,
                            first=r.first,
                            second=r.second,
                            varied=r.varied,
                        )
                        for identifier, r in sorted(rows.items())
                    ),
                )
            )
        return tuple(result)


def infer_types(
    phrase: TitlePhrase,
    *,
    diverse: set[str],
    sizes: dict[str, int],
    names: dict[str, frozenset[str]],
    minimum: int,
    dominance: int,
    concentration: int,
) -> tuple[str, ...]:
    """Require both category specificity and evidence of a head role."""
    starts = sum(row.first for row in phrase.support)
    # First, second and later occurrences have weights 8, 2 and 1.
    weight = sum(7 * row.first + row.second + row.documents for row in phrase.support)
    contenders = []
    for row in phrase.support:
        category = row.category_id
        if not row.varied or row.first < minimum:
            continue
        if (
            row.first < minimum + 2
            and 100 * row.first < concentration * sizes[category]
            and category not in diverse
            and not set(phrase.words) <= names[category]
        ):
            continue
        if 100 * row.first >= dominance * starts and 2 * 8 * row.first >= weight:
            return (category,)
        contenders.append(row)
    # Preserve genuine competition for a compound instead of falling back
    # to an embedded word. The resolver's ambiguity limits still apply.
    combined = sum(row.first for row in contenders)
    if (
        len(phrase.words) > 1
        and len(contenders) > 1
        and 100 * combined >= dominance * starts
        and 2 * 8 * combined >= weight
    ):
        return tuple(row.category_id for row in contenders)
    return ()
