"""PostgreSQL claims and fenced item materialization with canonical catalog proofs."""

import hashlib
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.acceptance import ItemMetadata


class LeaseLost(Exception):
    """This attempt has no authority to change durable progress."""


class ProjectionFailure(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Claim:
    tenant_id: str
    placement_bucket: int
    work_id: UUID
    worker_id: str
    lease_token: UUID
    item_id: str
    incarnation: UUID
    target_head_revision: int
    placement_epoch: int
    attempts: int
    receipt_id: UUID | None = None

    def parameters(self) -> dict[str, Any]:
        return {
            "tenant": self.tenant_id,
            "bucket": self.placement_bucket,
            "work": self.work_id,
            "worker": self.worker_id,
            "token": self.lease_token,
            "item": self.item_id,
        }


@dataclass(frozen=True)
class Snapshot:
    incarnation: UUID
    head_revision: int
    domain_revision: int
    lifecycle: str
    title: str | None
    placement_epoch: int
    catalog: dict[str, Any] | None = None

    def document(self, claim: Claim) -> dict[str, Any]:
        # Internal canonical materialization, not an OpenSearch mapping/document.
        metadata = {} if self.lifecycle == "tombstoned" else {"title": self.title}
        document = {
            "schema_version": "item-title-v1",
            "tenant_id": claim.tenant_id,
            "item_id": claim.item_id,
            "incarnation": str(self.incarnation),
            "lifecycle": self.lifecycle,
            "metadata": metadata,
        }
        if self.catalog:
            document["catalog"] = self.catalog
        return document


@contextmanager
def worker_transaction(engine: Engine, tenant: str) -> Iterator[Connection]:
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": tenant}
        )
        yield connection


def tenants_after(engine: Engine, cursor: str) -> list[str]:
    # Only placement metadata is globally enumerable by this internal worker role.
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT tenant_id FROM platform.tenant "
                    "WHERE tenant_id > :cursor ORDER BY tenant_id LIMIT 32"
                ),
                {"cursor": cursor},
            ).scalars()
        )


def record_transition(
    connection: Connection, claim: Claim, state: str, reason: str, revision: int | None = None
) -> None:
    connection.execute(
        text("""INSERT INTO platform.projection_transition
        (placement_bucket,tenant_id,work_id,attempt,state,actor,reason,happened_at,projection_revision)
        VALUES (:bucket,:tenant,:work,:attempt,:state,:worker,:reason,clock_timestamp(),:revision)"""),
        {
            **claim.parameters(),
            "attempt": claim.attempts,
            "state": state,
            "reason": reason,
            "revision": revision,
        },
    )


