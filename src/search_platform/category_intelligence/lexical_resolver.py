"""First bounded Persian query-category baseline over verified tenant profiles."""

import asyncio
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal, NamedTuple

from pydantic import Field

from search_platform.category_intelligence.compounds import (
    MAX_PARTS,
    PERSIAN,
    SEPARATOR,
    TitleStarts,
    Words,
    label_parts,
    spacing_key,
)
from search_platform.category_intelligence.contracts import (
    CategoryBinding,
    CategoryCandidate,
    CategoryFamily,
    CategoryPrediction,
    CategorySnapshot,
    Contract,
    EvidenceKind,
    HeuristicConfidence,
    ResolverIdentity,
    ResolverInput,
    ResolverManifest,
    fingerprint,
)
from search_platform.category_intelligence.measurements import (
    MEASUREMENT_RECIPE,
    extract_measurements,
)
from search_platform.category_intelligence.profiles import (
    ARABIC_MARKS,
    CODE_PUNCTUATION,
    LETTER_FOLD,
    WORD,
    LoadedCategoryProfiles,
    ProfileArtifactError,
    fold_text,
)
from search_platform.category_intelligence.title_classifier import (
    RECIPE,
    SPELLINGS,
    classify,
    corrected_head,
)
from search_platform.category_intelligence.title_evidence import MAX_PHRASE, infer_types
from search_platform.category_intelligence.vocabulary import (
    ACCESSORIES,
    ATTRIBUTE_TERMS,
    DEFAULT_RULES,
    FUNCTION_WORDS,
    HOMOPHONES,
    MODIFIER_ALIASES,
    NEGATIONS,
    NEUTRAL_PHRASES,
    NEUTRAL_WORDS,
    PROFILE_NOUNS,
    REFINEMENTS,
    TYPE_MODIFIERS,
    ProductTypeRule,
)

_BRAND_FOLDS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩-‐–", "01234567890123456789   ")
_BRAND_MARKERS = frozenset({"برند", "مارک", "brand"})
_GENERIC_BRANDS = frozenset({"متفرقه", "بدون برند", "no brand", "unbranded"})
_MAX_BRAND_WORDS = 8
_NON_PRODUCT_FORMS = ACCESSORIES | NEGATIONS | REFINEMENTS | TYPE_MODIFIERS | NEUTRAL_WORDS
MODIFIER_PATTERN = r"^[آ-غفقکگلمنوهیپچژ]{3,63}ی$"


# Phrase-level language equivalents require matching tenant inventory. Never
# reinterpret لی or روژ independently or edit a brand or explicit subtype.
CONTEXT_ALIASES: Mapping[Words, Words] = {
    ("شلوار", "لی"): ("شلوار", "جین"),
    ("شلوار", "جیم"): ("شلوار", "جین"),
    ("روژ", "لب"): ("رژ", "لب"),
}


def spelling_forms(word: str) -> set[str]:
    if not 5 <= len(word) <= 24 or not PERSIAN.fullmatch(word):
        return set()
    forms = {word[:-2] + "ان"} if word.endswith("ون") else set()
    for i in range(2, len(word) - 1):
        if word[i] == "ی" and "ی" not in (word[i - 1], word[i + 1]):
            forms.add(word[:i] + word[i + 1 :])
    return forms


def _span_tokens(span: str) -> tuple[str, ...]:
    if any(c.isnumeric() or c in CODE_PUNCTUATION for c in span):
        return ()
    return tuple(
        MODIFIER_ALIASES.get(token, token)
        for token in WORD.findall(span)
        if 2 <= len(token) <= 64 and token not in FUNCTION_WORDS
    )


def category_tokens(text: str) -> tuple[str, ...]:
    """Keep product nouns such as رنگ, which the product-statistics recipe omits."""
    return tuple(token for span in fold_text(text).split() for token in _span_tokens(span))


def _brand_key(folded: str) -> str:
    # Keep digits, initials and function words. Dropping them could turn an entire
    # brand such as "361 درجه" into a match for the ordinary word "درجه".
    return " ".join(folded.translate(_BRAND_FOLDS).split())


class LexicalResolverPolicy(Contract):
    max_bundles: Annotated[int, Field(ge=1, le=256)] = 32
    max_index_entries: Annotated[int, Field(ge=1, le=50_000_000)] = 2_000_000
    max_query_tokens: Annotated[int, Field(ge=1, le=64)] = 32
    max_candidate_visits: Annotated[int, Field(ge=1, le=100_000)] = 4096
    max_candidates: Annotated[int, Field(ge=1, le=4096)] = 512
    min_title_dominance_percent: Annotated[int, Field(ge=51, le=100)] = 75
    min_diverse_heads: Annotated[int, Field(ge=2, le=100)] = 5
    min_noun_support: Annotated[int, Field(ge=3, le=1000)] = 10
    min_noun_specificity_percent: Annotated[int, Field(ge=51, le=100)] = 80
    min_term_support: Annotated[int, Field(ge=2, le=1000)] = 3
    min_specificity_percent: Annotated[int, Field(ge=1, le=100)] = 50
    min_concentration_percent: Annotated[int, Field(ge=1, le=100)] = 20


class _BudgetExceeded(Exception):
    pass


@dataclass
class _Budget:
    remaining: int

    def visit(self, count: int = 1) -> None:
        self.remaining -= count
        if self.remaining < 0:
            raise _BudgetExceeded()


@dataclass(frozen=True)
class _Signal:
    category_id: str
    reasons: tuple[EvidenceKind, ...]
    exact: bool = False


@dataclass(frozen=True)
class _Unit:
    start: int
    end: int
    signals: tuple[_Signal, ...]


class _Score(NamedTuple):
    """Ordered evidence. Ties are retained, never decided by ID or popularity."""

    qualified_phrase: bool = False
    measured: bool = False
    exact_measured_label: bool = False
    modifier_penalty: int = 0
    named_context: int = 0
    statistical: bool = False
    brand: bool = False


