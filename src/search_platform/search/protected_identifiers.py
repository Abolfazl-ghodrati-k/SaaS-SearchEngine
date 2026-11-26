"""Bind explicit identity intent to configured exact fields without textual fallback."""

from typing import Any

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import ProtectedIdentifier

IDENTITY_PATHS = frozenset(("item_id", "identifiers", "model_id"))


def identifier_constraints(
    artifact: CompiledLexicalRegistry, protected: list[ProtectedIdentifier]
) -> list[dict[str, Any]]:
    configured = {field.name: field for field in artifact.registry_fields}
    constraints: list[dict[str, Any]] = []
    for selection in protected:
        field = configured.get(selection.field)
        if (
            field is None
            or field.path not in IDENTITY_PATHS
            or field.indexed_type != "keyword"
            or field.lexical_mode not in ("exact", "disabled")
            or not (field.searchable or field.filterable)
        ):
            raise AcceptanceError(
                400,
                "INVALID_PROTECTED_IDENTIFIER",
                "Protected identifiers require a configured exact identity field.",
            )
        constraints.append({"term": {field.path: selection.value}})
    return constraints
