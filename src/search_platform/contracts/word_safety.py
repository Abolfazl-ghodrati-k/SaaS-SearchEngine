"""Shared conservative word guards; exact identifiers are never normalized."""

import unicodedata

UNIT_WORDS = frozenset(
    (
        "gb",
        "gib",
        "mb",
        "mib",
        "tb",
        "tib",
        "kb",
        "kib",
        "byte",
        "bytes",
        "gigabyte",
        "megabyte",
        "terabyte",
        "mm",
        "cm",
        "km",
        "kg",
        "mg",
        "ml",
        "gram",
        "grams",
        "kilogram",
        "litre",
        "liter",
        "inch",
        "inches",
        "گیگ",
        "گیگابایت",
        "مگ",
        "مگابایت",
        "ترابایت",
        "کیلوبایت",
        "بایت",
        "متر",
        "سانتیمتر",
        "میلیمتر",
        "سانتی",
        "میلی",
        "کیلوگرم",
        "گرم",
        "میلیگرم",
        "لیتر",
        "میلیلیتر",
        "اینچ",
    )
)


def word_script(value: str) -> str | None:
    """A deliberately narrow vocabulary; codes, units and mixed scripts abstain."""
    if not 4 <= len(value) <= 32 or value.casefold() in UNIT_WORDS:
        return None
    if all("a" <= c.lower() <= "z" and c.isascii() for c in value):
        return "latin"
    if all("\u0600" <= c <= "\u06ff" and unicodedata.category(c) == "Lo" for c in value):
        return "persian"
    return None
