"""Verified active configuration for customer search tuning; no mutable policy shortcuts."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.lexical_registry_compilation_store import (
    _response,
    verify_registry_row,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.indexing.document import index_name
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search.indexed import _control
from search_platform.tenancy.authentication import Claims


@dataclass
class ActiveConfiguration:
    generation: dict[str, Any] | None
    suppressed: list[str]
    now: Any
    admitted: bool | None
    artifact: CompiledLexicalRegistry | None
    bundle: dict[str, Any] | None

    def gaps(self, indexed_enabled: bool = True) -> list[str]:
        result = [] if indexed_enabled else ["indexed_serving_disabled"]
        if self.admitted is False:
            result.append("traffic_not_admitted")
        if self.generation is None:
            return [*result, "no_active_generation"]
        if self.generation["generation_plan_id"] is None:
            result.append("managed_generation_required")
        if self.bundle is None:
            result.append("contextual_policy_required")
        return result

    def require(self, compilation: str, *, indexed_enabled: bool = True) -> None:
        if self.generation is None or self.generation["compilation_id"] != compilation:
            raise AcceptanceError(
                409, "SEARCH_CONFIGURATION_CHANGED", "Refresh search configuration."
            )
        if self.gaps(indexed_enabled):
            raise AcceptanceError(
                409,
                "CONTEXTUAL_FACETS_UNAVAILABLE",
                "Compatible managed generation, policy and indexed serving are required.",
            )


def active(connection: Connection, claims: Claims) -> ActiveConfiguration:
    generation, suppressed, now, admitted = _control(
        connection, claims, metadata=True, contextual=True
    )
    artifact = bundle = None
    if generation is not None and generation["physical_index"] != index_name(
        generation["generation_id"]
    ):
        raise EngineFailure("ENGINE_GENERATION_IDENTITY_INVALID")
    if generation is not None and generation["generation_plan_id"] is not None:
        compiled_index_construction.verify_plan_binding(generation, generation["plan_row"])
        compilation = generation["compilation_row"]
        verify_registry_row(compilation, generation["registry_row"])
        artifact = compiled_index_construction.verify_artifact_binding(
            generation, compilation, _response(compilation).compiled_artifact
        )
        if generation["policy_row"] is not None:
            bundle = verified(generation["policy_row"], artifact)
    return ActiveConfiguration(generation, suppressed, now, admitted, artifact, bundle)