class _Catalog:
    def __init__(
        self, loaded: LoadedCategoryProfiles, budget: _Budget, policy: LexicalResolverPolicy
    ) -> None:
        self.loaded = loaded
        brands: set[str] = set()
        for label in loaded.artifact.brands or ():
            name = _brand_key(fold_text(label))
            if (
                name in _GENERIC_BRANDS
                or not any(c.isalpha() for c in name)
                or len(name.split()) > _MAX_BRAND_WORDS
            ):
                continue
            budget.visit()
            brands.add(name)
        self.brands = frozenset(brands)
        compounds: dict[str, tuple[Words, ...]] = {}
        phrases: dict[tuple[str, ...], list[_Signal]] = defaultdict(list)
        prefixes: dict[tuple[str, ...], list[_Signal]] = defaultdict(list)
        heads: dict[str, list[_Signal]] = defaultdict(list)
        words: dict[str, set[str]] = defaultdict(set)
        terms: dict[str, set[str]] = defaultdict(set)
        measured: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
        for row in loaded.artifact.measured_terms or ():
            budget.visit()
            measured[row.term, row.unit][row.category_id] = row.document_count
        self.measured = dict(measured)
        self.paths = {p.category_id: p.path for p in loaded.artifact.profiles}
        self.names: dict[str, frozenset[str]] = {}
        self.local_names: dict[str, frozenset[str]] = {}
        for profile in loaded.artifact.profiles:
            local: set[str] = set()
            for phrase in profile.phrases:
                tokens = category_tokens(phrase.text)
                if not tokens:
                    continue
                reason: EvidenceKind = (
                    "reviewed_alias" if phrase.kind == "reviewed_alias" else "category_label"
                )
                budget.visit()
                phrases[tokens].append(_Signal(profile.category_id, (reason,), exact=True))
                local.update(tokens)
                if phrase.kind == "category_label":
                    parts = label_parts(fold_text(phrase.text), category_tokens)
                    if parts:
                        compounds[profile.category_id] = parts
                    # Partial labels of a compound must go through title validation.
                    if not parts:
                        for end in range(2, min(len(tokens), 5)):
                            budget.visit()
                            prefixes[tokens[:end]].append(_Signal(profile.category_id, (reason,)))
                    head = next(
                        (t for t in tokens if t not in NEUTRAL_WORDS and t not in REFINEMENTS), None
                    )
                    if head:
                        budget.visit()
                        heads[head].append(_Signal(profile.category_id, ("category_label",)))
            self.local_names[profile.category_id] = frozenset(local)
            for word in local:
                budget.visit()
                words[word].add(profile.category_id)
            for term in profile.terms:
                budget.visit()
                terms[term.term].add(profile.category_id)
        for profile in loaded.artifact.profiles:
            self.names[profile.category_id] = frozenset(
                word for ancestor in profile.path for word in self.local_names[ancestor]
            )
        self.labels = {
            p.category_id: category_tokens(p.phrases[0].text) for p in loaded.artifact.profiles
        }
        self._index_titles(policy, budget)
        self._index_compounds(compounds, phrases, policy, budget)
        self.phrases = MappingProxyType({key: tuple(value) for key, value in phrases.items()})
        self.prefixes = {key: tuple(value) for key, value in prefixes.items()}
        self.heads = MappingProxyType({key: tuple(value) for key, value in heads.items()})
        self.words = MappingProxyType({key: tuple(sorted(value)) for key, value in words.items()})
        self.terms = MappingProxyType({key: tuple(sorted(value)) for key, value in terms.items()})
        self.term_stats = {
            p.category_id: {t.term: t for t in p.terms} for p in loaded.artifact.profiles
        }

    def _index_compounds(
        self,
        labels: dict[str, tuple[Words, ...]],
        phrases: dict[Words, list[_Signal]],
        policy: LexicalResolverPolicy,
        budget: _Budget,
    ) -> None:
        self.compounds = labels
        self.fragments: set[tuple[str, Words]] = set()
        components: dict[Words, list[_Signal]] = defaultdict(list)
        starts = TitleStarts(self.loaded.artifact.title_phrases or (), set(labels))
        for category, parts in labels.items():
            for n, part in enumerate(parts):
                if not spacing_key(part) or set(part) & NEGATIONS:
                    continue
                for length in range(1, len(part) + 1):
                    prefix = part[:length]
                    following = (
                        part[length]
                        if length < len(part)
                        else (parts[n + 1][0] if n + 1 < len(parts) else None)
                    )
                    budget.visit()
                    if not starts.independent(
                        category, prefix, following, self.local_followers, policy.min_term_support
                    ):
                        self.fragments.add((category, prefix))
                    elif length == len(part):
                        components[part].append(
                            _Signal(category, ("category_label", "category_profile"))
                        )
        self.components = {k: tuple(dict.fromkeys(v)) for k, v in components.items()}
        # Keep every reading for the scorer. Do not enumerate possible splits
        # of query text or generate an exponential number of spelling variants.
        spellings: dict[str, list[_Signal]] = defaultdict(list)
        for entries in (phrases, self.components):
            for words, signals in entries.items():
                key = spacing_key(words)
                if key and not set(words) & NEGATIONS:
                    budget.visit(len(signals))
                    spellings[key].extend(_Signal(s.category_id, s.reasons) for s in signals)
        self.spellings = {k: tuple(dict.fromkeys(v)) for k, v in spellings.items()}
        self.leading_phrases.difference_update(self.fragments)
        # Pin actual title boundaries, independently of the spelling in a label.
        # Only recurring starts in this exact category may admit additional hits.
        forms: dict[tuple[str, str], list[Words]] = defaultdict(list)
        for category, words in sorted(self.leading_phrases):
            key = spacing_key(words)
            if key and not set(words) & NEGATIONS:
                budget.visit()
                forms[category, key].append(words)
        self.title_forms = {k: tuple(v) for k, v in forms.items()}
        # Keep statistical readings separate from named ones. A title alone
        # can supply a spelling only in the leading product position.
        title_spellings: dict[str, set[str]] = defaultdict(set)
        for words, ids in list(self.title_types.items()):
            allowed = tuple(i for i in ids if (i, words) not in self.fragments)
            if not allowed:
                del self.title_types[words]
                continue
            self.title_types[words] = allowed
            key = spacing_key(words)
            if key and len(words) > 1 and not set(words) & (NEGATIONS | ACCESSORIES):
                budget.visit(len(allowed))
                title_spellings[key].update(allowed)
        self.title_spellings = {k: tuple(sorted(v)) for k, v in title_spellings.items()}

    def _index_titles(self, policy: LexicalResolverPolicy, budget: _Budget) -> None:
        self.title_words: set[str] = set()
        self.starts: dict[Words, dict[str, int]] = defaultdict(dict)
        self.fixed_prefixes: set[tuple[str, Words]] = set()
        self.related_parents: set[tuple[str, str, str]] = set()
        self.title_types: dict[tuple[str, ...], tuple[str, ...]] = {}
        self.modifiers: set[str] = set()
        self.local_followers: dict[tuple[str, str, str], int] = {}
        self.leading_phrases: set[tuple[str, tuple[str, ...]]] = set()
        self.followers: Counter[tuple[str, str]] = Counter()
        phrases = self.loaded.artifact.title_phrases or ()
        diversity: Counter[str] = Counter()
        for phrase in phrases:
            budget.visit(len(phrase.support) + len(phrase.contexts))
            for row in phrase.support:
                if row.first >= policy.min_term_support and row.varied:
                    self.leading_phrases.add((row.category_id, phrase.words))
            if len(phrase.words) != 1:
                continue
            word = phrase.words[0]
            # Verified unigrams recur in at least two documents, including
            # trailing words omitted by the per-category profile term cap.
            budget.visit()
            self.title_words.add(word)
            starts = documents = 0
            for row in phrase.support:
                documents += row.documents
                starts += row.first
                if row.first >= 2 and row.varied:
                    diversity[row.category_id] += 1
            for context in phrase.contexts:
                self.followers[context.head, word] += context.documents
                self.local_followers[context.category_id, context.head, word] = context.documents
            if len({c.head for c in phrase.contexts}) >= 3 and starts * 10 <= documents:
                self.modifiers.add(word)
        diverse = {i for i, count in diversity.items() if count >= policy.min_diverse_heads}
        sizes = {p.category_id: p.direct_products for p in self.loaded.artifact.profiles}
        # Record ordinary title postings, never a set of pre-combined branches.
        literal: dict[str, list[str]] = defaultdict(list)
        for identifier, label in self.labels.items():
            if len(label) == 1 and len(self.paths[identifier]) > 1:
                literal[label[0]].append(self.paths[identifier][-2])
        for phrase in phrases:
            for row in phrase.support:
                if not row.varied or row.first < policy.min_term_support:
                    continue
                budget.visit()
                self.starts[phrase.words][row.category_id] = row.first
                if len(phrase.words) == 2:
                    head, related = phrase.words
                    parents = literal.get(related, [])
                    if len(parents) == 1:
                        budget.visit()
                        self.related_parents.add((row.category_id, head, parents[0]))
            # A bare prefix that only occurs as part of one longer expression
            # in a branch cannot establish that meaning from titles alone.
            prefix = phrase.words[:-1]
            if prefix and phrase.words[-1] not in NEUTRAL_WORDS | REFINEMENTS | TYPE_MODIFIERS:
                for category, count in self.starts.get(phrase.words, {}).items():
                    if count == self.starts.get(prefix, {}).get(category):
                        budget.visit()
                        self.fixed_prefixes.add((category, prefix))
            types = infer_types(
                phrase,
                diverse=diverse,
                sizes=sizes,
                names=self.local_names,
                minimum=policy.min_term_support,
                dominance=policy.min_title_dominance_percent,
                concentration=policy.min_concentration_percent,
            )
            if types:
                self.title_types[phrase.words] = types

    def explains_modifier(
        self, category: str, phrase: tuple[str, ...], word: str, minimum: int
    ) -> bool:
        if word in ACCESSORIES | REFINEMENTS or (category, phrase) not in self.leading_phrases:
            return False
        count = self.followers.get((phrase[0], word), 0)
        if (category, phrase[0], word) in self.local_followers:
            return True
        # A qualifier recurring after the same head can describe a more
        # specific named subtopic even when this branch has no exact product.
        if len(phrase) > 1 and count >= minimum:
            return True
        return word in self.modifiers and category in self.title_types.get(phrase, ())

    def query_features(self, text: str) -> tuple[Words, tuple[range, ...], set[int]]:
        """Match complete names and retain gaps that cannot be Persian spelling boundaries."""
        spans = fold_text(text).split()
        offsets = [0]
        tokens: list[str] = []
        breaks: set[int] = set()
        for span in spans:
            pieces = _span_tokens(span)
            if not pieces:
                breaks.add(len(tokens))
            elif SEPARATOR.search(span):
                breaks.update(range(len(tokens) + 1, len(tokens) + len(pieces) + 1))
            tokens.extend(pieces)
            offsets.append(len(tokens))
        if not self.brands:
            return tuple(tokens), (), breaks
        keys = [_brand_key(span) for span in spans]
        matches: list[range] = []
        start = 0
        while start < len(spans):
            stop = min(start + _MAX_BRAND_WORDS, len(spans))
            for end in range(stop, start, -1):
                if " ".join(keys[start:end]) in self.brands:
                    if offsets[start] < offsets[end]:
                        matches.append(range(offsets[start], offsets[end]))
                    start = end
                    break
            else:
                start += 1
        return tuple(tokens), tuple(matches), breaks


