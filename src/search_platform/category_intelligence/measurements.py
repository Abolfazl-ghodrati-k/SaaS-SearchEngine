"""Private numeric attribute features shared by indexing and category inference."""

import re
from types import MappingProxyType

# Units qualify product terms. The quantity itself remains in the lexical query.
UNIT_ALIASES = MappingProxyType(
    {
        "نفره": "نفره",
        "نفری": "نفره",
        "نفر": "نفره",
        "لیتر": "لیتر",
        "لیتری": "لیتر",
        "l": "لیتر",
        "میلی لیتر": "میلیلیتر",
        "میلی لیتری": "میلیلیتر",
        "ml": "میلیلیتر",
        "متر": "متر",
        "متری": "متر",
        "m": "متر",
        "سانتی متر": "سانتیمتر",
        "سانتی متری": "سانتیمتر",
        "cm": "سانتیمتر",
        "میلی متر": "میلیمتر",
        "میلی متری": "میلیمتر",
        "mm": "میلیمتر",
        "اینچ": "اینچ",
        "اینچی": "اینچ",
        "گرم": "گرم",
        "گرمی": "گرم",
        "کیلو گرم": "کیلوگرم",
        "کیلو گرمی": "کیلوگرم",
        "kg": "کیلوگرم",
    }
)
_NUMBER = r"\d{1,8}(?:[.٫]\d{1,4})?"
_UNITS = "|".join(unit.replace(" ", r"\s*") for unit in sorted(UNIT_ALIASES, reverse=True))
_KEYS = {key.replace(" ", ""): value for key, value in UNIT_ALIASES.items()}
_MEASUREMENT = re.compile(
    rf"(?<![\w./:-]){_NUMBER}(?:\s*[x×*]\s*{_NUMBER}){{0,2}}\s*({_UNITS})(?![\w/-])"
)
MEASUREMENT_RECIPE = {"pattern": _MEASUREMENT.pattern, "units": dict(UNIT_ALIASES)}


def extract_measurements(folded: str) -> tuple[str, frozenset[str]]:
    """Consume only entire number/unit spans in already folded feature text."""
    units = set()

    def collect(match: re.Match[str]) -> str:
        units.add(_KEYS["".join(match[1].split())])
        return " "

    return _MEASUREMENT.sub(collect, folded), frozenset(units)