def claim_work(
    engine: Engine,
    tenant: str,
    worker_id: str,
    lease_seconds: int = 30,
    *,
    work_id: UUID | None = None,
) -> Claim | None:
    if not 1 <= lease_seconds <= 300 or not worker_id or len(worker_id) > 128:
        raise ValueError("Invalid claim parameters")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
            SELECT o.placement_bucket,o.tenant_id,o.work_id FROM platform.outbox o
            WHERE o.tenant_id=:tenant AND (CAST(:specific_work AS uuid) IS NULL OR o.work_id=:specific_work)
              AND o.placement_bucket=(SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:tenant)
              AND o.state IN ('pending','retry_wait','processing')
              AND ((o.state IN ('pending','retry_wait') AND o.next_attempt_at<=clock_timestamp())
                   OR (o.state='processing' AND o.lease_until<=clock_timestamp()))
            ORDER BY o.created_at,o.work_id LIMIT 1 FOR UPDATE OF o SKIP LOCKED
        ) UPDATE platform.outbox o SET state='processing', worker_id=:worker, lease_token=:token,
            lease_until=clock_timestamp() + :lease * interval '1 second', attempts=o.attempts+1
          FROM candidate c
          WHERE o.placement_bucket=c.placement_bucket AND o.tenant_id=c.tenant_id AND o.work_id=c.work_id
          RETURNING o.*"""),
                {
                    "tenant": tenant,
                    "worker": worker_id,
                    "token": uuid4(),
                    "lease": lease_seconds,
                    "specific_work": work_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        claim = Claim(
            tenant_id=row["tenant_id"],
            placement_bucket=row["placement_bucket"],
            work_id=row["work_id"],
            worker_id=row["worker_id"],
            lease_token=row["lease_token"],
            item_id=row["item_id"],
            incarnation=row["incarnation"],
            target_head_revision=row["target_head_revision"],
            placement_epoch=row["placement_epoch"],
            attempts=row["attempts"],
            receipt_id=row["receipt_id"],
        )
        record_transition(connection, claim, "processing", "lease_acquired")
    return claim


ACTIVE = """placement_bucket=:bucket AND tenant_id=:tenant AND work_id=:work
    AND state='processing' AND worker_id=:worker AND lease_token=:token AND lease_until>clock_timestamp()"""


def renew_claim(engine: Engine, claim: Claim, lease_seconds: int = 30) -> bool:
    if not 1 <= lease_seconds <= 300:
        raise ValueError("Invalid lease duration")
    with worker_transaction(engine, claim.tenant_id) as connection:
        row = connection.execute(
            text(
                "UPDATE platform.outbox SET lease_until=clock_timestamp() "
                "+ :lease * interval '1 second' WHERE " + ACTIVE + " RETURNING work_id"
            ),
            {**claim.parameters(), "lease": lease_seconds},
        ).scalar_one_or_none()
    return row is not None


def snapshot_from_row(row: RowMapping, connection: Connection | None = None) -> Snapshot:
    if row["lifecycle"] == "tombstoned":
        if row["metadata"] != {}:
            raise ProjectionFailure("INVALID_TOMBSTONE")
        title = None
    else:
        try:
            title = ItemMetadata.model_validate(row["metadata"]).title
        except ValidationError as exc:
            raise ProjectionFailure("INVALID_CANONICAL_METADATA") from exc
    from search_platform.catalog.projection import assemble

    catalog = (
        assemble(connection, row)
        if connection is not None and row["lifecycle"] != "tombstoned"
        else None
    )
    return Snapshot(
        incarnation=row["incarnation"],
        head_revision=row["head_revision"],
        domain_revision=row["domain_revision"],
        lifecycle=row["lifecycle"],
        title=title,
        placement_epoch=row["placement_epoch"],
        catalog=catalog,
    )


CANONICAL = """SELECT i.*, t.placement_epoch FROM platform.canonical_item i
    JOIN platform.tenant t ON t.tenant_id=i.tenant_id AND t.placement_bucket=i.placement_bucket
    WHERE i.placement_bucket=:bucket AND i.tenant_id=:tenant AND i.item_id=:item"""


def read_snapshot(engine: Engine, claim: Claim) -> Snapshot:
    with worker_transaction(
        engine.execution_options(isolation_level="REPEATABLE READ"), claim.tenant_id
    ) as connection:
        row = connection.execute(text(CANONICAL), claim.parameters()).mappings().one_or_none()
        if row is None:
            raise ProjectionFailure("CANONICAL_ITEM_MISSING")
        snapshot = snapshot_from_row(row, connection)
        if snapshot.placement_epoch != claim.placement_epoch:
            raise ProjectionFailure("PLACEMENT_FENCE_CONFLICT")
        if snapshot.incarnation != claim.incarnation:
            raise ProjectionFailure("INCARNATION_SUPERSEDED")
        if snapshot.head_revision < claim.target_head_revision:
            raise ProjectionFailure("CANONICAL_REVISION_CONFLICT")
    return snapshot


def complete_work(
    engine: Engine,
    claim: Claim,
    snapshot: Snapshot,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> int:
    document = json.dumps(
        snapshot.document(claim), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    content_hash = "sha256:" + hashlib.sha256(document.encode()).hexdigest()
    params = claim.parameters()
    with worker_transaction(engine, claim.tenant_id) as connection:
        from search_platform.indexing.store import enqueue, lock_tenant

        lock_tenant(connection, claim.tenant_id)
        active = connection.execute(
            text("SELECT work_id FROM platform.outbox WHERE " + ACTIVE + " FOR UPDATE"), params
        ).scalar_one_or_none()
        if active is None:
            raise LeaseLost()
        # The worker may update only the projection floor, never canonical content.
        # This privilege also permits a row lock that serializes future canonical updates.
        canonical = (
            connection.execute(text(CANONICAL + " FOR UPDATE OF i"), params)
            .mappings()
            .one_or_none()
        )
        if canonical is None or snapshot_from_row(canonical, connection) != snapshot:
            raise ProjectionFailure("DEPENDENCIES_CHANGED")
        if (
            snapshot.placement_epoch != claim.placement_epoch
            or snapshot.incarnation != claim.incarnation
            or snapshot.head_revision < claim.target_head_revision
        ):
            raise ProjectionFailure("CANONICAL_REVISION_CONFLICT")
        existing = (
            connection.execute(
                text(
                    "SELECT * FROM platform.item_materialization WHERE "
                    "placement_bucket=:bucket AND tenant_id=:tenant AND item_id=:item FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None and existing["source_head_revision"] > snapshot.head_revision:
            raise ProjectionFailure("CANONICAL_REVISION_REGRESSION")
        if (
            existing is not None
            and existing["source_head_revision"] == snapshot.head_revision
            and existing["content_hash"] == content_hash
        ):
            if (
                existing["incarnation"] != snapshot.incarnation
                or existing["content_hash"] != content_hash
                or existing["source_domain_revision"] != snapshot.domain_revision
                or existing["placement_epoch"] != snapshot.placement_epoch
            ):
                raise ProjectionFailure("CANONICAL_REVISION_CONFLICT")
            revision = int(existing["projection_revision"])
        else:
            floor = int(canonical["projection_revision"])
            if existing is not None and int(existing["projection_revision"]) > floor:
                raise ProjectionFailure("PROJECTION_FLOOR_CONFLICT")
            revision = floor + 1
            params.update(
                revision=revision,
                head=snapshot.head_revision,
                domain=snapshot.domain_revision,
                incarnation=snapshot.incarnation,
                epoch=snapshot.placement_epoch,
                document=document,
                content_hash=content_hash,
                dependencies=json.dumps(
                    {
                        "item_head": snapshot.head_revision,
                        "metadata": snapshot.domain_revision,
                        "incarnation": str(snapshot.incarnation),
                    }
                ),
            )
            updated = connection.execute(
                text("""INSERT INTO platform.item_materialization
                (placement_bucket,tenant_id,item_id,incarnation,source_head_revision,source_domain_revision,
                 projection_revision,schema_version,placement_epoch,document,content_hash,dependencies,materialized_at)
                VALUES (:bucket,:tenant,:item,:incarnation,:head,:domain,:revision,'item-title-v1',:epoch,
                        CAST(:document AS jsonb),:content_hash,CAST(:dependencies AS jsonb),clock_timestamp())
                ON CONFLICT (placement_bucket,tenant_id,item_id) DO UPDATE SET
                    incarnation=excluded.incarnation,source_head_revision=excluded.source_head_revision,
                    source_domain_revision=excluded.source_domain_revision,projection_revision=excluded.projection_revision,
                    placement_epoch=excluded.placement_epoch,document=excluded.document,content_hash=excluded.content_hash,
                    dependencies=excluded.dependencies,materialized_at=excluded.materialized_at,indexing_state='pending'
                WHERE platform.item_materialization.source_head_revision <= excluded.source_head_revision
                  AND platform.item_materialization.projection_revision < excluded.projection_revision
                RETURNING projection_revision"""),
                params,
            ).scalar_one_or_none()
            if updated is None:
                raise ProjectionFailure("PROJECTION_REVISION_CONFLICT")
            connection.execute(
                text(
                    "UPDATE platform.canonical_item SET projection_revision=:revision WHERE "
                    "placement_bucket=:bucket AND tenant_id=:tenant AND item_id=:item"
                ),
                params,
            )
        connection.execute(
            text("SELECT set_config('app.projection_work_id', :work, true)"),
            {"work": str(claim.work_id)},
        )
        enqueue(connection, claim.tenant_id, claim.item_id)
        if checkpoint:
            checkpoint("materialized")
        # Check DB time again after assembly and locks. If expired, ALL writes roll back.
        completed = connection.execute(
            text(
                "UPDATE platform.outbox SET state='completed',completed_at=clock_timestamp(),"
                "projected_revision=:revision,projected_head_revision=:head,worker_id=NULL,lease_token=NULL,lease_until=NULL "
                "WHERE " + ACTIVE + " RETURNING work_id"
            ),
            {**params, "revision": revision, "head": snapshot.head_revision},
        ).scalar_one_or_none()
        if completed is None:
            raise LeaseLost()
        record_transition(connection, claim, "completed", "materialized", revision)
        if checkpoint:
            checkpoint("before_commit")
    return revision


def retry_work(
    engine: Engine, claim: Claim, code: str, *, base_seconds: int = 2, max_seconds: int = 60
) -> bool:
    if base_seconds < 1 or max_seconds < 1:
        raise ValueError("Retry delays must be positive")
    # Bounded exponential delay; attempts/work are retained indefinitely, never dropped.
    delay = min(max_seconds, base_seconds * (2 ** min(claim.attempts - 1, 16)))
    with worker_transaction(engine, claim.tenant_id) as connection:
        result = connection.execute(
            text(
                "UPDATE platform.outbox SET state='retry_wait', "
                "next_attempt_at=clock_timestamp()+:delay * interval '1 second',last_error_code=:code,"
                "last_error_at=clock_timestamp(),worker_id=NULL,lease_token=NULL,lease_until=NULL "
                "WHERE " + ACTIVE + " RETURNING work_id"
            ),
            {**claim.parameters(), "delay": delay, "code": code[:64]},
        ).scalar_one_or_none()
        if result is not None:
            record_transition(connection, claim, "retry_wait", code[:64])
    return result is not None


def supersede_work(engine: Engine, claim: Claim) -> bool:
    """Close old-incarnation work without producing a materialization."""
    with worker_transaction(engine, claim.tenant_id) as connection:
        current_head = connection.execute(
            text("""SELECT head_revision FROM platform.canonical_item
            WHERE placement_bucket=:bucket AND tenant_id=:tenant AND item_id=:item"""),
            claim.parameters(),
        ).scalar_one_or_none()
        if current_head is None:
            return False
        completed = connection.execute(
            text(
                "UPDATE platform.outbox SET state='superseded',completed_at=clock_timestamp(),"
                "projected_head_revision=:head,worker_id=NULL,lease_token=NULL,lease_until=NULL "
                "WHERE " + ACTIVE + " RETURNING work_id"
            ),
            {**claim.parameters(), "head": current_head},
        ).scalar_one_or_none()
        if completed is None:
            return False
        record_transition(connection, claim, "superseded", "incarnation_superseded")
    return True