class PersianCategoryResolver:
    """Shared rules and immutable per-binding indexes; no model, engine I/O or query mutation."""

    def __init__(
        self,
        profiles: Iterable[LoadedCategoryProfiles],
        *,
        rules: tuple[ProductTypeRule, ...] = DEFAULT_RULES,
        policy: LexicalResolverPolicy | None = None,
    ) -> None:
        self._policy = LexicalResolverPolicy.model_validate(
            (policy or LexicalResolverPolicy()).model_dump()
        )
        rules = tuple(ProductTypeRule.model_validate(rule.model_dump()) for rule in rules)
        if len(rules) > 256 or len({r.rule_id for r in rules}) != len(rules):
            raise ValueError("Vocabulary rules must be bounded and uniquely identified")
        sources = {}
        for rule in rules:
            for text in rule.sources:
                tokens = category_tokens(text)
                if not tokens or tokens in sources:
                    raise ValueError(
                        "Vocabulary sources must be nonempty and unique after normalization"
                    )
                sources[tokens] = rule
        self._sources: Mapping[tuple[str, ...], ProductTypeRule] = MappingProxyType(sources)
        budget = _Budget(self.policy.max_index_entries)
        catalogs: dict[str, _Catalog] = {}
        targets: dict[str, Mapping[str, tuple[_Signal, ...]]] = {}
        try:
            for loaded in profiles:
                if len(catalogs) >= self.policy.max_bundles:
                    raise ValueError("Loaded profile bundle budget exceeded")
                key = fingerprint(loaded.snapshot.binding.model_dump(mode="json"))
                if key in catalogs:
                    raise ValueError("Duplicate profile binding")
                catalogs[key] = _Catalog(loaded, budget, self.policy)
                targets[key] = MappingProxyType(
                    {r.rule_id: self._targets(catalogs[key], r, budget) for r in rules}
                )
        except _BudgetExceeded as exc:
            raise ValueError("Profile index entry budget exceeded") from exc
        self._catalogs: Mapping[str, _Catalog] = MappingProxyType(catalogs)
        self._rule_targets = MappingProxyType(targets)
        self._manifest = ResolverManifest(
            identity=ResolverIdentity(
                resolver_id="persian-category-lexical",
                kind="baseline",
                revision=fingerprint(
                    {
                        "algorithm": "persian-category-lexical-13",
                        "title_classifier": RECIPE,
                        "compound_separator": SEPARATOR.pattern,
                        "spacing_pattern": PERSIAN.pattern,
                        "spacing_parts": MAX_PARTS,
                        "title_spacing": "leading-multiword",
                        "measurements": MEASUREMENT_RECIPE,
                        "modifier_pattern": MODIFIER_PATTERN,
                        "brand_folds": sorted(_BRAND_FOLDS.items()),
                        "brand_markers": sorted(_BRAND_MARKERS),
                        "generic_brands": sorted(_GENERIC_BRANDS),
                        "max_brand_words": _MAX_BRAND_WORDS,
                        "policy": self.policy.model_dump(mode="json"),
                        "rules": [r.model_dump(mode="json") for r in rules],
                        "modifiers": dict(MODIFIER_ALIASES),
                        "function_words": sorted(FUNCTION_WORDS),
                        "neutral_words": sorted(NEUTRAL_WORDS),
                        "neutral_phrases": NEUTRAL_PHRASES,
                        "profile_nouns": sorted(PROFILE_NOUNS),
                        "homophones": HOMOPHONES,
                        "context_aliases": sorted(CONTEXT_ALIASES.items()),
                        "attributes": sorted(ATTRIBUTE_TERMS),
                        "type_modifiers": sorted(TYPE_MODIFIERS),
                        "refinements": sorted(REFINEMENTS),
                        "negations": sorted(NEGATIONS),
                        "accessories": sorted(ACCESSORIES),
                        "letter_folds": sorted(LETTER_FOLD.items()),
                        "marks": ARABIC_MARKS.pattern,
                        "word_pattern": WORD.pattern,
                        "code_punctuation": sorted(CODE_PUNCTUATION),
                    }
                ),
            )
        )

    @property
    def policy(self) -> LexicalResolverPolicy:
        return self._policy

    @property
    def manifest(self) -> ResolverManifest:
        return self._manifest

    def title_spelling(self, binding: CategoryBinding, text: str, category: str) -> str | None:
        """Recover one attested spelling without dropping any part of the query."""
        catalog = self._catalogs.get(fingerprint(binding.model_dump(mode="json")))
        words = tuple(fold_text(text).split())
        key = spacing_key(words)
        if catalog is None or not key or set(words) & NEGATIONS:
            return None
        forms = catalog.title_forms.get((category, key), ())
        # A full page of literal starts already supports the shopper's
        # spacing. Avoid adding a second scoring clause for the alternate
        # boundary, which can displace all literal titles on page one.
        if len(words) >= 2 and catalog.starts.get(words, {}).get(category, 0) >= 10:
            return None
        alternatives = [form for form in forms if form != words]
        if len(alternatives) != 1:
            return None
        return " ".join(alternatives[0])

    def title_modifier(self, binding: CategoryBinding, text: str, category: str) -> str | None:
        """Find a supported adjective/base pair for this specific product and tenant."""
        catalog = self._catalogs.get(fingerprint(binding.model_dump(mode="json")))
        if catalog is None or not catalog.modifiers:
            return None
        tokens, brands, _ = catalog.query_features(text)
        if len(tokens) > self.policy.max_query_tokens or "و" in fold_text(text).split():
            return None
        ignored = {i for span in brands for i in span}
        content = tuple(
            w for i, w in enumerate(tokens) if i not in ignored and w not in NEUTRAL_WORDS
        )
        for end in range(min(MAX_PHRASE, len(content) - 1), 0, -1):
            phrase = content[:end]
            if (category, phrase) not in catalog.leading_phrases:
                continue
            for word in content[end:]:
                if word not in catalog.modifiers or not re.fullmatch(MODIFIER_PATTERN, word):
                    continue
                base = word[:-1]
                following = catalog.local_followers.get((category, phrase[0], base), 0)
                if following and (
                    (base,) in catalog.title_types or following >= self.policy.min_term_support
                ):
                    return word
        return None

    @staticmethod
    def _no(
        request: ResolverInput, identity: ResolverIdentity, insufficient: bool = False
    ) -> CategoryPrediction:
        return CategoryPrediction(
            binding=request.binding,
            input_sha256=request.input_sha256,
            resolver=identity,
            status="abstained",
            reason="insufficient_evidence" if insufficient else "no_evidence",
        )

    def _targets(
        self, catalog: _Catalog, rule: ProductTypeRule, budget: _Budget
    ) -> tuple[_Signal, ...]:
        selected = []
        synonyms = {category_tokens(t) for t in rule.targets}
        for target in rule.targets:
            exact = []
            prefix = []
            tokens = category_tokens(target)
            if not tokens:
                continue
            for signal in catalog.phrases.get(tokens, ()):
                budget.visit()
                exact.append(_Signal(signal.category_id, ("keyword", *signal.reasons)))
            if not exact:
                for signal in catalog.components.get(tokens, ()):
                    budget.visit()
                    exact.append(_Signal(signal.category_id, ("keyword", *signal.reasons)))
            for signal in catalog.heads.get(tokens[0], ()):
                budget.visit()
                profile = catalog.loaded.artifact.by_category[signal.category_id]
                label = category_tokens(profile.phrases[0].text)
                parts = catalog.compounds.get(signal.category_id)
                if parts and len(tokens) <= len(parts[0]):
                    # A compound made entirely of reviewed synonyms names a
                    # single type, even in a names-only catalog.
                    if (
                        rule.coherent_variants
                        and label[: len(tokens)] == tokens
                        and all(
                            tuple(w for w in part if w not in REFINEMENTS) in synonyms
                            for part in parts
                        )
                    ):
                        prefix.append(_Signal(signal.category_id, ("keyword", "category_label")))
                    continue
                if label[: len(tokens)] == tokens and not (
                    (set(label) & ACCESSORIES) - set(tokens)
                ):
                    prefix.append(_Signal(signal.category_id, ("keyword", "category_label")))
            selected.extend(exact or prefix)
        if selected:
            return tuple(dict.fromkeys(selected))
        parents = []
        for parent in rule.parents:
            for signal in catalog.phrases.get(category_tokens(parent), ()):
                budget.visit()
                parents.append(
                    _Signal(
                        signal.category_id,
                        ("keyword", "parent_fallback", *signal.reasons),
                    )
                )
        return tuple(dict.fromkeys(parents))

    def _units(
        self,
        catalog: _Catalog,
        tokens: tuple[str, ...],
        core: set[int],
        budget: _Budget,
        targets: Mapping[str, tuple[_Signal, ...]],
        breaks: set[int],
    ) -> tuple[_Unit, ...]:
        units = []
        for start in range(len(tokens)):
            for end in range(start + 1, len(tokens) + 1):
                if not any(i in core and tokens[i] not in REFINEMENTS for i in range(start, end)):
                    continue
                phrase = tokens[start:end]
                direct = catalog.phrases.get(phrase, ())
                heads = (
                    catalog.heads.get(phrase[0], ())
                    if len(phrase) == 1
                    else catalog.prefixes.get(phrase, ())
                )
                continuous = not any(start < boundary < end for boundary in breaks)
                components = catalog.components.get(phrase, ()) if continuous and not direct else ()
                budget.visit(len(components))
                native = list(components)
                for signal in (*direct, *heads):
                    budget.visit()
                    label = catalog.local_names[signal.category_id]
                    if signal.exact or (
                        signal.category_id not in catalog.compounds
                        and not ((label & ACCESSORIES) - set(tokens))
                    ):
                        native.append(signal)
                rule = self._sources.get(phrase)
                signals = tuple(native)
                if rule:
                    related = targets[rule.rule_id]
                    budget.visit(len(related))
                    # An unfulfilled reviewed rule must not fall through to a
                    # fragment of an unrelated category name.
                    if direct or components:
                        native_ids = {s.category_id for s in native}
                        signals += tuple(
                            s
                            for s in related
                            if s.category_id not in native_ids
                            and "parent_fallback" not in s.reasons
                        )
                    else:
                        signals = related
                if continuous and not (direct or components or rule):
                    key = spacing_key(phrase)
                    alternatives = catalog.spellings.get(key, ()) if key else ()
                    budget.visit(len(alternatives))
                    signals += alternatives
                if signals or direct or native or rule:
                    units.append(_Unit(start, end, signals))
        maximal = [
            u
            for u in units
            if not any(
                v.start <= u.start and v.end >= u.end and (v.start, v.end) != (u.start, u.end)
                for v in units
            )
        ]
        if any(a.start < b.start < a.end < b.end for a in maximal for b in maximal):
            raise _BudgetExceeded()
        return tuple(maximal)

    def _discover(
        self,
        catalog: _Catalog,
        tokens: tuple[str, ...],
        active: set[int],
        breaks: set[int],
        units: tuple[_Unit, ...],
        budget: _Budget,
    ) -> tuple[_Unit, ...]:
        """Only a leading type can explain later ingredients, topics or modifiers."""
        start = min(active)
        # A separately named ingredient needs repeated evidence after this
        # product head. Never demote an explicit accessory or a shared rule.
        if len(units) == 2:
            head, tail = units
            phrase = tokens[head.start : head.end]
            word = tokens[tail.start]
            if (
                head.start == start
                and head.end == tail.start
                and tail.end == tail.start + 1
                and len({s.category_id for s in head.signals}) == 1
                and tail.signals
                and all("keyword" not in s.reasons for s in tail.signals)
                and catalog.followers.get((phrase[0], word), 0) >= self.policy.min_term_support
                and catalog.explains_modifier(
                    head.signals[0].category_id, phrase, word, self.policy.min_term_support
                )
            ):
                return (head,)
        for end in range(min(start + MAX_PHRASE, len(tokens)), start, -1):
            if not all(i in active for i in range(start, end)):
                continue
            phrase = tokens[start:end]
            ids = catalog.title_types.get(phrase)
            if not ids and not units and not any(start < i < end for i in breaks):
                compact = spacing_key(phrase)
                if compact:
                    ids = catalog.title_spellings.get(compact)
            if not ids:
                continue
            budget.visit(len(ids))
            if len(ids) > self.policy.max_candidates:
                raise _BudgetExceeded()
            # Keep complete taxonomy readings, independent units, accessories
            # and declared types. A compound can replace weaker embedded heads.
            if any(
                unit.start < start
                or unit.end > end
                or not unit.signals
                or any(
                    s.exact or "keyword" in s.reasons or "category_profile" in s.reasons
                    for s in unit.signals
                )
                for unit in units
            ):
                return units
            if units and (len(phrase) == 1 or set(phrase) & ACCESSORIES):
                return units
            return (_Unit(start, end, tuple(_Signal(i, ("category_profile",)) for i in ids)),)
        return units

    def _product_context(self, catalog: _Catalog, identifier: str, word: str) -> bool:
        term = catalog.term_stats[identifier].get(word)
        return term is not None and term.document_count >= self.policy.min_term_support

    def _general(self, catalog: _Catalog, identifiers: set[str]) -> set[str]:
        return {i for i in identifiers if not any(p in identifiers for p in catalog.paths[i][:-1])}

    def _spelling(
        self, catalog: _Catalog, word: str, budget: _Budget, *, allow_title: bool
    ) -> tuple[_Signal, ...]:
        """Keep reviewed corrections and title-backed alternatives mutually unambiguous."""
        if (
            not 4 <= len(word) <= 24
            or word in catalog.words
            or word in catalog.terms
            or word in catalog.title_words
            or word in ACCESSORIES
            or word in PROFILE_NOUNS
        ):
            return ()
        alternatives = set()
        for i, char in enumerate(word):
            if i and char == word[i - 1]:
                alternatives.add(word[:i] + word[i + 1 :])
            for group in HOMOPHONES:
                if char in group:
                    alternatives.update(word[:i] + c + word[i + 1 :] for c in group if c != char)
        matches: list[_Signal] = []
        for candidate in alternatives & PROFILE_NOUNS:
            signals = catalog.phrases.get((candidate,), ())
            budget.visit(len(signals))
            matches.extend(signals)
        if allow_title and len(word) >= 5 and PERSIAN.fullmatch(word):
            # One edit only. Never feed an alternative back into the resolver.
            for form in sorted(spelling_forms(word)):
                budget.visit()
                phrase = (form,)
                ids = catalog.title_types.get(phrase, ())
                if len(ids) != 1 or form in catalog.brands or form in _NON_PRODUCT_FORMS:
                    continue
                category = ids[0]
                labels = catalog.phrases.get(phrase, ())
                # Deleting an internal letter is riskier than a colloquial
                # ending. Require a second witness from the taxonomy for it.
                if len(form) < len(word) and not labels:
                    continue
                budget.visit(len(labels))
                if any(s.category_id != category for s in labels):
                    continue
                # An alias alone cannot override a competing label head.
                # Keep the literal resolver's preference for a complete
                # reviewed type such as ریمل over a sparse longer label.
                rule = self._sources.get(phrase)
                if not (catalog.labels[category] == phrase and rule and rule.coherent_variants):
                    heads = catalog.heads.get(form, ())
                    budget.visit(len(heads))
                    if any(s.category_id != category for s in heads):
                        continue
                starts = catalog.starts.get(phrase, {})
                if len(starts) > 1:
                    budget.visit(len(starts))
                    # Stronger than the ordinary title gate. The one rival
                    # must explicitly name a narrower version of this type.
                    if (
                        len(starts) != 2
                        or not rule
                        or not rule.coherent_variants
                        or catalog.labels[category] != phrase
                        or starts.get(category, 0) * 5 < sum(starts.values()) * 4
                        or any(
                            catalog.labels[i][:1] != phrase or len(catalog.labels[i]) < 2
                            for i in starts
                            if i != category
                        )
                    ):
                        continue
                if (category, phrase) not in catalog.leading_phrases or (
                    category,
                    phrase,
                ) in catalog.fixed_prefixes:
                    continue
                matches.append(_Signal(category, ("category_profile",)))
        if len(matches) != 1:
            return ()
        hit = matches[0]
        return (_Signal(hit.category_id, ("keyword", *hit.reasons)),)

    def _phrase_variant(
        self, catalog: _Catalog, tokens: Words, budget: _Budget
    ) -> tuple[Words, tuple[str, ...]] | None:
        """Resolve a supported synonym or a colloquial type across named branches."""
        if not tokens or set(tokens) & NEGATIONS:
            return None
        target: Words | None = CONTEXT_ALIASES.get(tokens[:2])
        if target:
            original = tokens[:2]
            if original in catalog.phrases or original in catalog.starts:
                return None
            rest = tokens[2:]
            # Prefer the exact supported subtype over expanding the base.
            expanded = target + rest
            if rest and expanded in catalog.starts and expanded in catalog.phrases:
                signals = catalog.phrases[expanded]
                budget.visit(len(signals))
                if (
                    len(signals) == 1
                    and (signals[0].category_id, expanded) in catalog.leading_phrases
                ):
                    return expanded, (signals[0].category_id,)
        elif (
            len(tokens) == 1
            and tokens[0].endswith("ون")
            and spelling_forms(tokens[0])
            and tokens[0] not in catalog.words
            and tokens[0] not in catalog.terms
            and tokens[0] not in catalog.title_words
            and tokens[0] not in PROFILE_NOUNS
            and tokens[0] not in ACCESSORIES
            and tokens not in self._sources
        ):
            target = (tokens[0][:-2] + "ان",)
            if target[0] in catalog.brands or target[0] in _NON_PRODUCT_FORMS:
                return None
            rest = ()
        else:
            return None
        if set(rest) - REFINEMENTS - TYPE_MODIFIERS - NEUTRAL_WORDS:
            return None
        rows = catalog.starts.get(target, {})
        budget.visit(len(rows))
        if not rows or len(rows) > self.policy.max_candidates:
            return None
        audience = set(rest) & REFINEMENTS
        ids = []
        for i in rows:
            label = catalog.labels[i]
            if label[: len(target)] != target or (i, target) not in catalog.leading_phrases:
                continue
            suffix = label[len(target) :]
            if suffix != ("دست", "ساز") and set(suffix) - REFINEMENTS:
                continue
            if audience and not audience <= set(label):
                continue
            ids.append(i)
        if not 1 <= len(ids) <= 16:
            return None
        if len(target) == 1:
            # Require both a literal base and a supported handmade branch.
            labels = catalog.phrases.get(target, ())
            heads = catalog.heads.get(target[0], ())
            budget.visit(len(labels) + len(heads))
            if (
                len(ids) != 2
                or {catalog.labels[i] for i in ids} != {target, (*target, "دست", "ساز")}
                or any(s.category_id not in ids for s in (*labels, *heads))
            ):
                return None
        return target, tuple(sorted(ids))

    def retrieval_variant(
        self, binding: CategoryBinding, text: str, categories: tuple[str, ...]
    ) -> str | None:
        """Recheck a single attested edit against the selected branches before pinning it."""
        catalog = self._catalogs.get(fingerprint(binding.model_dump(mode="json")))
        words = tuple(fold_text(text).split())
        if (
            not catalog
            or not words
            or len(words) > 8
            or not all(PERSIAN.fullmatch(w) for w in words)
        ):
            return None
        tokens, brands, breaks = catalog.query_features(text)
        if tokens != words or brands or breaks or set(words) & NEGATIONS:
            return None
        budget = _Budget(self.policy.max_candidate_visits)
        try:
            if words[0] in SPELLINGS:
                edit = corrected_head(catalog, words[0])
                match = classify(catalog, fold_text(text), self.policy, budget) if edit else None
                if match and match[1] == categories:
                    return " ".join((match[0][0], *words[1:]))
            variant = self._phrase_variant(catalog, tokens, budget)
            if variant and variant[1] == tuple(sorted(categories)):
                target = variant[0]
                return " ".join(target + words[len(target) :])
            if len(categories) != 1:
                return None
            signals = self._spelling(catalog, words[0], budget, allow_title=True)
            if not signals or signals[0].category_id != categories[0]:
                return None
            forms = [
                form
                for form in spelling_forms(words[0])
                if catalog.title_types.get((form,)) == categories
            ]
            if len(forms) == 1 and "category_profile" in signals[0].reasons:
                return " ".join((forms[0], *words[1:]))
        except _BudgetExceeded:
            return None
        return None

    def _profile_noun(self, catalog: _Catalog, word: str, budget: _Budget) -> set[str]:
        if word not in PROFILE_NOUNS:
            return set()
        matches = catalog.terms.get(word, ())
        budget.visit(len(matches))
        if len(matches) > self.policy.max_candidates:
            raise _BudgetExceeded()
        supported = set()
        for identifier in matches:
            profile = catalog.loaded.artifact.by_category[identifier]
            term = catalog.term_stats[identifier][word]
            if (
                len(profile.path) > 1
                and profile.direct_products
                and (identifier, (word,)) not in catalog.fragments
                and term.document_count >= self.policy.min_noun_support
                and 100 * term.document_count
                >= self.policy.min_noun_specificity_percent * term.corpus_document_count
                and 100 * term.document_count
                >= self.policy.min_concentration_percent * profile.subtree_products
                and any(
                    identifier in example.assigned_category_ids
                    and category_tokens(example.title)[:1] == (word,)
                    for example in profile.examples
                )
            ):
                supported.add(identifier)
        ancestors = {a for i in supported for a in catalog.paths[i][:-1]}
        return supported - ancestors

    def _product_pool(self, catalog: _Catalog, words: frozenset[str], budget: _Budget) -> set[str]:
        # Invert retained document counts once per binding. Start from the
        # shortest posting list and check the remaining words in local maps.
        postings = min((catalog.terms.get(w, ()) for w in words), key=len)
        budget.visit(len(postings))
        if len(postings) > self.policy.max_candidates:
            raise _BudgetExceeded()
        return {i for i in postings if all(self._product_context(catalog, i, w) for w in words)}

    def _measured(
        self,
        catalog: _Catalog,
        words: frozenset[str],
        measures: frozenset[str],
        pool: set[str],
        budget: _Budget,
    ) -> set[str]:
        if not measures:
            return set()
        if catalog.loaded.artifact.measured_terms is None:
            # Old deployments retain only marginal frequencies. Require a
            # specific unit and substantial local support for every word.
            return {
                i
                for i in pool
                if catalog.loaded.artifact.by_category[i].direct_products
                and all(
                    (term := catalog.term_stats[i].get(unit)) is not None
                    and term.document_count >= self.policy.min_term_support
                    and 100 * term.document_count
                    >= self.policy.min_specificity_percent * term.corpus_document_count
                    and 100 * term.document_count
                    >= self.policy.min_concentration_percent
                    * catalog.loaded.artifact.by_category[i].subtree_products
                    for unit in measures
                )
            }
        rows = [catalog.measured.get((w, unit), {}) for w in words for unit in measures]
        smallest = min(rows, key=len)
        budget.visit(len(smallest))
        if len(smallest) > self.policy.max_candidates:
            raise _BudgetExceeded()
        return {
            i
            for i in smallest
            if all(row.get(i, 0) >= self.policy.min_term_support for row in rows)
        }

    def _learned(self, catalog: _Catalog, words: frozenset[str], pool: set[str]) -> set[str]:
        if len(words) < 2:
            return set()
        accepted = set()
        for identifier in pool:
            profile = catalog.loaded.artifact.by_category[identifier]
            stats = catalog.term_stats[identifier]
            if all(
                word in stats
                and stats[word].document_count >= self.policy.min_term_support
                and 100 * stats[word].document_count
                >= self.policy.min_specificity_percent * stats[word].corpus_document_count
                and 100 * stats[word].document_count
                >= self.policy.min_concentration_percent * profile.subtree_products
                for word in words
            ):
                accepted.add(identifier)
        # Deepest supported common ancestor of specific possibilities, never an unsupported department.
        ancestors = {a for i in accepted for a in catalog.paths[i][:-1] if a in accepted}
        leaves = accepted - ancestors
        if leaves:
            common = set.intersection(*(set(catalog.paths[i]) for i in leaves)) & accepted
            if common:
                return {max(common, key=lambda i: len(catalog.paths[i]))}
        return leaves

    def _combine(
        self,
        catalog: _Catalog,
        request: ResolverInput,
        words: Words,
        units: tuple[_Unit, ...],
        budget: _Budget,
    ) -> CategoryPrediction | None:
        """Combine independently attested types without turning arbitrary ties into boosts."""
        if not words or len(words) > MAX_PHRASE + 1:
            return None
        audience = set(words) & REFINEMENTS
        phrase = tuple(w for w in words if w not in REFINEMENTS)
        if not phrase or set(phrase) <= TYPE_MODIFIERS:
            return None
        rule = self._sources.get(phrase)
        if rule and rule.coherent_variants:
            # Merge only title-backed branches explicitly naming the same
            # product across audiences, including supported compound labels.
            if len(phrase) == 1 and not audience:
                rows = catalog.starts.get(phrase, {})
                budget.visit(len(rows))
                if len(rows) > self.policy.max_candidates:
                    raise _BudgetExceeded()
                components = catalog.components.get(phrase, ())
                budget.visit(len(components))
                component_ids = {signal.category_id for signal in components}
                candidates = [
                    i
                    for i, count in rows.items()
                    if catalog.labels[i][:1] == phrase
                    and catalog.names[i] & REFINEMENTS
                    and (set(catalog.labels[i][1:]) <= REFINEMENTS or i in component_ids)
                    and (i, phrase) in catalog.leading_phrases
                    and 2 * count >= catalog.loaded.artifact.by_category[i].direct_products
                    and not (catalog.local_names[i] & ACCESSORIES - set(phrase))
                ]
                if 2 <= len(candidates) <= 16 and all(
                    not sig.exact or sig.category_id in candidates
                    for unit in units
                    for sig in unit.signals
                ):
                    return self._combined_answer(
                        catalog, request, tuple(sorted(candidates)), phrase, True
                    )
            return None
        # A leading product followed by its target may be a relation. Require a
        # recurring ordered pair or an observed target from the same taxonomy
        # parent. Never resolve two adjacent product nouns by word order alone.
        if len(words) == 2 and len(units) == 2 and all(u.end - u.start == 1 for u in units):
            first, second = units
            heads = {s.category_id for s in first.signals}
            targets = {s.category_id for s in second.signals if s.exact}
            if len(heads) == len(targets) == 1 and not heads & targets:
                head, target = next(iter(heads)), next(iter(targets))
                path = catalog.paths[target]
                if (head, (words[0],)) in catalog.leading_phrases and (
                    (head, words) in catalog.leading_phrases
                    or (
                        len(path) >= 3
                        and catalog.paths[head][0] == path[0]
                        and (head, words[0], path[-2]) in catalog.related_parents
                    )
                ):
                    return self._combined_answer(catalog, request, (head,), words[:1], False)
        if len(units) > 1:
            return None
        rows = catalog.starts.get(phrase, {})
        budget.visit(len(rows))
        if len(rows) > self.policy.max_candidates:
            raise _BudgetExceeded()
        if not rows:
            return None
        named: set[str] = set()
        derived: set[str] = set()
        compatible: set[str] = set()
        for identifier, count in rows.items():
            if (identifier, phrase) not in catalog.leading_phrases:
                continue
            profile = catalog.loaded.artifact.by_category[identifier]
            if count * 100 < self.policy.min_concentration_percent * profile.direct_products:
                continue
            label = catalog.labels[identifier]
            base = tuple(w for w in label if w not in REFINEMENTS)
            path = catalog.paths[identifier]
            inherited = not base and any(catalog.labels[i] == phrase for i in path[:-1])
            if inherited or base == phrase:
                compatible.add(identifier)
            if inherited or base[: len(phrase)] == phrase:
                if (set(label) & ACCESSORIES) - set(phrase):
                    continue
                named.add(identifier)
            elif (
                count * 2 >= profile.direct_products
                and (identifier, phrase) not in catalog.fixed_prefixes
            ):
                derived.add(identifier)
        # A reviewed reading can use a differently named branch, provided
        # its own products independently clear the stricter title-only gate.
        readings = {s.category_id for u in units for s in u.signals}
        supported = (named | (derived & readings)) if named else derived
        # Two diffuse, unrelated title-only readings do not establish a
        # single meaning. Preserve reviewed nouns and strongly anchored families.
        if (
            len(rows) > 1
            and not units
            and not supported
            and len(phrase) == 1
            and phrase[0] not in PROFILE_NOUNS
            and not audience
        ):
            return self._no(request, self.manifest.identity, True)
        if len(supported) < 2:
            if not (len(readings) > 1 and named and named <= readings and not audience):
                return None
            # A sole supported branch may beat weak siblings. Never override
            # a different complete literal or reviewed alias this way.
            if any(s.exact and s.category_id not in named for u in units for s in u.signals):
                return None
        # Scope refinements override broad support. Keep the existing resolver
        # for exact, more specific terms and unsupported contexts.
        if audience:
            supported = {i for i in supported if audience <= catalog.names[i]}
            if not supported:
                return self._no(request, self.manifest.identity, True)
        supported = self._general(catalog, supported)
        # A tenant can use one umbrella name across audience branches
        # while the products consistently use a more specific phrase.
        bases = {tuple(w for w in catalog.labels[i] if w not in REFINEMENTS) for i in supported}
        shared_label = len(bases) == 1 and () not in bases
        coherent = (supported <= compatible or shared_label) and any(
            catalog.names[i] & REFINEMENTS for i in supported
        )
        if len(supported) > (16 if coherent else 3):
            return self._no(request, self.manifest.identity, True)
        ordered = tuple(sorted(supported, key=lambda i: (-rows[i], i)))
        return self._combined_answer(catalog, request, ordered, phrase, coherent)

    def _combined_answer(
        self,
        catalog: _Catalog,
        request: ResolverInput,
        ids: tuple[str, ...],
        phrase: Words,
        coherent: bool,
    ) -> CategoryPrediction:
        candidates = tuple(
            CategoryCandidate(
                category_id=i,
                path=catalog.paths[i],
                confidence=HeuristicConfidence(strength="medium"),
                reasons=("category_label", "category_profile")
                if set(phrase) <= catalog.names[i]
                else ("category_profile",),
            )
            for i in ids
        )
        family = coherent and len(ids) > 1
        return CategoryPrediction(
            schema_version="1.1" if family else "1.2" if len(ids) > 1 else "1.0",
            binding=request.binding,
            input_sha256=request.input_sha256,
            resolver=self.manifest.identity,
            status="predicted",
            reason="matched",
            candidates=() if family else candidates,
            family=CategoryFamily(label=" ".join(phrase), members=candidates) if family else None,
        )

    async def resolve(
        self, request: ResolverInput, snapshot: CategorySnapshot
    ) -> CategoryPrediction:
        identity = self.manifest.identity
        key = fingerprint(request.binding.model_dump(mode="json"))
        catalog = self._catalogs.get(key)
        if catalog is None or snapshot.binding != request.binding:
            raise ProfileArtifactError("Requested category profile binding is not loaded")
        if request.query.protected_identifier or request.query.explicit_category_ids:
            return self._no(request, identity)
        feature_text, measures = extract_measurements(fold_text(request.normalized_text))
        tokens, brand_spans, breaks = catalog.query_features(feature_text)
        if not tokens:
            return self._no(request, identity)
        if len(tokens) + len(measures) > self.policy.max_query_tokens or set(tokens) & NEGATIONS:
            return self._no(request, identity, True)
        budget = _Budget(self.policy.max_candidate_visits)
        answer = await self._literal(
            request, key, catalog, feature_text, measures, tokens, brand_spans, breaks, budget
        )
        if answer.status == "predicted" or measures or budget.remaining <= 0:
            return answer
        try:
            match = classify(catalog, feature_text, self.policy, budget)
        except _BudgetExceeded:
            return answer
        if match:
            phrase, categories = match
            return self._combined_answer(catalog, request, categories, phrase, True)
        return answer

    async def _literal(
        self,
        request: ResolverInput,
        key: str,
        catalog: _Catalog,
        feature_text: str,
        measures: frozenset[str],
        tokens: Words,
        brand_spans: tuple[range, ...],
        breaks: set[int],
        budget: _Budget,
    ) -> CategoryPrediction:
        identity = self.manifest.identity
        # A design motif describes the product before it. Keep the full
        # request for lexical retrieval and the resolver input fingerprint.
        motif = "طرح" in tokens[1:-1] and tokens not in catalog.phrases and not measures
        if motif:
            stop = tokens.index("طرح", 1)
            tokens = tokens[:stop]
            brand_spans = tuple(s for s in brand_spans if s.stop <= stop)
            breaks = {b for b in breaks if b < stop}
        neutral = {i for i, t in enumerate(tokens) if t in NEUTRAL_WORDS}
        for i in range(len(tokens) - 1):
            if tokens[i : i + 2] in NEUTRAL_PHRASES:
                neutral.update((i, i + 1))
        for i in range(len(tokens) - 1):
            if tokens[i] == "رنگ" and i + 1 in neutral and any(j not in neutral for j in range(i)):
                neutral.add(i)
        core = set(range(len(tokens))) - neutral
        for span in brand_spans:
            if span.start and tokens[span.start - 1] in _BRAND_MARKERS:
                core.discard(span.start - 1)
        if not any(tokens[i] not in REFINEMENTS | TYPE_MODIFIERS for i in core):
            return self._no(request, identity)
        try:
            if (
                not (measures or breaks or brand_spans or motif)
                and tuple(feature_text.split()) == tokens
            ):
                variant = self._phrase_variant(catalog, tokens, budget)
                if variant:
                    target, ids = variant
                    return self._combined_answer(catalog, request, ids, target, True)
            units = self._units(catalog, tokens, core, budget, self._rule_targets[key], breaks)
            await asyncio.sleep(0)
            # A supported category reading wins over the same brand. Require the
            # complete name so one word inside a longer brand cannot claim it.
            brand: set[int] = set()
            for span in brand_spans:
                if not any(
                    u.signals and u.start <= span.start and u.end >= span.stop for u in units
                ):
                    brand.update(span)
            brand &= core
            words = frozenset(tokens[i] for i in core - brand)
            if not (words - REFINEMENTS - TYPE_MODIFIERS):
                return self._no(request, identity)
            if motif:
                # A partial label can imply an unsupported material or type,
                # e.g. a metal pattern on jewellery. Require a supported head.
                head_words = words - REFINEMENTS
                if not any(
                    s.exact
                    or s in catalog.components.get(tokens[u.start : u.end], ())
                    or set(catalog.labels[s.category_id]) - REFINEMENTS == head_words
                    for u in units
                    for s in u.signals
                ):
                    return self._no(request, identity, True)
            if not measures and "و" not in feature_text.split():
                if not breaks and not brand:
                    combined = self._combine(
                        catalog, request, tuple(tokens[i] for i in sorted(core)), units, budget
                    )
                    if combined is not None:
                        return combined
                units = self._discover(catalog, tokens, core - brand, breaks, units, budget)
            if not units:
                anchors = [i for i in core - brand if tokens[i] not in TYPE_MODIFIERS | REFINEMENTS]
                if len(anchors) == 1:
                    start = anchors[0]
                    correction = self._spelling(
                        catalog,
                        tokens[start],
                        budget,
                        allow_title=start == 0 and not (measures or breaks or brand_spans),
                    )
                    if correction:
                        units = (_Unit(start, start + 1, correction),)
            reasons: dict[str, set[EvidenceKind]] = defaultdict(set)
            exact: set[str] = set()

            nouns = words - TYPE_MODIFIERS
            product_pool = self._product_pool(catalog, nouns, budget)
            measured = self._measured(catalog, nouns, measures, product_pool, budget)
            statistical = self._learned(catalog, words, product_pool)
            content = tuple(tokens[i] for i in sorted(core - brand))
            statistical = {i for i in statistical if (i, content) not in catalog.fragments}
            if any(not u.signals for u in units):
                # A missing shared target cannot authorize an embedded type.
                # A complete, independently attested measured phrase may stand alone.
                if len(units) == 1 and measured:
                    units = ()
                else:
                    return self._no(request, identity, any(u.signals for u in units))
            learned = False
            if not units:
                chosen = measured
                if not chosen and len(nouns) == 1:
                    chosen = self._profile_noun(catalog, next(iter(nouns)), budget)
                if not chosen:
                    learned = True
                    chosen = statistical
                for identifier in chosen:
                    reasons[identifier].add("category_profile")
                conflict = False
            else:
                covered = {i for u in units for i in range(u.start, u.end)}
                # A partial match inside a brand cannot supply the only product type.
                if not (covered & (core - brand)):
                    return self._no(request, identity, True)
                brand = {i for i in brand - covered if tokens[i] not in ACCESSORIES | REFINEMENTS}
                context = frozenset(tokens[i] for i in core - covered - brand)
                brand_words = frozenset(tokens[i] for i in brand) - _BRAND_MARKERS
                unit_sets = [{s.category_id for s in u.signals} for u in units]
                pool = set.union(*unit_sets)
                for unit in units:
                    for signal in unit.signals:
                        reasons[signal.category_id].update(signal.reasons)
                        if signal.exact:
                            exact.add(signal.category_id)
                # Expand only explicitly named refinements within supported type subtrees.
                additions: set[str] = set()
                for word in context:
                    matches = catalog.words.get(word, ())
                    budget.visit(len(matches))
                    additions.update(i for i in matches if any(a in pool for a in catalog.paths[i]))
                pool.update(additions)
                if len(pool) > self.policy.max_candidates:
                    raise _BudgetExceeded()
                common = {
                    i
                    for i in pool
                    if all(any(a in anchors for a in catalog.paths[i]) for anchors in unit_sets)
                }
                conflict = not common
                pool = common or pool
                # Compare independent profile evidence against partial labels.
                # Never let term overlap erase an explicit conflicting type.
                alternatives = set() if conflict else measured | statistical
                if len(pool | alternatives) > self.policy.max_candidates:
                    raise _BudgetExceeded()
                multiword = len(units) == 1 and units[0].end - units[0].start > 1
                # Relax a modifier only after a supported leading type. A word
                # with its own strong product reading needs local trailing evidence.
                leading = len(units) == 1 and units[0].start == min(core - brand)
                phrase = tokens[units[0].start : units[0].end]
                title_ids = catalog.title_types.get(phrase, ()) if leading else ()
                scores = {}
                for count, identifier in enumerate(sorted(pool)):
                    if count % 32 == 0:
                        await asyncio.sleep(0)
                    names = catalog.names[identifier]
                    missing = context - names
                    unsupported = {
                        w for w in missing if not self._product_context(catalog, identifier, w)
                    }
                    if leading:
                        unsupported = {
                            w
                            for w in unsupported
                            if not catalog.explains_modifier(
                                identifier, phrase, w, self.policy.min_term_support
                            )
                        }
                    if leading and (identifier, phrase) in catalog.leading_phrases:
                        # Product attributes can affect ordering, but cannot
                        # authorize a different audience or accessory.
                        unsupported = {
                            w for w in unsupported if w not in ATTRIBUTE_TERMS or w in catalog.words
                        }
                    if unsupported <= TYPE_MODIFIERS:
                        supported_brand = bool(brand_words) and all(
                            self._product_context(catalog, identifier, w) for w in brand_words
                        )
                        if (
                            measures
                            and not multiword
                            and "keyword" not in reasons[identifier]
                            and identifier not in exact
                            and identifier not in measured
                        ):
                            continue
                        scores[identifier] = _Score(
                            qualified_phrase=multiword,
                            measured=identifier in measured,
                            exact_measured_label=identifier in measured and identifier in exact,
                            modifier_penalty=-len(unsupported),
                            named_context=len(context & names),
                            statistical=identifier in statistical,
                            brand=supported_brand,
                        )
                        if unsupported:
                            exact.discard(identifier)
                        if missing - unsupported or supported_brand or identifier in measured:
                            reasons[identifier].add("category_profile")
                        if identifier in additions:
                            for ancestor in catalog.paths[identifier][:-1]:
                                reasons[identifier].update(reasons.get(ancestor, set()))
                            reasons[identifier].add("category_label")
                profile_only = alternatives - scores.keys()
                for identifier in profile_only:
                    scores[identifier] = _Score(
                        measured=identifier in measured, statistical=identifier in statistical
                    )
                    reasons[identifier].add("category_profile")
                if not scores:
                    return self._no(request, identity, True)
                best = max(scores.values())
                chosen = self._general(catalog, {i for i, score in scores.items() if score == best})
                # Keep a complete reviewed product type ahead of longer label
                # prefixes when the shopper supplied no narrowing qualifier.
                rule = self._sources.get(phrase)
                if leading and not context and not measures and rule and rule.coherent_variants:
                    declared = {s.category_id for s in self._rule_targets[key][rule.rule_id]}
                    if chosen & exact & declared:
                        chosen &= declared | exact
                learned = bool((chosen & profile_only) - measured)
                # A lone head of a longer label is unsafe when it occurs in
                # several independent product branches with no qualifier.
                if len(nouns) == 1 and not measures and len(chosen) == 1 and not multiword:
                    winner = next(iter(chosen))
                    if (
                        winner not in exact
                        and winner not in title_ids
                        and "keyword" not in reasons[winner]
                        and any(
                            catalog.loaded.artifact.by_category[i].direct_products
                            and winner not in catalog.paths[i]
                            and i not in catalog.paths[winner]
                            for i in product_pool
                        )
                    ):
                        return self._no(request, identity, True)
            if not chosen:
                return self._no(request, identity)
            rule = (
                self._sources.get(tokens[units[0].start : units[0].end])
                if len(units) == 1
                else None
            )
            family = bool(
                rule
                and rule.coherent_variants
                and not conflict
                and len(chosen) > 1
                and all("keyword" in reasons[i] or i in exact for i in chosen)
            )
            if len(chosen) > (16 if family else 3) or (conflict and len(chosen) < 2):
                return self._no(request, identity, True)
            ambiguous = not family and (conflict or len(chosen) > 1)
            candidates = []
            for identifier in sorted(chosen):
                evidence = reasons[identifier]
                if brand:
                    evidence.add("brand")
                strength: Literal["low", "medium", "high"] = (
                    "low"
                    if learned or "parent_fallback" in evidence
                    else "high"
                    if identifier in exact and not ambiguous and "category_profile" not in evidence
                    else "medium"
                )
                candidates.append(
                    CategoryCandidate(
                        category_id=identifier,
                        path=catalog.paths[identifier],
                        confidence=HeuristicConfidence(strength=strength),
                        reasons=tuple(sorted(evidence)),
                    )
                )
            return CategoryPrediction(
                schema_version="1.1" if family else "1.0",
                binding=request.binding,
                input_sha256=request.input_sha256,
                resolver=identity,
                status="ambiguous" if ambiguous else "predicted",
                reason="multiple_categories" if ambiguous else "matched",
                candidates=() if family else tuple(candidates),
                family=CategoryFamily(
                    label=" ".join(tokens[units[0].start : units[0].end]), members=tuple(candidates)
                )
                if family
                else None,
            )
        except _BudgetExceeded:
            return self._no(request, identity, True)
