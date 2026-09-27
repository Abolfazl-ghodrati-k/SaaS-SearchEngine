"""Durable audited lexical registry activation-intent persistence."""

from datetime import datetime
from typing import Any

from sqlalchemy import Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    LexicalRegistryActivationCreationResponse,
    LexicalRegistryActivationIntentResponse,
    LexicalRegistryActivationRequest,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def _response(
    row: RowMapping, *, duplicate: bool | None = None
) -> LexicalRegistryActivationIntentResponse | LexicalRegistryActivationCreationResponse:
    values: dict[str, Any] = {
        "tenant_id": row["tenant_id"],
        "activation_id": row["activation_id"],
        "registry_id": row["registry_id"],
        "registry_revision": row["registry_revision"],
        "state": row["state"],
        "principal_id": row["principal_id"],
        "source_id": row["source_id"],
        "request_id": row["request_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if duplicate is None:
        return LexicalRegistryActivationIntentResponse(**values)
    return LexicalRegistryActivationCreationResponse(**values, duplicate=duplicate)


def create(
    engine: Engine,
    claims: Claims,
    registry_id: str,
    request: LexicalRegistryActivationRequest,
    request_id: str,
) -> LexicalRegistryActivationCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        # Serialize only reuse of this tenant-scoped client identity.
        lock_identity = (
            f"{len(context.tenant_id)}:{context.tenant_id}"
            f"{len(request.activation_id)}:{request.activation_id}"
        )
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": lock_identity},
        )
        params = {
            "tenant": context.tenant_id,
            "activation": request.activation_id,
            "registry": registry_id,
            "revision": request.registry_revision,
        }
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_activation_intent
                  WHERE tenant_id=:tenant AND activation_id=:activation"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if (
                existing["registry_id"] != registry_id
                or existing["registry_revision"] != request.registry_revision
            ):
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Activation identity already targets a different registry revision.",
                )
            response = _response(existing, duplicate=True)
            assert isinstance(response, LexicalRegistryActivationCreationResponse)
            return response

        target_exists = connection.execute(
            text("""SELECT 1 FROM platform.lexical_registry_revision
              WHERE tenant_id=:tenant AND registry_id=:registry AND revision=:revision"""),
            params,
        ).scalar_one_or_none()
        if target_exists is None:
            raise AcceptanceError(
                404,
                "REGISTRY_REVISION_NOT_FOUND",
                "Lexical registry revision was not found.",
            )
        created_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        assert isinstance(created_at, datetime)
        row = (
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_activation_intent
                  (tenant_id,activation_id,registry_id,registry_revision,state,
                   principal_id,source_id,request_id,created_at,updated_at)
                  VALUES (:tenant,:activation,:registry,:revision,'requested',
                    :principal,:source,:request,:created,:created)
                  RETURNING *"""),
                {
                    **params,
                    "principal": claims.sub,
                    "source": claims.source_id,
                    "request": request_id,
                    "created": created_at,
                },
            )
            .mappings()
            .one()
        )
        response = _response(row, duplicate=False)
        assert isinstance(response, LexicalRegistryActivationCreationResponse)
        return response


def read(
    engine: Engine, claims: Claims, registry_id: str, activation_id: str
) -> LexicalRegistryActivationIntentResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_activation_intent
                  WHERE tenant_id=:tenant AND registry_id=:registry
                    AND activation_id=:activation"""),
                {
                    "tenant": context.tenant_id,
                    "registry": registry_id,
                    "activation": activation_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(
                404,
                "ACTIVATION_INTENT_NOT_FOUND",
                "Lexical registry activation intent was not found.",
            )
        response = _response(row)
        assert isinstance(response, LexicalRegistryActivationIntentResponse)
        return response
