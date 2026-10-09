"""Durable snapshot apply jobs and bounded canonical synchronization batches."""

import hashlib
import json
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterator
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.snapshot_apply import SnapshotApplyStatus
from search_platform.snapshot.observability import record_completed
from search_platform.tenancy.authentication import Claims, authenticated_transaction


class ApplyLeaseLost(Exception):
    """The batch may not commit because its durable lease is no longer active."""


@dataclass(frozen=True)
class ApplyClaim:
    placement_bucket: int
    tenant_id: str
    source_id: str
    snapshot_id: str
    worker_id: str
    lease_token: UUID
    attempts: int

    def params(self) -> dict[str, Any]:
        return {
            "bucket": self.placement_bucket,
            "tenant": self.tenant_id,
            "source": self.source_id,
            "snapshot": self.snapshot_id,
            "worker": self.worker_id,
            "token": self.lease_token,
        }


def _status(row: RowMapping, duplicate: bool = False) -> SnapshotApplyStatus:
    fields = SnapshotApplyStatus.model_fields.keys() - {"duplicate"}
    return SnapshotApplyStatus(**{key: row[key] for key in fields}, duplicate=duplicate)


def request_apply(engine: Engine, claims: Claims, snapshot_id: str) -> SnapshotApplyStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        snapshot = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot WHERE tenant_id=:tenant
                AND source_id=:source AND snapshot_id=:snapshot FOR UPDATE"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if snapshot is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot not found.")
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot_apply WHERE tenant_id=:tenant
                AND source_id=:source AND snapshot_id=:snapshot FOR UPDATE"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            return _status(existing, True)
        if snapshot["status"] != "ready":
            raise AcceptanceError(
                409, "SNAPSHOT_NOT_READY", "Only a READY snapshot may be applied."
            )
        if connection.execute(
            text("""SELECT 1 FROM platform.snapshot_item WHERE tenant_id=:tenant AND source_id=:source AND snapshot_id=:snapshot AND payload->'catalog' IS NOT NULL
          UNION ALL SELECT 1 FROM platform.canonical_item WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope AND metadata->'catalog' IS NOT NULL LIMIT 1"""),
            {
                "tenant": context.tenant_id,
                "source": context.source_id,
                "snapshot": snapshot_id,
                "scope": snapshot["scope_id"],
            },
        ).scalar_one_or_none():
            raise AcceptanceError(
                409,
                "ATOMIC_PUBLICATION_REQUIRED",
                "Rich snapshot scopes require the atomic publication endpoint.",
            )
        scope = (
            connection.execute(
                text("""SELECT * FROM platform.ownership_scope WHERE tenant_id=:tenant
                AND source_id=:source AND scope_id=:scope FOR UPDATE"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "scope": snapshot["scope_id"],
                },
            )
            .mappings()
            .one_or_none()
        )
        if scope is None or not scope["lifecycle_allowed"]:
            raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Snapshot authority required.")
        reason = None
        if snapshot["authority_generation"] != scope["authority_generation"]:
            reason = "authority_generation_changed"
        elif snapshot["scope_epoch"] != scope["scope_epoch"]:
            reason = "scope_epoch_changed"
        elif snapshot["expected_mutation_revision"] != scope["mutation_revision"]:
            reason = "mutation_revision_changed"
        newer = connection.execute(
            text("""SELECT 1 FROM platform.snapshot s JOIN platform.snapshot_apply a
            USING (placement_bucket,tenant_id,source_id,snapshot_id)
            WHERE s.tenant_id=:tenant AND s.source_id=:source AND s.scope_id=:scope
              AND s.completed_at>:completed LIMIT 1"""),
            {
                "tenant": context.tenant_id,
                "source": context.source_id,
                "scope": snapshot["scope_id"],
                "completed": snapshot["completed_at"],
            },
        ).scalar_one_or_none()
        terminal = reason is not None or newer is not None
        if not terminal:
            connection.execute(
                text("""UPDATE platform.snapshot_apply SET status='superseded',
                failure_reason='newer_snapshot_requested',completed_at=clock_timestamp(),
                updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
                WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope
                  AND snapshot_id<>:snapshot AND status IN ('pending','applying','retry_wait')"""),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "scope": snapshot["scope_id"],
                    "snapshot": snapshot_id,
                },
            )
        row = (
            connection.execute(
                text("""INSERT INTO platform.snapshot_apply
                (placement_bucket,tenant_id,source_id,snapshot_id,scope_id,authority_generation,
                 scope_epoch,expected_mutation_revision,current_mutation_revision,manifest_hash,
                 status,failure_reason,completed_at)
                VALUES (:placement_bucket,:tenant_id,:source_id,:snapshot_id,:scope_id,
                 :authority_generation,:scope_epoch,:expected_mutation_revision,
                 :current_mutation_revision,:manifest_hash,:status,:reason,:completed)
                RETURNING *"""),
                {
                    **dict(snapshot),
                    "current_mutation_revision": scope["mutation_revision"],
                    "status": "superseded" if terminal else "pending",
                    "reason": reason
                    if reason is not None
                    else ("newer_snapshot_requested" if newer is not None else None),
                    "completed": datetime.now().astimezone() if terminal else None,
                },
            )
            .mappings()
            .one()
        )
        return _status(row)


def read_apply(engine: Engine, claims: Claims, snapshot_id: str) -> SnapshotApplyStatus:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text("""SELECT * FROM platform.snapshot_apply WHERE tenant_id=:tenant
                AND source_id=:source AND snapshot_id=:snapshot"""),
                {"tenant": context.tenant_id, "source": context.source_id, "snapshot": snapshot_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Snapshot apply not found.")
        return _status(row)


@contextmanager
def _worker_transaction(
    engine: Engine, tenant: str, source: str | None = None
) -> Iterator[Connection]:
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.tenant_id',:tenant,true)"), {"tenant": tenant}
        )
        if source is not None:
            connection.execute(
                text("SELECT set_config('app.source_id',:source,true)"), {"source": source}
            )
        yield connection


def claim_apply(
    engine: Engine, tenant: str, worker_id: str, lease_seconds: int = 30
) -> ApplyClaim | None:
    if not worker_id or len(worker_id) > 128 or not 1 <= lease_seconds <= 300:
        raise ValueError("Invalid claim parameters")
    token = uuid4()
    with _worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
                SELECT placement_bucket,tenant_id,source_id,snapshot_id
                FROM platform.snapshot_apply WHERE tenant_id=:tenant AND
                 ((status IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp())
                  OR (status='applying' AND lease_until<=clock_timestamp()))
                ORDER BY next_attempt_at,requested_at,snapshot_id FOR UPDATE SKIP LOCKED LIMIT 1)
                UPDATE platform.snapshot_apply a SET status='applying',worker_id=:worker,
                  lease_token=:token,lease_until=clock_timestamp()+:lease*interval '1 second',
                  attempts=a.attempts+1,started_at=COALESCE(a.started_at,clock_timestamp()),
                  updated_at=clock_timestamp()
                FROM candidate c WHERE a.placement_bucket=c.placement_bucket
                  AND a.tenant_id=c.tenant_id AND a.source_id=c.source_id
                  AND a.snapshot_id=c.snapshot_id RETURNING a.*"""),
                {"tenant": tenant, "worker": worker_id, "token": token, "lease": lease_seconds},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return ApplyClaim(
        row["placement_bucket"],
        row["tenant_id"],
        row["source_id"],
        row["snapshot_id"],
        row["worker_id"],
        row["lease_token"],
        row["attempts"],
    )


ACTIVE = """placement_bucket=:bucket AND tenant_id=:tenant AND source_id=:source
AND snapshot_id=:snapshot AND status='applying' AND worker_id=:worker
AND lease_token=:token AND lease_until>clock_timestamp()"""


def _stable(kind: str, claim: ApplyClaim, item: str) -> UUID:
    return uuid5(
        NAMESPACE_URL,
        f"snapshot-apply:{kind}:{claim.tenant_id}:{claim.source_id}:{claim.snapshot_id}:{item}",
    )


def _record_change(
    connection: Connection,
    claim: ApplyClaim,
    scope: RowMapping,
    placement_epoch: int,
    operation: str,
    item: str,
    incarnation: UUID,
    head: int,
    domain: int,
    payload: dict[str, Any],
) -> None:
    evidence = {
        "operation": operation,
        "snapshot_id": claim.snapshot_id,
        "item_id": item,
        "payload": payload,
        "authority_generation": scope["authority_generation"],
        "scope_epoch": scope["scope_epoch"],
    }
    canonical = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    normalized_hash = "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
    receipt = _stable("receipt", claim, item)
    params = {
        **claim.params(),
        "scope": scope["scope_id"],
        "epoch": scope["scope_epoch"],
        "item": item,
        "incarnation": incarnation,
        "head": head,
        "domain": domain,
        "receipt": receipt,
        "work": _stable("work", claim, item),
        "event": "sa-" + hashlib.sha256(f"{claim.snapshot_id}:{item}".encode()).hexdigest(),
        "hash": normalized_hash,
        "canonical": canonical,
        "at": datetime.now().astimezone(),
        "placement_epoch": placement_epoch,
    }
    connection.execute(
        text("""INSERT INTO platform.mutation_receipt
      (placement_bucket,tenant_id,source_id,receipt_id,event_id,normalized_hash,item_id,
       incarnation,head_revision,domain_revision,scope_epoch,accepted_at,request_id,principal_id)
      VALUES (:bucket,:tenant,:source,:receipt,:event,:hash,:item,:incarnation,:head,:domain,
       :epoch,:at,:snapshot,'snapshot-applier')"""),
        params,
    )
    connection.execute(
        text("""INSERT INTO platform.mutation_journal
      (placement_bucket,tenant_id,source_id,receipt_id,accepted_at,normalized_request,
       normalized_hash,principal_id,request_id)
      VALUES (:bucket,:tenant,:source,:receipt,:at,CAST(:canonical AS jsonb),:hash,
       'snapshot-applier',:snapshot)"""),
        params,
    )
    connection.execute(
        text("""INSERT INTO platform.outbox
      (placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,incarnation,
       target_head_revision,placement_epoch,created_at)
      VALUES (:bucket,:tenant,:source,:work,:receipt,'item_projection_requested',:item,
       :incarnation,:head,:placement_epoch,:at)"""),
        params,
    )


def _apply_item(
    connection: Connection,
    claim: ApplyClaim,
    scope: RowMapping,
    placement_epoch: int,
    row: RowMapping,
    target_scope_epoch: int,
    delete: bool = False,
) -> str:
    item = str(row["item_id"])
    current_incarnation = row["incarnation"]
    now = datetime.now().astimezone()
    if current_incarnation is None:
        incarnation = _stable("incarnation", claim, item)
        connection.execute(
            text("""INSERT INTO platform.canonical_item
          (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,
           lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at)
          VALUES (:bucket,:tenant,:source,:item,:incarnation,1,1,'unpublished',CAST(:metadata AS jsonb),
           :scope,:authority,:epoch,:at)"""),
            {
                **claim.params(),
                "item": item,
                "incarnation": incarnation,
                "metadata": json.dumps(row["payload"], ensure_ascii=False),
                "scope": scope["scope_id"],
                "authority": scope["authority_generation"],
                "epoch": target_scope_epoch,
                "at": now,
            },
        )
        _record_change(
            connection,
            claim,
            scope,
            placement_epoch,
            "create",
            item,
            incarnation,
            1,
            1,
            dict(row["payload"]),
        )
        return "created"
    old_lifecycle = str(row["lifecycle"])
    if delete and old_lifecycle == "tombstoned":
        _advance_item_scope_epoch(connection, claim, item, target_scope_epoch)
        return "unchanged"
    if not delete and old_lifecycle != "tombstoned" and row["metadata"] == row["payload"]:
        _advance_item_scope_epoch(connection, claim, item, target_scope_epoch)
        return "unchanged"
    old_head, old_domain = int(row["head_revision"]), int(row["domain_revision"])
    old_generation = int(row["incarnation_generation"])
    if delete:
        operation, lifecycle, metadata = "delete", "tombstoned", {}
        incarnation, generation = current_incarnation, old_generation
        domain, deletion_floor, deleted_at = old_domain, old_head + 1, now
    elif old_lifecycle == "tombstoned":
        operation, lifecycle, metadata = "recreate", "unpublished", dict(row["payload"])
        incarnation, generation = _stable("incarnation", claim, item), old_generation + 1
        domain, deletion_floor, deleted_at = old_domain + 1, old_head, None
    else:
        operation, lifecycle, metadata = "replace", old_lifecycle, dict(row["payload"])
        incarnation, generation = current_incarnation, old_generation
        domain, deletion_floor, deleted_at = (
            old_domain + 1,
            int(row["deletion_head_revision"]),
            None,
        )
    changed = connection.execute(
        text("""SELECT platform.apply_canonical_item_mutation(
      :operation,:bucket,:tenant,:source,:item,:old_incarnation,:incarnation,
      :old_generation,:generation,:old_head,:head,:old_domain,:domain,:old_lifecycle,
      :lifecycle,CAST(:metadata AS jsonb),:deletion_floor,:deleted_at)"""),
        {
            **claim.params(),
            "operation": operation,
            "item": item,
            "old_incarnation": current_incarnation,
            "incarnation": incarnation,
            "old_generation": old_generation,
            "generation": generation,
            "old_head": old_head,
            "head": old_head + 1,
            "old_domain": old_domain,
            "domain": domain,
            "old_lifecycle": old_lifecycle,
            "lifecycle": lifecycle,
            "metadata": json.dumps(metadata, ensure_ascii=False),
            "deletion_floor": deletion_floor,
            "deleted_at": deleted_at,
        },
    ).scalar_one()
    if not changed:
        raise ApplyLeaseLost()
    _advance_item_scope_epoch(connection, claim, item, target_scope_epoch)
    _record_change(
        connection,
        claim,
        scope,
        placement_epoch,
        operation,
        item,
        incarnation,
        old_head + 1,
        domain,
        metadata,
    )
    return {"replace": "updated", "delete": "deleted", "recreate": "recreated"}[operation]


def _advance_item_scope_epoch(
    connection: Connection, claim: ApplyClaim, item_id: str, target_scope_epoch: int
) -> None:
    updated = connection.execute(
        text("SELECT platform.advance_snapshot_item_epoch(:tenant,:source,:snapshot,:item,:epoch)"),
        {**claim.params(), "item": item_id, "epoch": target_scope_epoch},
    ).scalar_one()
    if not updated:
        raise ApplyLeaseLost()


def process_batch(
    engine: Engine, claim: ApplyClaim, *, checkpoint: Callable[[str], None] | None = None
) -> str:
    params = claim.params()
    with _worker_transaction(engine, claim.tenant_id, claim.source_id) as connection:
        job = (
            connection.execute(
                text("SELECT * FROM platform.snapshot_apply WHERE " + ACTIVE + " FOR UPDATE"),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise ApplyLeaseLost()
        scope = (
            connection.execute(
                text("""SELECT * FROM platform.ownership_scope WHERE tenant_id=:tenant
          AND source_id=:source AND scope_id=:scope FOR UPDATE"""),
                {**params, "scope": job["scope_id"]},
            )
            .mappings()
            .one_or_none()
        )
        fence_reason = None
        if scope is None or scope["authority_generation"] != job["authority_generation"]:
            fence_reason = "authority_generation_changed"
        elif scope["scope_epoch"] != job["scope_epoch"]:
            fence_reason = "scope_epoch_changed"
        elif scope["mutation_revision"] != job["current_mutation_revision"]:
            fence_reason = "mutation_revision_changed"
        if fence_reason is not None:
            connection.execute(
                text(
                    """UPDATE platform.snapshot_apply SET status='superseded',
              failure_reason=:reason,completed_at=clock_timestamp(),updated_at=clock_timestamp(),
              worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
                    + ACTIVE
                ),
                {**params, "reason": fence_reason},
            )
            return "superseded"
        assert scope is not None
        placement_epoch = int(
            connection.execute(
                text("SELECT placement_epoch FROM platform.tenant WHERE tenant_id=:tenant"), params
            ).scalar_one()
        )
        phase, cursor, limit = str(job["phase"]), str(job["cursor_item_id"]), int(job["batch_size"])
        if phase == "items":
            rows = (
                connection.execute(
                    text("""SELECT s.item_id,s.payload,c.incarnation,c.incarnation_generation,
              c.head_revision,c.domain_revision,c.lifecycle,c.metadata,c.deletion_head_revision
              FROM platform.snapshot_item s LEFT JOIN platform.canonical_item c
                ON c.placement_bucket=s.placement_bucket AND c.tenant_id=s.tenant_id
                AND c.source_id=s.source_id AND c.scope_id=:scope AND c.item_id=s.item_id
              WHERE s.placement_bucket=:bucket AND s.tenant_id=:tenant AND s.source_id=:source
                AND s.snapshot_id=:snapshot AND s.item_id>:cursor
              ORDER BY s.item_id LIMIT :limit"""),
                    {**params, "scope": job["scope_id"], "cursor": cursor, "limit": limit},
                )
                .mappings()
                .all()
            )
        else:
            rows = (
                connection.execute(
                    text("""SELECT c.item_id,NULL::jsonb AS payload,c.incarnation,
              c.incarnation_generation,c.head_revision,c.domain_revision,c.lifecycle,c.metadata,
              c.deletion_head_revision FROM platform.canonical_item c
              WHERE c.placement_bucket=:bucket AND c.tenant_id=:tenant AND c.source_id=:source
                AND c.scope_id=:scope AND c.item_id>:cursor
                AND NOT EXISTS (SELECT 1 FROM platform.snapshot_item s WHERE
                  s.placement_bucket=:bucket AND s.tenant_id=:tenant AND s.source_id=:source
                  AND s.snapshot_id=:snapshot AND s.item_id=c.item_id)
              ORDER BY c.item_id LIMIT :limit"""),
                    {**params, "scope": job["scope_id"], "cursor": cursor, "limit": limit},
                )
                .mappings()
                .all()
            )
        counts = {"created": 0, "updated": 0, "unchanged": 0, "deleted": 0, "recreated": 0}
        target_scope_epoch = int(job["scope_epoch"]) + 1
        for row in rows:
            counts[
                _apply_item(
                    connection,
                    claim,
                    scope,
                    placement_epoch,
                    row,
                    target_scope_epoch,
                    phase == "deletes",
                )
            ] += 1
        if checkpoint:
            checkpoint("mutations")
        changed = sum(counts[key] for key in ("created", "updated", "deleted", "recreated"))
        if changed:
            connection.execute(
                text(
                    "UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+:count WHERE tenant_id=:tenant AND scope_id=:scope"
                ),
                {**params, "scope": job["scope_id"], "count": changed},
            )
        if rows:
            next_phase, next_cursor, status, completed = phase, rows[-1]["item_id"], "pending", None
        elif phase == "items":
            next_phase, next_cursor, status, completed = "deletes", "", "pending", None
        else:
            next_phase, next_cursor, status, completed = (
                "done",
                cursor,
                "applied",
                datetime.now().astimezone(),
            )
            advanced = connection.execute(
                text("""UPDATE platform.ownership_scope SET scope_epoch=scope_epoch+1
                WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope
                  AND scope_epoch=:epoch AND mutation_revision=:revision RETURNING scope_epoch"""),
                {
                    **params,
                    "scope": job["scope_id"],
                    "epoch": job["scope_epoch"],
                    "revision": int(job["current_mutation_revision"]) + changed,
                },
            ).scalar_one_or_none()
            if advanced is None:
                raise ApplyLeaseLost()
        updated = connection.execute(
            text(
                """UPDATE platform.snapshot_apply SET status=:status,
          phase=:phase,cursor_item_id=:cursor,created_count=created_count+:created,
          updated_count=updated_count+:updated,unchanged_count=unchanged_count+:unchanged,
          deleted_count=deleted_count+:deleted,recreated_count=recreated_count+:recreated,
          current_mutation_revision=current_mutation_revision+:changed,
          batches_completed=batches_completed+1,updated_at=clock_timestamp(),completed_at=:completed,
          worker_id=NULL,lease_token=NULL,lease_until=NULL WHERE """
                + ACTIVE
                + " RETURNING status"
            ),
            {
                **params,
                **counts,
                "status": status,
                "phase": next_phase,
                "cursor": next_cursor,
                "completed": completed,
                "changed": changed,
            },
        ).scalar_one_or_none()
        if updated is None:
            raise ApplyLeaseLost()
        if checkpoint:
            checkpoint("before_commit")
    result = str(updated)
    record_completed(result)
    return result


def retry_apply(
    engine: Engine, claim: ApplyClaim, code: str, base: int = 2, maximum: int = 60
) -> bool:
    delay = min(maximum, base * (2 ** min(claim.attempts - 1, 16)))
    with _worker_transaction(engine, claim.tenant_id, claim.source_id) as connection:
        value = connection.execute(
            text(
                """UPDATE platform.snapshot_apply SET status='retry_wait',
          next_attempt_at=clock_timestamp()+:delay*interval '1 second',last_error_code=:code,
          updated_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL
          WHERE """
                + ACTIVE
                + " RETURNING 1"
            ),
            {**claim.params(), "delay": delay, "code": code[:64]},
        ).scalar_one_or_none()
    return value is not None
