"""Tenant- and source-scoped canonical CAS recovery reads."""

from typing import Literal

from sqlalchemy import Engine, text

from search_platform.contracts.acceptance import ItemMetadata
from search_platform.contracts.canonical_recovery import (
    CanonicalDomainState,
    CanonicalEntityIdentity,
    CanonicalEntityState,
    CanonicalScopeCheckpoint,
    CanonicalScopeFence,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def read_entity(
    engine: Engine, claims: Claims, entity_type: Literal["item"], entity_id: str
) -> CanonicalEntityState:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT c.item_id,c.incarnation,c.lifecycle,c.head_revision,
                  c.domain_revision,c.metadata,s.scope_id,s.authority_generation,
                  s.scope_epoch,s.mutation_revision
                  FROM platform.canonical_item c
                  JOIN platform.ownership_scope s
                    ON s.tenant_id=c.tenant_id AND s.scope_id=c.scope_id
                   AND s.source_id=c.source_id AND s.entity_type=:entity_type
                   AND s.domain='metadata'
                  WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.item_id=:entity_id"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Canonical entity not found.")
        tombstoned = row["lifecycle"] == "tombstoned"
        return CanonicalEntityState(
            tenant_id=context.tenant_id,
            source_id=context.source_id,
            entity=CanonicalEntityIdentity(
                type=entity_type,
                id=row["item_id"],
                incarnation=row["incarnation"],
            ),
            lifecycle=row["lifecycle"],
            head_revision=row["head_revision"],
            domains=[
                CanonicalDomainState(
                    domain="metadata",
                    revision=row["domain_revision"],
                    state="cleared" if tombstoned else "present",
                    payload=None if tombstoned else ItemMetadata.model_validate(row["metadata"]),
                )
            ],
            scope=CanonicalScopeFence(
                scope_id=row["scope_id"],
                authority_generation=row["authority_generation"],
                scope_epoch=row["scope_epoch"],
                mutation_revision=row["mutation_revision"],
            ),
        )


def read_scope(engine: Engine, claims: Claims, scope_id: str) -> CanonicalScopeCheckpoint:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT scope_id,entity_type,domain,lifecycle_allowed,
                  authority_generation,scope_epoch,mutation_revision
                  FROM platform.ownership_scope
                  WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope"""),
                {"tenant": context.tenant_id, "source": context.source_id, "scope": scope_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Canonical scope not found.")
        return CanonicalScopeCheckpoint(
            tenant_id=context.tenant_id,
            source_id=context.source_id,
            **row,
        )


def read_owned_scope(engine: Engine, claims: Claims) -> CanonicalScopeCheckpoint:
    with authenticated_transaction(engine, claims) as (connection, context):
        scope = connection.execute(
            text(
                "SELECT scope_id FROM platform.ownership_scope WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item' AND domain='metadata'"
            ),
            {"tenant": context.tenant_id, "source": context.source_id},
        ).scalar_one_or_none()
        if scope is None:
            raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Owned item scope required.")
    return read_scope(engine, claims, scope)
