"""Explicit V2 text matching choices and bounded request validation."""

import unicodedata
from typing import Literal

from pydantic import StrictBool

from search_platform.contracts.lexical_registry import Contract
from search_platform.contracts.word_safety import word_script

TextMode = Literal["any_words", "all_words", "phrase", "last_prefix", "fuzzy"]
ControlledTextMode = Literal["all_words", "phrase", "last_prefix", "fuzzy"]


class TextMatching(Contract):
    mode: ControlledTextMode
    aliases_applied: StrictBool
    text_role: Literal["eligibility", "ranking"]


def validate_text_mode(query: str, mode: TextMode, protected: bool) -> None:
    """Keep the default frozen; reject unsupported approximation explicitly."""
    if mode == "any_words":
        return
    words = unicodedata.normalize("NFC", query).split()
    if not 1 <= len(words) <= 8:
        raise ValueError("Text matching modes require between one and eight words")
    if mode in ("last_prefix", "fuzzy") and protected:
        raise ValueError("Prefix and fuzzy matching cannot use protected identifiers")
    if mode == "last_prefix" and word_script(words[-1]) is None:
        raise ValueError("Prefix matching requires a final word of 4–32 eligible letters")
    if mode == "fuzzy" and not any(word_script(word) is not None for word in words):
        raise ValueError("Fuzzy matching requires at least one word of 4–32 eligible letters")
