"""Versioned validation and deterministic normalization of reviewed text aliases."""

import json
import unicodedata
from collections.abc import Sequence
from typing import Any

from search_platform.contracts.contextual_facets import QueryAliasRule
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.word_safety import UNIT_WORDS as UNIT_WORDS

ALIAS_SECTION_BYTES = 65536


def alias_key(value: str) -> str:
    """Case-insensitive NFC phrase key; ZWNJ and whitespace delimit words."""
    phrase = " ".join(unicodedata.normalize("NFC", value).replace("\u200c", " ").split())
    return unicodedata.normalize("NFC", phrase.casefold())


def invalid(message: str) -> AcceptanceError:
    return AcceptanceError(422, "INVALID_QUERY_ALIASES", message)


def compile_aliases(rules: Sequence[QueryAliasRule]) -> list[dict[str, Any]]:
    """Reject ambiguity, identifiers, cycles and oversized policy sections."""
    if len(rules) > 256:
        raise invalid("At most 256 reviewed query aliases are supported.")
    if (
        len(
            json.dumps([rule.model_dump(mode="json") for rule in rules], ensure_ascii=True).encode()
        )
        > ALIAS_SECTION_BYTES
    ):
        raise invalid("The reviewed alias section exceeds 64 KiB.")
    compiled: list[dict[str, Any]] = []
    ids: set[str] = set()
    sources: set[str] = set()

    def phrase(value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeError as exc:
            raise invalid("Alias phrases must contain valid UTF-8.") from exc
        if any(
            not (unicodedata.category(c)[0] in ("L", "M") or c == " " or c == "\u200c")
            for c in value
        ):
            raise invalid(
                "Aliases accept words and phrases only; codes, digits and punctuation are protected."
            )
        normalized = alias_key(value)
        if not 2 <= len(normalized) <= 128 or len(normalized.encode()) > 512:
            raise invalid(
                "Alias phrases must be between 2 and 128 characters and at most 512 bytes."
            )
        if not any(unicodedata.category(c)[0] == "L" for c in normalized):
            raise invalid("Alias phrases must contain letters.")
        if any(word in UNIT_WORDS for word in normalized.split()):
            raise invalid("Measurement and capacity units cannot be rewritten as query aliases.")
        return normalized

    for rule in rules:
        source = phrase(rule.source)
        alternatives = [phrase(value) for value in rule.alternatives]
        if rule.id in ids or source in sources:
            raise invalid("Alias IDs and normalized source phrases must be unique.")
        if source in alternatives or len(alternatives) != len(set(alternatives)):
            raise invalid("Alias alternatives must be distinct from their source and each other.")
        ids.add(rule.id)
        sources.add(source)
        compiled.append(
            {
                "id": rule.id,
                "source": source,
                "alternatives": alternatives,
                **({"review_reference": rule.review_reference} if rule.review_reference else {}),
            }
        )
    # One-hop execution never chains. Reject cycles as well so a reviewed rule
    # cannot silently change direction when another source is later introduced.
    graph = {rule["source"]: rule["alternatives"] for rule in compiled}

    visited: set[str] = set()
    active: set[str] = set()

    def visit(source: str) -> None:
        if source in active:
            raise invalid("Alias mappings must not contain cycles.")
        if source in visited:
            return
        active.add(source)
        for alternative in graph.get(source, []):
            visit(alternative)
        active.remove(source)
        visited.add(source)

    for source in graph:
        visit(source)
    compiled.sort(key=lambda rule: rule["id"])
    if len(json.dumps(compiled, ensure_ascii=True, allow_nan=False).encode()) > ALIAS_SECTION_BYTES:
        raise invalid("The reviewed alias section exceeds 64 KiB.")
    return compiled
