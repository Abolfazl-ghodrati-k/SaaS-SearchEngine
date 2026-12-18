"""Private, tenant-bound Persian attribute features for offline experiments."""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import Field

from search_platform.category_intelligence.contracts import (
    CategorySnapshot,
    Contract,
    Digest,
    Label,
    fingerprint,
)
from search_platform.category_intelligence.profiles import (
    ARABIC_MARKS,
    LETTER_FOLD,
    ProfileProduct,
)
from search_platform.category_intelligence.vocabulary import NEGATIONS
from search_platform.search.normalization import normalize_query_text

FieldName = Literal["color", "size", "brand", "audience"]
Origin = Literal["structured", "title", "query"]
FIELDS: tuple[FieldName, ...] = ("color", "size", "brand", "audience")
_GENERIC = {"متفرقه", "بدون برند", "no brand", "generic", "unknown", "نامشخص"}
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789.")
# Keep identifiers together. Neither the 42 in AB-42 nor XL in XL-500 is a size.
_TOKEN = re.compile(r"[^\W_]+(?:[./_+-][^\W_]+)*")
_SIZE_SEPARATOR = re.compile(r"(?<=\d)\s*[×*–—-]\s*(?=\d)")
_NUMBER = re.compile(r"\d{1,3}(?:\.5)?")
_MARKERS = {"سایز", "اندازه", "size"}
_DIMENSION = {"x", "در", "تا", "الی", "by"}
_MODEL = {"مدل", "کد", "model", "sku"}
_PALETTE = {"رنگ", "color", "colour"}
_MEASURES = {"سانتی", "میلی", "متر", "اینچ", "گرم", "عدد", "عددی", "لیتر", "cm", "ml", "mm", "kg"}
_NEGATED = NEGATIONS | {"غیر", "نمیخوام", "نمیخواهم", "نیست", "not", "except", "without"}
_COLORS = {
    "red": ("قرمز", "سرخ", "red"),
    "black": ("سیاه", "مشکی", "black"),
    "white": ("سفید", "white"),
    "blue": ("آبی", "blue"),
    "navy": ("سرمه ای", "سرمهای", "navy", "navy blue"),
    "green": ("سبز", "green"),
    "yellow": ("زرد", "yellow"),
    "pink": ("صورتی", "pink"),
    "orange": ("نارنجی", "orange"),
    "purple": ("بنفش", "purple"),
    "brown": ("قهوه ای", "قهوهای", "brown"),
    "grey": ("طوسی", "خاکستری", "grey", "gray"),
    "gold": ("طلایی", "gold"),
    "silver": ("نقره ای", "نقرهای", "silver"),
    "burgundy": ("زرشکی", "burgundy"),
    "turquoise": ("فیروزه ای", "فیروزهای", "turquoise"),
    "cream": ("کرم", "cream"),
}
_AUDIENCES = {
    "men": ("مردانه", "مردونه", "mens", "men"),
    "women": ("زنانه", "زنونه", "women", "womens"),
    "boys": ("پسرانه", "پسرونه", "boys"),
    "girls": ("دخترانه", "دخترونه", "girls"),
    "kids": ("بچگانه", "بچگونه", "کودک", "kids", "children"),
    "infants": ("نوزادی", "نوزاد", "baby"),
    "unisex": ("یونیسکس", "unisex"),
}
_SIZES = {
    "xs": ("xs", "ایکس اسمال"),
    "s": ("s", "اسمال", "small", "کوچک", "کوچیک"),
    "m": ("m", "مدیوم", "medium", "متوسط"),
    "l": ("l", "لارج", "large", "بزرگ"),
    "xl": ("xl", "ایکس لارج"),
    "xxl": ("xxl", "2xl", "دو ایکس لارج"),
    "xxxl": ("xxxl", "3xl"),
}


def words(value: str) -> tuple[str, ...]:
    text = normalize_query_text(value).casefold().translate(LETTER_FOLD).translate(_DIGITS)
    return tuple(_TOKEN.findall(ARABIC_MARKS.sub("", text)))


