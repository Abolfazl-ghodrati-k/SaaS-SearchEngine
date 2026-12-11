"""Bind explicit identity intent to configured exact fields without textual fallback."""

import re
from typing import Any

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    CompiledLexicalRegistry,
    CompiledRegistryField,
)
from search_platform.contracts.profile_search import ProtectedIdentifier

IDENTITY_PATHS = frozenset(("item_id", "identifiers", "model_id"))
SKU_SUFFIX = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*", re.ASCII)


def exact_identity(field: CompiledRegistryField) -> bool:
    return (
        field.path in IDENTITY_PATHS
        and field.indexed_type == "keyword"
        and field.lexical_mode in ("exact", "disabled")
        and (field.searchable or field.filterable)
    )


def namespaced_sku(
    artifact: CompiledLexicalRegistry, query: str, prefixes: list[str]
) -> ProtectedIdentifier | None:
    """Recognize only a whole, case-sensitive SKU in an operator-declared namespace."""
    value = query.strip()
    if not prefixes or len(value) > 128:
        return None
    for prefix in prefixes:
        suffix = value[len(prefix) :] if value.startswith(prefix) else ""
        if SKU_SUFFIX.fullmatch(suffix) and any("0" <= char <= "9" for char in suffix):
            if any(
                field.name == "sku" and field.path == "identifiers" and exact_identity(field)
                for field in artifact.registry_fields
            ):
                return ProtectedIdentifier(field="sku", value=value)
            break
    return None


def identifier_constraints(
    artifact: CompiledLexicalRegistry, protected: list[ProtectedIdentifier]
) -> list[dict[str, Any]]:
    configured = {field.name: field for field in artifact.registry_fields}
    constraints: list[dict[str, Any]] = []
    for selection in protected:
        field = configured.get(selection.field)
        if field is None or not exact_identity(field):
            raise AcceptanceError(
                400,
                "INVALID_PROTECTED_IDENTIFIER",
                "Protected identifiers require a configured exact identity field.",
            )
        constraints.append({"term": {field.path: selection.value}})
    return constraints
