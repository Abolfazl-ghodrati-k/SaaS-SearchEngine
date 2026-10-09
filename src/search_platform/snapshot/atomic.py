"""One canonical commit publishes a complete, bounded replacement scope."""

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.snapshot.apply import ApplyClaim, _apply_item, _record_change
from search_platform.snapshot.service import _scope
from search_platform.tenancy.authentication import Claims, authenticated_transaction

LIMIT = 1000


def publish(
    engine: Engine,
    claims: Claims,
    snapshot_id: str,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "snapshot": snapshot_id,
        }
        # Match ordinary mutation's scope-first locking order. Never lock a
        # snapshot then wait for a scope held by a competing canonical writer.
        snapshot = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE
          tenant_id=:tenant AND source_id=:source AND snapshot_id=:snapshot"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if snapshot is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot not found.")
        scope = _scope(connection, context.tenant_id, context.source_id, snapshot["scope_id"])
        previous = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot_publication
          WHERE tenant_id=:tenant AND source_id=:source AND snapshot_id=:snapshot"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if previous is not None:
            return {**dict(previous), "duplicate": True}
        if snapshot["status"] != "ready":
            raise AcceptanceError(
                409, "SNAPSHOT_NOT_READY", "A complete validated manifest is required."
            )
        if (scope["authority_generation"], scope["scope_epoch"], scope["mutation_revision"]) != (
            snapshot["authority_generation"],
            snapshot["scope_epoch"],
            snapshot["expected_mutation_revision"],
        ):
            raise AcceptanceError(
                409, "SNAPSHOT_FENCE_CONFLICT", "Snapshot canonical boundary is stale."
            )
        if connection.execute(
            text("""SELECT 1 FROM platform.snapshot_apply WHERE tenant_id=:tenant
          AND source_id=:source AND scope_id=:scope AND status IN ('pending','applying','retry_wait') LIMIT 1"""),
            {**params, "scope": scope["scope_id"]},
        ).scalar_one_or_none():
            raise AcceptanceError(
                409,
                "SNAPSHOT_APPLY_CONFLICT",
                "Scope has legacy batch apply history; use a fresh fenced snapshot after it completes.",
            )
        params.update(bucket=snapshot["placement_bucket"], scope=scope["scope_id"])
        distinct_count = connection.execute(
            text("""SELECT count(*) FROM (
          SELECT item_id FROM platform.canonical_item WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope
          UNION SELECT item_id FROM platform.snapshot_item WHERE tenant_id=:tenant AND source_id=:source AND snapshot_id=:snapshot
          LIMIT :limit) admitted"""),
            {**params, "limit": LIMIT + 1},
        ).scalar_one()
        if distinct_count > LIMIT:
            raise AcceptanceError(
                413,
                "SNAPSHOT_SCOPE_LIMIT",
                "Atomic replacement admits at most 1000 distinct old or new identities.",
            )
        epoch = int(scope["scope_epoch"]) + 1
        placement_epoch = connection.execute(
            text("SELECT placement_epoch FROM platform.tenant WHERE tenant_id=:tenant"), params
        ).scalar_one()
        claim = ApplyClaim(
            snapshot["placement_bucket"],
            context.tenant_id,
            context.source_id,
            snapshot_id,
            "atomic-publication",
            uuid4(),
            1,
        )
        rows = (
            connection.execute(
                text("""SELECT s.item_id,s.payload,c.incarnation,c.incarnation_generation,
          c.head_revision,c.domain_revision,c.lifecycle,c.metadata,c.deletion_head_revision
          FROM platform.snapshot_item s LEFT JOIN platform.canonical_item c
          ON c.placement_bucket=s.placement_bucket AND c.tenant_id=s.tenant_id
          AND c.source_id=s.source_id AND c.scope_id=:scope AND c.item_id=s.item_id
          WHERE s.tenant_id=:tenant AND s.source_id=:source AND s.snapshot_id=:snapshot
          ORDER BY s.item_id COLLATE "C"
          """),
                params,
            )
            .mappings()
            .all()
        )
        removed = (
            connection.execute(
                text("""SELECT c.*,NULL::jsonb AS payload FROM platform.canonical_item c
          WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.scope_id=:scope AND NOT EXISTS
          (SELECT FROM platform.snapshot_item s WHERE s.tenant_id=:tenant AND s.source_id=:source
           AND s.snapshot_id=:snapshot AND s.item_id=c.item_id) ORDER BY c.item_id COLLATE "C"
          """),
                params,
            )
            .mappings()
            .all()
        )
        changed = 0
        from search_platform.catalog.service import validate_item
        from search_platform.contracts.acceptance import ItemMetadata

        for row in rows:
            validate_item(
                connection,
                context.tenant_id,
                context.source_id,
                row["item_id"],
                ItemMetadata.model_validate(row["payload"]).catalog,
            )
            changed += (
                _apply_item(connection, claim, scope, placement_epoch, row, epoch) != "unchanged"
            )
        for row in removed:
            validate_item(connection, context.tenant_id, context.source_id, row["item_id"], None)
            changed += (
                _apply_item(connection, claim, scope, placement_epoch, row, epoch, True)
                != "unchanged"
            )
        # New and recreated identities are unpublished by ordinary snapshot apply.
        # Publication in this transaction gives them explicit lifecycle authority.
        for original in rows:
            current = (
                connection.execute(
                    text("""SELECT * FROM platform.canonical_item WHERE
              tenant_id=:tenant AND source_id=:source AND item_id=:item"""),
                    {**params, "item": original["item_id"]},
                )
                .mappings()
                .one()
            )
            if current["lifecycle"] == "active":
                continue
            p = {
                **params,
                "item": current["item_id"],
                "inc": current["incarnation"],
                "gen": current["incarnation_generation"],
                "old_head": current["head_revision"],
                "head": current["head_revision"] + 1,
                "domain": current["domain_revision"],
                "metadata": json.dumps(current["metadata"]),
                "floor": current["deletion_head_revision"],
            }
            success = connection.execute(
                text("""SELECT platform.apply_canonical_item_mutation(
              'set_visibility',:bucket,:tenant,:source,:item,:inc,:inc,:gen,:gen,:old_head,:head,
              :domain,:domain,'unpublished','active',CAST(:metadata AS jsonb),:floor,NULL)"""),
                p,
            ).scalar_one()
            if not success:
                raise AcceptanceError(
                    409, "REVISION_CONFLICT", "Snapshot publication changed concurrently."
                )
            # Distinct durable identities for content and lifecycle effects.
            visibility_claim = ApplyClaim(
                claim.placement_bucket,
                claim.tenant_id,
                claim.source_id,
                snapshot_id + ":publication",
                claim.worker_id,
                claim.lease_token,
                1,
            )
            _record_change(
                connection,
                visibility_claim,
                scope,
                placement_epoch,
                "set_visibility",
                current["item_id"],
                current["incarnation"],
                p["head"],
                p["domain"],
                dict(current["metadata"]),
            )
            changed += 1
        committed = connection.execute(
            text("SELECT platform.commit_snapshot_scope(:tenant,:source,:snapshot,:changed)"),
            {**params, "changed": changed},
        ).scalar_one()
        if not committed:
            raise AcceptanceError(
                409, "SNAPSHOT_FENCE_CONFLICT", "Snapshot scope authority changed."
            )
        result = (
            connection.execute(
                text("""INSERT INTO platform.snapshot_publication
          (placement_bucket,tenant_id,source_id,snapshot_id,scope_id,old_epoch,new_epoch,changed_count,published_count)
          VALUES(:bucket,:tenant,:source,:snapshot,:scope,:old,:new,:changed,:published) RETURNING *"""),
                {
                    **params,
                    "old": epoch - 1,
                    "new": epoch,
                    "changed": changed,
                    "published": len(rows),
                },
            )
            .mappings()
            .one()
        )
        if checkpoint:
            checkpoint("before_authority_commit")
    if checkpoint:
        checkpoint("after_authority_commit")
    return {**dict(result), "duplicate": False}
