"""Explicit four-record acceptance transaction. No projection side effects."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.acceptance import (
    AcceptanceResponse,
    AcceptanceResult,
    AcceptedEntity,
    IndexProgress,
    ItemCreate,
    ItemDelete,
    ItemMutation,
    ItemPatchMutation,
    ItemSetVisibility,
    ProjectionProgress,
    ReceiptResponse,
    ReceiptResult,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.snapshot.fence import reject_active_apply
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def normalized_content(mutation: ItemMutation) -> tuple[str, str]:
    # IDs remain case-sensitive/exact. Title is NFC; timestamps are UTC. Echo and trace
    # are nonsemantic. Defaults are included so omitted/null trace never changes identity.
    body = mutation.model_dump(mode="json", exclude={"tenant_id", "trace"})
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return canonical, "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def response_from_row(row: RowMapping, duplicate: bool) -> AcceptanceResponse:
    receipt = str(row["receipt_id"])
    return AcceptanceResponse(
        request_id=row["request_id"],
        receipt_id=receipt,
        duplicate=duplicate,
        normalized_hash=row["normalized_hash"],
        entity=AcceptedEntity(type="item", id=row["item_id"], incarnation=str(row["incarnation"])),
        result=AcceptanceResult(
            head_revision=row["head_revision"],
            domain_revision=row["domain_revision"],
            scope_epoch=row["scope_epoch"],
        ),
        progress_url=f"/v1/receipts/{receipt}",
        accepted_at=row["accepted_at"],
    )


def revision_conflict_details(
    expected_head: int,
    expected_domain: int,
    current_head: int,
    current_domain: int,
) -> dict[str, str | int]:
    return {
        "expected_head_revision": expected_head,
        "current_head_revision": current_head,
        "expected_domain_revision": expected_domain,
        "current_domain_revision": current_domain,
    }


def accept_item(
    engine: Engine | Connection,
    claims: Claims,
    mutation: ItemMutation,
    request_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> AcceptanceResponse:
    canonical, normalized_hash = normalized_content(mutation)
    with authenticated_transaction(engine, claims) as (connection, tenant):
        if mutation.source_id != tenant.source_id or mutation.tenant_id not in (
            None,
            tenant.tenant_id,
        ):
            raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Tenant/source is not authorized.")
        params: dict[str, Any] = {
            "tenant": tenant.tenant_id,
            "source": tenant.source_id,
            "event": mutation.event_id,
        }
        # One whole-item ownership scope in this slice. Its lock serializes duplicates,
        # authority/fence changes and its mutation revision. Partition unique keys remain
        # the independent final constraint. Finer concurrency is a measured later change.
        scope = (
            connection.execute(
                text(
                    "SELECT * FROM platform.ownership_scope "
                    "WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item' "
                    "AND domain='metadata' FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if scope is None or not scope["lifecycle_allowed"]:
            raise AcceptanceError(
                403, "AUTHORIZATION_FAILED", "Item lifecycle and metadata authority required."
            )
        placement = (
            connection.execute(
                text(
                    "SELECT placement_bucket, placement_epoch FROM platform.tenant "
                    "WHERE tenant_id=:tenant"
                ),
                params,
            )
            .mappings()
            .one()
        )
        params["bucket"] = placement["placement_bucket"]
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.mutation_receipt "
                    "WHERE placement_bucket=:bucket AND tenant_id=:tenant AND source_id=:source AND event_id=:event"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            if existing["normalized_hash"] != normalized_hash:
                raise AcceptanceError(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Event identity already has different content.",
                    receipt_id=str(existing["receipt_id"]),
                )
            result = response_from_row(existing, True)
        else:
            reject_active_apply(
                connection, tenant.tenant_id, tenant.source_id, str(scope["scope_id"])
            )
            if mutation.authority_generation != scope["authority_generation"]:
                raise AcceptanceError(
                    403, "AUTHORIZATION_FAILED", "Authority generation is not current."
                )
            if mutation.scope_epoch != scope["scope_epoch"]:
                raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Scope epoch is not current.")
            native = mutation.ordering.mode == "native"
            catalog_schema = connection.execute(
                text("SELECT to_regclass('platform.catalog_ordering') IS NOT NULL")
            ).scalar_one()
            policy = (
                (
                    connection.execute(
                        text(
                            "SELECT mode FROM platform.catalog_ordering WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item'"
                        ),
                        params,
                    ).scalar_one_or_none()
                    or "platform_cas"
                )
                if catalog_schema
                else "platform_cas"
            )
            if policy != mutation.ordering.mode:
                raise AcceptanceError(
                    409,
                    "ORDERING_MODE_CONFLICT",
                    "Mutation ordering does not match source registration.",
                )
            if native:
                from search_platform.contracts.acceptance import NativeOrdering

                assert isinstance(mutation.ordering, NativeOrdering)
                previous_version = (
                    connection.execute(
                        text(
                            "SELECT * FROM platform.native_item_version WHERE tenant_id=:tenant AND source_id=:source AND item_id=:item AND domain=:domain FOR UPDATE"
                        ),
                        {**params, "item": mutation.entity.id, "domain": mutation.domain},
                    )
                    .mappings()
                    .one_or_none()
                )
                if (
                    previous_version is not None
                    and (previous_version["authority_generation"], previous_version["scope_epoch"])
                    == (scope["authority_generation"], scope["scope_epoch"])
                    and mutation.ordering.source_version < previous_version["source_version"]
                ):
                    raise AcceptanceError(
                        409,
                        "SOURCE_VERSION_STALE",
                        "Native source version must advance within its domain.",
                    )
                if (
                    previous_version is not None
                    and (previous_version["authority_generation"], previous_version["scope_epoch"])
                    == (scope["authority_generation"], scope["scope_epoch"])
                    and mutation.ordering.source_version == previous_version["source_version"]
                ):
                    from search_platform.canonical_acceptance.native import noop

                    row = noop(
                        connection,
                        params,
                        mutation,
                        request_id,
                        claims.sub,
                        canonical,
                        normalized_hash,
                    )
                    return response_from_row(row, False)
            accepted_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            assert isinstance(accepted_at, datetime)
            params.update(
                item=mutation.entity.id,
                receipt=uuid4(),
                work=uuid4(),
                normalized_hash=normalized_hash,
                canonical=canonical,
                scope=scope["scope_id"],
                authority=scope["authority_generation"],
                epoch=scope["scope_epoch"],
                placement_epoch=placement["placement_epoch"],
                at=accepted_at,
                request=request_id,
                principal=claims.sub,
            )
            if isinstance(mutation, ItemCreate):
                if (
                    mutation.ordering.expected_head_revision != 0
                    or mutation.ordering.expected_domain_revision != 0
                ):
                    raise AcceptanceError(
                        409,
                        "REVISION_CONFLICT",
                        "Create requires zero head and domain revisions.",
                        details=revision_conflict_details(
                            mutation.ordering.expected_head_revision,
                            mutation.ordering.expected_domain_revision,
                            0,
                            0,
                        ),
                    )
                params.update(
                    incarnation=uuid4(),
                    head=1,
                    domain_revision=1,
                    metadata=json.dumps(
                        mutation.payload.model_dump(mode="json"), ensure_ascii=False
                    ),
                )
                inserted = connection.execute(
                    text("""INSERT INTO platform.canonical_item
                    (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,
                     domain_revision,metadata,scope_id,authority_generation,scope_epoch,created_at)
                    VALUES (:bucket,:tenant,:source,:item,:incarnation,:head,:domain_revision,
                      CAST(:metadata AS jsonb),:scope,:authority,:epoch,:at)
                    ON CONFLICT (placement_bucket,tenant_id,item_id) DO NOTHING RETURNING item_id"""),
                    params,
                ).scalar_one_or_none()
                if inserted is None:
                    retained = (
                        connection.execute(
                            text("""SELECT lifecycle,head_revision,domain_revision
                            FROM platform.canonical_item
                            WHERE tenant_id=:tenant AND source_id=:source AND item_id=:item"""),
                            params,
                        )
                        .mappings()
                        .one_or_none()
                    )
                    code = (
                        "ENTITY_TOMBSTONED"
                        if retained is not None and retained["lifecycle"] == "tombstoned"
                        else "REVISION_CONFLICT"
                    )
                    details: dict[str, str | int] = (
                        {}
                        if retained is None or code != "REVISION_CONFLICT"
                        else revision_conflict_details(
                            0,
                            0,
                            retained["head_revision"],
                            retained["domain_revision"],
                        )
                    )
                    raise AcceptanceError(
                        409, code, "Item identity is already retained.", details=details
                    )
            else:
                current = (
                    connection.execute(
                        text("""SELECT * FROM platform.lock_canonical_item(
                          :tenant,:source,:scope,:item)"""),
                        params,
                    )
                    .mappings()
                    .one_or_none()
                )
                if current is None:
                    raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Canonical item not found.")
                if current["authority_generation"] != scope["authority_generation"]:
                    raise AcceptanceError(
                        403, "AUTHORIZATION_FAILED", "Item authority generation is not current."
                    )
                if current["scope_epoch"] != scope["scope_epoch"]:
                    raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Item scope is not current.")
                if mutation.incarnation != current["incarnation"]:
                    raise AcceptanceError(
                        409, "INCARNATION_CONFLICT", "Item incarnation is not current."
                    )
                if (not native or mutation.operation in ("patch", "recreate")) and (
                    mutation.ordering.expected_head_revision != current["head_revision"]
                    or mutation.ordering.expected_domain_revision != current["domain_revision"]
                ):
                    raise AcceptanceError(
                        409,
                        "REVISION_CONFLICT",
                        "Mutation revision precondition did not match.",
                        details=revision_conflict_details(
                            mutation.ordering.expected_head_revision,
                            mutation.ordering.expected_domain_revision,
                            current["head_revision"],
                            current["domain_revision"],
                        ),
                    )
                if current["lifecycle"] == "tombstoned" and mutation.operation != "recreate":
                    raise AcceptanceError(
                        409, "ENTITY_TOMBSTONED", "Explicit recreate is required."
                    )
                if mutation.operation == "recreate" and current["lifecycle"] != "tombstoned":
                    raise AcceptanceError(
                        409, "REVISION_CONFLICT", "Recreate requires a tombstoned item."
                    )
                old_incarnation = UUID(str(current["incarnation"]))
                new_incarnation = uuid4() if mutation.operation == "recreate" else old_incarnation
                new_head = int(current["head_revision"]) + 1
                new_domain = int(current["domain_revision"])
                new_generation = int(current["incarnation_generation"])
                new_lifecycle = str(current["lifecycle"])
                deletion_floor = int(current["deletion_head_revision"])
                deleted_at: datetime | None = None
                if isinstance(mutation, ItemDelete):
                    metadata: dict[str, Any] = {}
                    new_lifecycle = "tombstoned"
                    deletion_floor = new_head
                    deleted_at = accepted_at
                elif isinstance(mutation, ItemSetVisibility):
                    metadata = dict(current["metadata"])
                    new_lifecycle = "active" if mutation.payload.active else "unpublished"
                    if new_lifecycle == current["lifecycle"]:
                        raise AcceptanceError(
                            409,
                            "REVISION_CONFLICT",
                            "Visibility already has the requested state.",
                            details=revision_conflict_details(
                                mutation.ordering.expected_head_revision,
                                mutation.ordering.expected_domain_revision,
                                current["head_revision"],
                                current["domain_revision"],
                            ),
                        )
                else:
                    new_domain += 1
                    if isinstance(mutation, ItemPatchMutation):
                        metadata = dict(current["metadata"])
                        metadata.update(
                            mutation.payload.model_dump(mode="json", exclude_unset=True)
                        )
                    else:
                        metadata = mutation.payload.model_dump(mode="json")
                    if mutation.operation == "recreate":
                        new_generation += 1
                        new_lifecycle = "unpublished"
                changed = connection.execute(
                    text("""SELECT platform.apply_canonical_item_mutation(
                      :operation,:bucket,:tenant,:source,:item,:old_incarnation,:incarnation,
                      :old_generation,:new_generation,:old_head,:head,:old_domain,:domain_revision,
                      :old_lifecycle,:new_lifecycle,CAST(:metadata AS jsonb),:deletion_floor,:deleted_at)"""),
                    {
                        **params,
                        "operation": mutation.operation,
                        "old_incarnation": old_incarnation,
                        "incarnation": new_incarnation,
                        "old_generation": current["incarnation_generation"],
                        "new_generation": new_generation,
                        "old_head": current["head_revision"],
                        "head": new_head,
                        "old_domain": current["domain_revision"],
                        "domain_revision": new_domain,
                        "old_lifecycle": current["lifecycle"],
                        "new_lifecycle": new_lifecycle,
                        "metadata": json.dumps(metadata, ensure_ascii=False),
                        "deletion_floor": deletion_floor,
                        "deleted_at": deleted_at,
                    },
                ).scalar_one()
                if not changed:
                    raise AcceptanceError(
                        409, "REVISION_CONFLICT", "Canonical item changed during mutation."
                    )
                params.update(
                    incarnation=new_incarnation,
                    head=new_head,
                    domain_revision=new_domain,
                    metadata=json.dumps(metadata, ensure_ascii=False),
                )
            from search_platform.catalog.service import validate_item
            from search_platform.contracts.acceptance import ItemMetadata

            stored_metadata = json.loads(params["metadata"])
            catalog = (
                None
                if mutation.operation == "delete"
                else ItemMetadata.model_validate(stored_metadata).catalog
            )
            if catalog_schema:
                validate_item(
                    connection, tenant.tenant_id, tenant.source_id, mutation.entity.id, catalog
                )
            elif catalog is not None:
                raise AcceptanceError(
                    409, "SCHEMA_UPGRADE_REQUIRED", "Rich catalog requires current migrations."
                )
            if checkpoint:
                checkpoint("canonical")
            row = (
                connection.execute(
                    text("""INSERT INTO platform.mutation_receipt
                (placement_bucket,tenant_id,source_id,receipt_id,event_id,normalized_hash,item_id,
                 incarnation,head_revision,domain_revision,scope_epoch,accepted_at,request_id,principal_id)
                VALUES (:bucket,:tenant,:source,:receipt,:event,:normalized_hash,:item,:incarnation,
                        :head,:domain_revision,:epoch,:at,:request,:principal) RETURNING *"""),
                    params,
                )
                .mappings()
                .one()
            )
            if checkpoint:
                checkpoint("receipt")
            connection.execute(
                text("""INSERT INTO platform.mutation_journal
                (placement_bucket,tenant_id,source_id,receipt_id,accepted_at,normalized_request,
                 normalized_hash,principal_id,request_id)
                VALUES (:bucket,:tenant,:source,:receipt,:at,CAST(:canonical AS jsonb),
                        :normalized_hash,:principal,:request)"""),
                params,
            )
            if checkpoint:
                checkpoint("journal")
            connection.execute(
                text("""INSERT INTO platform.outbox
                (placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,incarnation,
                 target_head_revision,placement_epoch,created_at)
                VALUES (:bucket,:tenant,:source,:work,:receipt,'item_projection_requested',:item,
                        :incarnation,:head,:placement_epoch,:at)"""),
                params,
            )
            connection.execute(
                text(
                    "UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+1 "
                    "WHERE tenant_id=:tenant AND scope_id=:scope"
                ),
                params,
            )
            if native:
                assert isinstance(mutation.ordering, NativeOrdering)
                connection.execute(
                    text("""INSERT INTO platform.native_item_version(tenant_id,source_id,item_id,domain,authority_generation,scope_epoch,source_version)
                  VALUES(:tenant,:source,:item,:domain,:authority,:epoch,:version) ON CONFLICT(tenant_id,source_id,item_id,domain)
                  DO UPDATE SET authority_generation=excluded.authority_generation,scope_epoch=excluded.scope_epoch,source_version=excluded.source_version"""),
                    {
                        **params,
                        "domain": mutation.domain,
                        "version": mutation.ordering.source_version,
                    },
                )
            if checkpoint:
                checkpoint("before_commit")
            result = response_from_row(row, False)
    # Both result paths cross Engine.begin's successful COMMIT before returning.
    return result


def read_receipt(engine: Engine, claims: Claims, receipt_id: str) -> ReceiptResponse:
    with authenticated_transaction(engine, claims) as (connection, tenant):
        row = (
            connection.execute(
                text(
                    "SELECT r.*, o.state AS projection_state, o.projected_revision, o.projected_head_revision, "
                    "o.completed_at, o.last_error_code, c.head_revision AS current_head_revision, "
                    "c.lifecycle AS current_lifecycle FROM platform.mutation_receipt r "
                    "JOIN platform.outbox o ON o.placement_bucket=r.placement_bucket AND o.tenant_id=r.tenant_id "
                    "AND o.source_id=r.source_id AND o.receipt_id=r.receipt_id "
                    "JOIN platform.canonical_item c ON c.placement_bucket=r.placement_bucket "
                    "AND c.tenant_id=r.tenant_id AND c.item_id=r.item_id "
                    "WHERE r.tenant_id=:tenant AND r.source_id=:source AND r.receipt_id=CAST(:receipt AS uuid)"
                ),
                {"tenant": tenant.tenant_id, "source": tenant.source_id, "receipt": receipt_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Receipt not found.")
        progress = row["projection_state"]
        if progress == "completed":
            progress = (
                "superseded"
                if row["projected_head_revision"] > row["head_revision"]
                else "complete"
            )
        coverage = (
            connection.execute(
                text("""SELECT g.generation_id,
            (p.projection_revision >= :revision AND p.incarnation=:incarnation) AS covered,
            (:current_head = :receipt_head AND :current_lifecycle = 'active'
              AND v.projection_revision >= :revision AND v.incarnation=:incarnation
              AND v.materialization_hash=p.materialization_hash) AS visible,
            v.visible_at
            FROM platform.search_generation g LEFT JOIN platform.index_progress p
              ON p.placement_bucket=g.placement_bucket AND p.tenant_id=g.tenant_id
              AND p.generation_id=g.generation_id AND p.item_id=:item
            LEFT JOIN platform.visibility_progress v
              ON v.placement_bucket=g.placement_bucket AND v.tenant_id=g.tenant_id
              AND v.generation_id=g.generation_id AND v.item_id=:item
            WHERE g.tenant_id=:tenant AND g.state IN ('building','active') ORDER BY g.generation_id"""),
                {
                    "tenant": tenant.tenant_id,
                    "item": row["item_id"],
                    "revision": row["projected_revision"],
                    "incarnation": row["incarnation"],
                    "current_head": row["current_head_revision"],
                    "receipt_head": row["head_revision"],
                    "current_lifecycle": row["current_lifecycle"],
                },
            )
            .mappings()
            .all()
        )
        required = [str(entry["generation_id"]) for entry in coverage]
        completed = [str(entry["generation_id"]) for entry in coverage if entry["covered"]]
        visible = [entry for entry in coverage if entry["visible"]]
        status = "pending"
        visible_at = None
        if required and required == completed:
            status = "indexed"
        if required and len(visible) == len(required):
            status = "visible"
            visible_at = max(entry["visible_at"] for entry in visible)
        result = ReceiptResponse(
            indexing=IndexProgress(
                status=status,
                required_generations=required,
                completed_generations=completed,
                visible_at=visible_at,
            ),
            projection=ProjectionProgress.model_validate(
                {
                    "status": progress,
                    "revision": row["projected_revision"],
                    "completed_at": row["completed_at"],
                    "last_error_code": row["last_error_code"],
                }
            ),
            receipt_id=str(row["receipt_id"]),
            event_id=row["event_id"],
            source_id=row["source_id"],
            normalized_hash=row["normalized_hash"],
            result=ReceiptResult(
                head_revision=row["head_revision"],
                domain_revision=row["domain_revision"],
                incarnation=str(row["incarnation"]),
            ),
        )
    return result
