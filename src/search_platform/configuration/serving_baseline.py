"""Immutable observations of the fixed serving runtime; never generation execution."""

import hashlib
import json
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.serving_baseline import (
    FixedCatalogRuntime,
    LegacyRuntimeProvenance,
    ServingBaselineCreationResponse,
    ServingBaselineRequest,
    ServingBaselineResponse,
)
from search_platform.indexing.store import lock_tenant
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def semantic_digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value).encode()).hexdigest()


def fixed_runtime() -> FixedCatalogRuntime:
    return FixedCatalogRuntime()


def versioned_runtime(version: str) -> FixedCatalogRuntime:
    runtime = fixed_runtime()
    if version == "1.0":
        return runtime
    if version != "1.1":
        raise AcceptanceError(409, "RUNTIME_NOT_SUPPORTED", "Unsupported analyzer runtime.")
    return FixedCatalogRuntime.model_validate(
        {
            **runtime.model_dump(),
            "runtime_contract_version": "fixed_catalog_runtime/1.1",
            "analyzer": "catalog_text_v2",
        }
    )


def current_generation(connection: Connection, tenant: str) -> RowMapping | None:
    return (
        connection.execute(
            text("""SELECT * FROM platform.search_generation
      WHERE tenant_id=:tenant AND state='active'"""),
            {"tenant": tenant},
        )
        .mappings()
        .one_or_none()
    )


def serving_fence(connection: Connection, tenant: str) -> tuple[str, int | None]:
    """Caller holds lock_tenant. Ever-served count detects bootstrap A→empty ABA."""
    current = current_generation(connection, tenant)
    if current is None:
        count = int(
            connection.execute(
                text("""SELECT count(*) FROM platform.search_generation
          WHERE tenant_id=:tenant AND activated_at IS NOT NULL"""),
                {"tenant": tenant},
            ).scalar_one()
        )
        return semantic_digest({"kind": "bootstrap", "serving_history_count": count}), count
    return semantic_digest(
        {
            "generation_id": str(current["generation_id"]),
            "version": current["version"],
            "epoch": current["epoch"],
            "placement_bucket": current["placement_bucket"],
            "activated_at": current["activated_at"].isoformat(),
        }
    ), None


def resolve(connection: Connection, tenant: str, baseline: str) -> RowMapping:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.serving_baseline
      WHERE tenant_id=:tenant AND baseline_id=:baseline"""),
            {"tenant": tenant, "baseline": baseline},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(404, "SERVING_BASELINE_NOT_FOUND", "Serving baseline was not found.")
    response(row)
    return row


def is_current(connection: Connection, row: RowMapping) -> bool:
    generation = current_generation(connection, row["tenant_id"])
    return generation is not None and all(
        generation[left] == row[right]
        for left, right in (
            ("generation_id", "generation_id"),
            ("placement_bucket", "placement_bucket"),
            ("version", "generation_version"),
            ("epoch", "generation_epoch"),
            ("activated_at", "generation_activated_at"),
        )
    )


def response(row: RowMapping) -> ServingBaselineResponse:
    if row["kind"] != "legacy_fixed_runtime":
        raise AcceptanceError(
            409,
            "COMPILED_RUNTIME_NOT_SUPPORTED",
            "Compiled runtime admission is not yet supported.",
        )
    contract = FixedCatalogRuntime.model_validate(row["runtime_contract"])
    if (
        contract != versioned_runtime(contract.runtime_contract_version.rsplit("/", 1)[1])
        or semantic_digest(contract.model_dump(mode="json")) != row["baseline_semantic_digest"]
    ):
        raise AcceptanceError(
            500, "BASELINE_INTEGRITY_FAILURE", "Serving baseline integrity verification failed."
        )
    keys = ServingBaselineResponse.model_fields.keys() - {"provenance"}
    return ServingBaselineResponse(
        **{key: row[key] for key in keys},
        provenance=LegacyRuntimeProvenance(runtime_contract=contract),
    )


def create(
    engine: Engine, claims: Claims, request: ServingBaselineRequest, request_id: str
) -> ServingBaselineCreationResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        lock_tenant(connection, context.tenant_id)
        params = {**request.model_dump(), "tenant": context.tenant_id}
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.serving_baseline
          WHERE tenant_id=:tenant AND baseline_id=:baseline_id"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if any(existing[key] != value for key, value in request.model_dump().items()):
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Baseline identity has different inputs."
                )
            return ServingBaselineCreationResponse(
                **response(existing).model_dump(), duplicate=True
            )
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
          WHERE tenant_id=:tenant AND generation_id=:generation_id"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if generation is None:
            raise AcceptanceError(404, "GENERATION_NOT_FOUND", "Generation was not found.")
        if (
            generation["state"] != "active"
            or generation["version"] != request.generation_version
            or generation["epoch"] != request.generation_epoch
        ):
            raise AcceptanceError(
                409, "STALE_SERVING_BASELINE", "Serving generation fence changed."
            )
        if generation["schema_version"] != "title-index-v1":
            raise AcceptanceError(
                409, "RUNTIME_NOT_SUPPORTED", "Generation runtime is not supported."
            )
        contract = versioned_runtime(generation["analyzer_version"]).model_dump(mode="json")
        row = (
            connection.execute(
                text("""INSERT INTO platform.serving_baseline
          (tenant_id,baseline_id,placement_bucket,generation_id,generation_version,generation_epoch,
           generation_activated_at,kind,runtime_contract,baseline_semantic_digest,
           principal_id,source_id,request_id)
          VALUES (:tenant,:baseline_id,:bucket,:generation_id,:generation_version,:generation_epoch,
           :activated,'legacy_fixed_runtime',CAST(:contract AS jsonb),:digest,:principal,:source,:request)
          RETURNING *"""),
                {
                    **params,
                    "bucket": generation["placement_bucket"],
                    "activated": generation["activated_at"],
                    "contract": canonical(contract),
                    "digest": semantic_digest(contract),
                    "principal": claims.sub,
                    "source": claims.source_id,
                    "request": request_id,
                },
            )
            .mappings()
            .one()
        )
        return ServingBaselineCreationResponse(**response(row).model_dump(), duplicate=False)


def read(engine: Engine, claims: Claims, baseline_id: str) -> ServingBaselineResponse:
    with authenticated_transaction(engine, claims) as (connection, context):
        return response(resolve(connection, context.tenant_id, baseline_id))
