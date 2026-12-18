"""Small tenant-local classifier using sufficient statistics from schema 1.3.

Use a leading title phrase as a class prior and conditional term frequencies
to distinguish its readings. The output is an ordinal decision, never a
calibrated probability. No query labels or customer activity enter training.
"""

from typing import TYPE_CHECKING

from search_platform.category_intelligence.compounds import Words
from search_platform.category_intelligence.vocabulary import (
    ACCESSORIES,
    ATTRIBUTE_TERMS,
    MODIFIER_ALIASES,
    NEGATIONS,
    NEUTRAL_WORDS,
    REFINEMENTS,
    TYPE_MODIFIERS,
)

if TYPE_CHECKING:
    from search_platform.category_intelligence.lexical_resolver import (
        LexicalResolverPolicy,
        _Budget,
        _Catalog,
    )

# Reviewed single-token orthographic variants. A correction still needs a
# real product type and can never replace an attested literal or brand.
SPELLINGS = {
    "مصواک": "مسواک",
    "سندل": "صندل",
    "دسکش": "دستکش",
    "کالسگه": "کالسکه",
    "پیرهن": "پیراهن",
    "اصباب": "اسباب",
}
AUDIENCE = frozenset({"مردانه", "زنانه", "دخترانه", "پسرانه", "کودک", "نوزاد", "بچگانه"})
DETAILS = frozenset(
    """
    فانتزی تاشو اصلی برزنتی سفالی سرامیکی چوبی کلاسیک لوکس کلکسیونی
    سالمندان مبتدی سالم آموزشی دیواری حرارتی دودی خانگی خونگی تازه معطر
    بکر محلی دستباف بافتنی طبیعی چرمی طلا نقره ظریف میخی پشمی لش
    دیجیتالی سایز صفر قهوه سرمه سورمه ای رنگ رنگی مسافرتی پنبه نخ
    کلاه دار تیره روشن نود palette ساده سه بعدی زمستانی تابستانی نوزادی
    جیبی کاغذی هوشمند دست ساز دوز مدرسه دانش اموزی بندی ضد اشک
    قابل حمل مهر بارداری بی فنر پوشانندگی بالا خشک محکم نرم کمد
    خط دار برگ اسکارف پیک نیک
    """.split()
)
RECIPE = {
    "version": "title-prefix-bayes-3",
    "spellings": SPELLINGS,
    "audience": sorted(AUDIENCE),
    "details": sorted(DETAILS),
}


def corrected_head(catalog: "_Catalog", word: str) -> str | None:
    if (
        word in catalog.title_words
        or word in catalog.terms
        or word in catalog.words
        or word in catalog.brands
    ):
        return None
    target = SPELLINGS.get(word)
    if target and (target,) in catalog.starts:
        return target
    return None


