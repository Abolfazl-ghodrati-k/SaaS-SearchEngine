"""Frozen Persian text-analysis policies and identity-safe request preprocessing.

Text folding belongs to the field's index/search analyzer. Request text is also
used by exact keyword clauses, so its only transformations remain NFC and trim.
Keep old policies unchanged: generation artifacts and cursor fingerprints pin them.
"""

import unicodedata
from typing import Any

from search_platform.contracts.lexical_registry import CompiledAnalyzer


def normalize_query_text(value: str) -> str:
    """Keep existing NFC/trim semantics; do not fold letters, digits or punctuation."""
    return unicodedata.normalize("NFC", value).strip()


def analyzer_spec(version: str) -> CompiledAnalyzer:
    """Return a fresh copy of the immutable compiler/analyzer policy."""
    if version not in ("1.0", "1.1"):
        raise ValueError("Unsupported analyzer version")
    return CompiledAnalyzer(
        name="catalog_text_v1" if version == "1.0" else "catalog_text_v2",
        char_filters=["zwnj_space" if version == "1.0" else "zwnj_space_v2"],
        tokenizer="standard",
        token_filters=[
            "lowercase",
            "decimal_digit",
            "arabic_normalization",
            "persian_normalization",
        ],
    )


def compiled_character_filter(name: str) -> dict[str, Any]:
    """Preserve both historical mapping encodings, including the legacy behavior."""
    if name not in ("zwnj_space", "zwnj_space_v2"):
        raise ValueError("Unsupported normalization character filter")
    return {
        "type": "mapping",
        "mappings": ["\u200c=>\u0020" if name == "zwnj_space" else r"\u200c=>\u0020"],
    }


def legacy_analysis(version: str) -> dict[str, Any]:
    """Fixed indexes use a stable filter name while pinning its versioned rule."""
    spec = analyzer_spec(version)
    return {
        "char_filter": {"zwnj_space": compiled_character_filter(spec.char_filters[0])},
        "analyzer": {
            spec.name: {
                "type": "custom",
                "char_filter": ["zwnj_space"],
                "tokenizer": spec.tokenizer,
                "filter": spec.token_filters,
            }
        },
    }
