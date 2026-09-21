"""Source-authorized canonical state and scope recovery contracts."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from search_platform.contracts.acceptance import Contract, ItemMetadata, OpaqueId, Revision


class CanonicalEntityIdentity(Contract):
    type: Literal["item"]
    id: OpaqueId
    incarnation: UUID


class CanonicalDomainState(Contract):
    domain: Literal["metadata"]
    revision: Revision
    state: Literal["present", "cleared"]
    payload: ItemMetadata | None


class CanonicalScopeFence(Contract):
    scope_id: OpaqueId
    authority_generation: int = Field(ge=1)
    scope_epoch: int = Field(ge=1)
    mutation_revision: Revision


class CanonicalEntityState(Contract):
    tenant_id: OpaqueId
    source_id: OpaqueId
    entity: CanonicalEntityIdentity
    lifecycle: Literal["active", "unpublished", "tombstoned"]
    head_revision: int = Field(ge=1)
    domains: list[CanonicalDomainState] = Field(min_length=1, max_length=1)
    scope: CanonicalScopeFence


class CanonicalScopeCheckpoint(Contract):
    tenant_id: OpaqueId
    source_id: OpaqueId
    scope_id: OpaqueId
    entity_type: Literal["item"]
    domain: Literal["metadata"]
    lifecycle_allowed: bool
    authority_generation: int = Field(ge=1)
    scope_epoch: int = Field(ge=1)
    mutation_revision: Revision