def _forms(groups: dict[str, tuple[str, ...]]) -> dict[tuple[str, ...], str]:
    return {words(alias): key for key, aliases in groups.items() for alias in aliases}


_COLOR = _forms(_COLORS)
_AUDIENCE = _forms(_AUDIENCES)
_SIZE = _forms(_SIZES)
_FORMS: dict[FieldName, dict[tuple[str, ...], str]] = {
    "color": _COLOR,
    "audience": _AUDIENCE,
    "size": _SIZE,
}
_NEGATIVE_PHRASES = (("نمی", "خواهم"), ("نمی", "خوام"), ("به", "جز"))


class AttributeSignal(Contract):
    field: FieldName
    values: Annotated[tuple[Label, ...], Field(min_length=1, max_length=16)]
    origin: Origin


class QueryFeatures(Contract):
    revision: Digest
    query_sha256: Digest
    signals: tuple[AttributeSignal, ...]
    type_tokens: tuple[str, ...]
    bypass: Literal["negation", "no_type", "too_long"] | None = None


def check_product(snapshot: CategorySnapshot, product: ProfileProduct) -> None:
    scope = snapshot.profiles.scope
    if (
        scope.source_ids != (product.source_id,)
        or product.tenant_id != scope.tenant_id
        or product.generation_id != scope.generation_id
        or any(c not in snapshot.taxonomy.by_id for c in product.category_ids)
    ):
        raise ValueError("Product outside the selected single-source catalog")


def _brand(value: str) -> str | None:
    name = " ".join(words(value))
    if not name or len(name) > 256 or name in _GENERIC:
        return None
    return name


def _normalize(field: FieldName, value: str) -> str | None:
    if field == "brand":
        return _brand(value)
    key = words(value)
    if field == "size":
        if key and key[0] in _MARKERS:
            key = key[1:]
        if len(key) == 1 and _NUMBER.fullmatch(key[0]):
            return key[0]
    return _FORMS[field].get(key)


def _negated(tokens: tuple[str, ...]) -> bool:
    return bool(set(tokens) & _NEGATED) or any(
        tokens[i : i + 2] in _NEGATIVE_PHRASES for i in range(len(tokens))
    )


@dataclass(frozen=True)
class _Match:
    field: FieldName
    value: str
    end: int