def classify(
    catalog: "_Catalog", text: str, policy: "LexicalResolverPolicy", budget: "_Budget"
) -> tuple[Words, tuple[str, ...]] | None:
    """Back off to a supported prefix only when the rest of the intent is explained."""
    spans = text.split()
    if not 1 <= len(spans) <= min(8, policy.max_query_tokens):
        return None
    if set(spans) & (NEGATIONS | {"طرح", "یا", "و", "بیدون", "غیر"}):
        return None
    # Retain ordinary size and pack quantities. Do not silently drop IDs,
    # punctuation boundaries, or measurements from the classifier input.
    for i, span in enumerate(spans):
        if any(c.isdigit() for c in span):
            if not (
                i
                and span.isdecimal()
                and len(span) <= 3
                and (spans[i - 1] == "سایز" or spans[i + 1 : i + 2] in (["رنگ"], ["برگ"], ["عددی"]))
            ):
                return None
        elif not span.isalpha():
            return None
    words, brands, _ = catalog.query_features(text)
    if not words or any(s.start == 0 for s in brands):
        return None
    ignored = {i for span in brands for i in span}
    words = tuple(w for i, w in enumerate(words) if i not in ignored)
    if not words or set(words) & NEGATIONS:
        return None
    if (
        words[:2] == ("دست", "بند")
        and words[:2] not in catalog.starts
        and ("دستبند",) in catalog.starts
    ):
        words = ("دستبند", *words[2:])
    if words[0] in {"دستگاه", "محصولات"} and len(words) > 2 and words[1:] in catalog.phrases:
        words = words[1:]
    edit = corrected_head(catalog, words[0])
    if edit:
        words = (edit, *words[1:])
        # A partial correction must not displace a complete supported
        # product already present in the unedited suffix.
        if len(words) >= 3 and words[1:] in catalog.starts and words not in catalog.starts:
            return None
    if words[0] in NEUTRAL_WORDS | REFINEMENTS | TYPE_MODIFIERS | {"مدل", "رنگ"}:
        return None
    requested = set(words) & AUDIENCE
    if len(requested) > 1:
        return None
    # A complete literal product label can establish the type even in a
    # small catalog. This does not authorize an edit or a partial label.
    if not edit and len(spans) > 1:
        for size in range(min(4, len(words)), 0, -1):
            phrase = words[:size]
            rest = set(words[size:])
            if rest - DETAILS - NEUTRAL_WORDS - TYPE_MODIFIERS - AUDIENCE:
                continue
            labels = catalog.phrases.get(phrase, ())
            budget.visit(len(labels))
            if len(labels) != 1:
                continue
            identifier = labels[0].category_id
            profile = catalog.loaded.artifact.by_category[identifier]
            if catalog.labels[identifier] != phrase or not profile.direct_products:
                continue
            if not requested <= catalog.names[identifier]:
                continue
            if size == 1 and (len(catalog.heads.get(words[0], ())) != 1 or words[0] in ACCESSORIES):
                continue
            if size == 1 and len(catalog.starts.get(phrase, {})) > 1:
                continue
            if size == 1 and not (profile.direct_products >= 2 and rest & DETAILS):
                continue
            return phrase, (identifier,)
    for length in range(min(len(words), 3), 0, -1):
        prefix = words[:length]
        rows = catalog.starts.get(prefix)
        if not rows:
            continue
        budget.visit(len(rows))
        if len(rows) > policy.max_candidates:
            return None
        if length == 1 and words[0] in ACCESSORIES | {"سیم", "بند", "پایه", "قطعه"}:
            return None
        tail = set(words[length:])
        if tail & ACCESSORIES:
            return None
        # Reject embedded products and unfamiliar suffixes. A local context
        # posting must link a non-modifier to this particular leading term.
        unknown = tail - DETAILS - REFINEMENTS - AUDIENCE - TYPE_MODIFIERS - NEUTRAL_WORDS
        # A family must share its literal product name after removing only
        # audience qualifiers. Require independent starting-title evidence.
        if not (requested or unknown or edit or set(prefix) & ACCESSORIES):
            named = tuple(
                sorted(
                    i
                    for i in rows
                    if catalog.local_names[i] & AUDIENCE
                    and tuple(t for t in catalog.labels[i] if t not in AUDIENCE) == prefix
                    and rows[i] >= policy.min_term_support
                )
            )
            if 2 <= len(named) <= 16 and 2 * sum(rows[i] for i in named) >= sum(rows.values()):
                return prefix, named
        if len(spans) == 1:
            return None
        scores: dict[str, float] = {}
        total_starts = sum(rows.values())
        for identifier, count in rows.items():
            budget.visit(1 + len(tail))
            label = catalog.local_names[identifier]
            names = catalog.names[identifier]
            # A follower posting binds only to the first word. It cannot
            # prove that an author or brand qualifies a longer expression.
            if length > 1 and unknown - names - ATTRIBUTE_TERMS:
                continue
            # An audience label alone cannot turn a small incidental
            # posting in a general department into a strong product match.
            if words[0] not in label and count * 10 < total_starts:
                # The tokenizer folds audience words, but the title index
                # retains their original form. Check the literal pair too.
                if not (
                    length == 1
                    and len(spans) >= 2
                    and spans[0] == words[0]
                    and MODIFIER_ALIASES.get(spans[1], spans[1]) in requested
                    and identifier in catalog.starts.get(tuple(spans[:2]), {})
                ):
                    continue
            if words[0] in {"سیم", "بند", "قاب", "کاور", "محافظ", "پایه"} and words[0] not in label:
                continue
            if (
                requested
                and words[0] not in label
                and count < policy.min_term_support + 2
                and length > 1
                and set(prefix[1:]) <= AUDIENCE
            ):
                continue
            if (identifier, prefix) in catalog.fixed_prefixes and not tail:
                continue
            if requested and names & AUDIENCE and not requested <= names:
                continue
            if requested & {"کودک", "نوزاد", "بچگانه", "دخترانه", "پسرانه"} and not (
                requested <= names
                or requested <= set(prefix)
                or all(
                    catalog.local_followers.get((identifier, words[0], w), 0)
                    >= policy.min_term_support
                    for w in requested
                )
            ):
                continue
            if any(
                w not in names
                and catalog.local_followers.get((identifier, words[0], w), 0)
                < policy.min_term_support
                for w in unknown
            ):
                continue
            if any(w in catalog.heads and w not in label and w not in DETAILS for w in unknown):
                continue
            # A bare head shared with a different label needs a local phrase
            # or explicit audience. A trailing mention cannot establish type.
            if (
                length == 1
                and words[0] not in label
                and prefix not in catalog.title_types
                and not (requested & names)
            ):
                continue
            if edit and words[0] not in label and length == 1:
                continue
            # Laplace smoothing uses all starts for this head in the branch.
            # Ignore a suffix feature with no observations across the catalog.
            total = catalog.starts.get(words[:1], {}).get(identifier, count)
            score = float(count)
            for term in sorted(tail):
                if term in label:
                    score *= 4
                if catalog.followers[words[0], term] >= policy.min_term_support:
                    hits = catalog.local_followers.get((identifier, words[0], term), 0)
                    score *= (min(hits, total) + 1) / (total + 2)
            scores[identifier] = score
        if not scores:
            return None
        best = max(scores, key=lambda i: scores[i])
        if len(scores) > 1 and 100 * scores[best] < policy.min_title_dominance_percent * sum(
            scores.values()
        ):
            return None
        if (
            length == 1
            and len(rows) > 1
            and not (requested or unknown)
            and 100 * rows[best] < policy.min_title_dominance_percent * total_starts
        ):
            return None
        if length == 1 and not tail and not (edit or ignored or len(spans) > len(words)):
            return None
        return prefix, (best,)
    return None