class AttributeExtractor:
    """One immutable vocabulary per verified snapshot. Build away from requests."""

    def __init__(self, snapshot: CategorySnapshot, brands: Iterable[str] = ()) -> None:
        if len(snapshot.profiles.scope.source_ids) != 1:
            raise ValueError("Select exactly one source for attribute evidence")
        self.snapshot = snapshot
        # A local brand named after a product type must not consume that noun.
        blocked = {words(node.label) for node in snapshot.taxonomy.nodes}
        lexicon: dict[tuple[str, ...], str] = {}
        for raw in brands:
            name = _brand(raw)
            if name is None:
                continue
            key = tuple(name.split())
            if (
                len(name) < 2
                or len(key) > 5
                or not any(c.isalpha() for c in name)
                or key in blocked
                or key in _COLOR
                or key in _SIZE
                or key in _AUDIENCE
            ):
                continue
            lexicon[key] = name
            if len(lexicon) > 50_000:
                raise ValueError("Brand vocabulary exceeds the offline budget")
        self._brands = MappingProxyType(lexicon)
        self.revision = fingerprint(
            {
                "version": "attributes-2",
                "binding": snapshot.binding.model_dump(mode="json"),
                "brands": sorted(lexicon.values()),
                "colors": _COLORS,
                "audience": _AUDIENCES,
                "sizes": _SIZES,
            }
        )

    @classmethod
    def from_catalog(
        cls, snapshot: CategorySnapshot, products: Iterable[ProfileProduct]
    ) -> "AttributeExtractor":
        def supplied() -> Iterable[str]:
            for product in products:
                check_product(snapshot, product)
                for attr in product.attributes:
                    if attr.key == "brand":
                        yield from attr.values

        return cls(snapshot, supplied())

    def _at(self, tokens: tuple[str, ...], i: int, query: bool) -> _Match | None:
        prev = tokens[i - 1] if i else ""
        if prev in _MODEL:
            return None
        for n in range(min(5, len(tokens) - i), 0, -1):
            segment = tokens[i : i + n]
            end = i + n
            following = tokens[end] if end < len(tokens) else ""
            if segment in self._brands:
                return _Match("brand", self._brands[segment], end)
            if segment in _COLOR:
                # Cream can be a product noun. An explicit marker disambiguates it.
                if _COLOR[segment] == "cream" and prev not in _PALETTE:
                    continue
                return _Match("color", _COLOR[segment], end)
            if segment in _AUDIENCE:
                return _Match("audience", _AUDIENCE[segment], end)
            if following in _MEASURES or following in _DIMENSION:
                continue
            marked = prev in _MARKERS
            if marked and n == 1 and _NUMBER.fullmatch(segment[0]):
                return _Match("size", segment[0], end)
            if segment in _SIZE and (
                marked
                or (
                    len(segment[0]) > 1
                    and (query or segment[0] in {"xs", "xl", "xxl", "xxxl", "2xl", "3xl"})
                )
            ):
                return _Match("size", _SIZE[segment], end)
        return None

    def _scan(
        self, tokens: tuple[str, ...], query: bool
    ) -> tuple[dict[FieldName, set[str]], tuple[str, ...]]:
        values: dict[FieldName, set[str]] = defaultdict(set)
        other: list[str] = []
        model_span = False
        i = 0
        while i < len(tokens):
            if tokens[i] in _MODEL:
                model_span = True
            elif tokens[i] in _PALETTE:
                model_span = False
            hit = self._at(tokens, i, query)
            # A color word inside a model name may instead denote a flavor,
            # ingredient or edition. Require an explicit marker in that span.
            if model_span and hit is not None and hit.field == "color":
                hit = None
            if hit is None:
                other.append(tokens[i])
                i += 1
                continue
            values[hit.field].add(hit.value)
            if other and (
                (hit.field == "size" and other[-1] in _MARKERS)
                or (hit.field == "color" and other[-1] in _PALETTE)
            ):
                other.pop()
            i = hit.end
        return values, tuple(other)

    def query(self, text: str) -> QueryFeatures:
        if len(text) > 1024:
            raise ValueError("Query exceeds the text limit")
        tokens = words(_SIZE_SEPARATOR.sub(" x ", text))
        common = dict(revision=self.revision, query_sha256=fingerprint(text))
        if len(tokens) > 64 or _negated(tokens):
            return QueryFeatures(
                **common,
                signals=(),
                type_tokens=(),
                bypass="too_long" if len(tokens) > 64 else "negation",
            )
        found, rest = self._scan(tokens, True)
        substantive = any(
            t
            not in {
                "و",
                "یا",
                "با",
                "برای",
                "در",
                "به",
                "the",
                "and",
                "or",
                "خرید",
                "مدل",
                "رنگ",
                "سایز",
            }
            and any(c.isalpha() for c in t)
            for t in rest
        )
        signals = tuple(
            AttributeSignal(field=k, values=tuple(sorted(found[k])), origin="query")
            for k in FIELDS
            if len(found[k]) == 1 and substantive
        )
        return QueryFeatures(
            **common, signals=signals, type_tokens=rest, bypass=None if substantive else "no_type"
        )

    def product(self, product: ProfileProduct) -> tuple[AttributeSignal, ...]:
        check_product(self.snapshot, product)
        tokens = words(_SIZE_SEPARATOR.sub(" x ", product.title))
        title = self._scan(tokens, False)[0] if not _negated(tokens) else {}
        supplied = {a.key: a.values for a in product.attributes}
        result = []
        for field in FIELDS:
            # Unknown structured data blocks a speculative fallback from the title.
            if field in supplied:
                values = {_normalize(field, v) for v in supplied[field]}
                if None in values:
                    continue
                result.append(
                    AttributeSignal(
                        field=field,
                        values=tuple(sorted(v for v in values if v)),
                        origin="structured",
                    )
                )
            elif len(title.get(field, ())) == 1:
                result.append(
                    AttributeSignal(field=field, values=tuple(title[field]), origin="title")
                )
        return tuple(result)
