"""Leased bounded reference propagation into ordinary item projection work."""

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from search_platform.indexing.document import canonical_json
from search_platform.projection.store import LeaseLost, worker_transaction


def claim(
    engine: Engine, tenant: str, lease_seconds: int = 30, *, work_id: UUID | None = None
) -> dict[str, Any] | None:
    if not 1 <= lease_seconds <= 300:
        raise ValueError("Invalid lease")
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (SELECT work_id FROM platform.catalog_fanout
          WHERE tenant_id=:tenant AND (CAST(:specific_work AS uuid) IS NULL OR work_id=:specific_work) AND state IN ('pending','processing')
          AND (state='pending' OR (state='processing' AND lease_until<=clock_timestamp()))
          ORDER BY work_id FOR UPDATE SKIP LOCKED LIMIT 1)
          UPDATE platform.catalog_fanout w SET state='processing',token=:token,
          lease_until=clock_timestamp()+:lease*interval '1 second',attempts=attempts+1 FROM candidate c
          WHERE w.tenant_id=:tenant AND w.work_id=c.work_id RETURNING w.*"""),
                {
                    "tenant": tenant,
                    "token": uuid4(),
                    "lease": lease_seconds,
                    "specific_work": work_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


def process(
    engine: Engine, work: dict[str, Any], *, checkpoint: Callable[[str], None] | None = None
) -> bool:
    with worker_transaction(engine, work["tenant_id"]) as connection:
        active = (
            connection.execute(
                text("""SELECT * FROM platform.catalog_fanout WHERE tenant_id=:tenant_id
          AND work_id=:work_id AND state='processing' AND token=:token AND lease_until>clock_timestamp() FOR UPDATE"""),
                work,
            )
            .mappings()
            .one_or_none()
        )
        if active is None:
            raise LeaseLost()
        # Direct changed item or offer changes refresh its owning item. Reverse
        # traversal separately schedules further dependencies, at most 100 each turn.
        items = []
        if active["entity_type"] == "item":
            items = [active["entity_id"]]
        elif active["entity_type"] == "offer":
            item = connection.execute(
                text("""SELECT item->>'id' FROM platform.catalog_offer
              WHERE tenant_id=:tenant_id AND entity_id=:entity_id"""),
                dict(active),
            ).scalar_one_or_none()
            if item:
                items = [item]
            else:
                # Deleted offers lost their payload; the immutable accepted journal
                # retains its previous edge through a dedicated queued item task.
                items = []
        for item in items:
            connection.execute(
                text("""INSERT INTO platform.outbox
              (placement_bucket,tenant_id,source_id,work_id,catalog_fanout_id,kind,item_id,incarnation,target_head_revision,placement_epoch,created_at)
              SELECT c.placement_bucket,c.tenant_id,c.source_id,:work,:work_id,'item_projection_requested',c.item_id,c.incarnation,c.head_revision,t.placement_epoch,clock_timestamp()
              FROM platform.canonical_item c JOIN platform.tenant t ON t.tenant_id=c.tenant_id
              WHERE c.tenant_id=:tenant_id AND c.item_id=:item ON CONFLICT DO NOTHING"""),
                {**work, "work": uuid4(), "item": item},
            )
        children = (
            connection.execute(
                text("""SELECT child_type,child_id,source_id FROM platform.catalog_edge
          WHERE tenant_id=:tenant_id AND parent_type=:entity_type AND parent_id=:entity_id
          AND (child_type COLLATE "C",child_id COLLATE "C")>(:cursor_type,:cursor_id)
          ORDER BY child_type COLLATE "C",child_id COLLATE "C" LIMIT 100"""),
                dict(active),
            )
            .mappings()
            .all()
        )
        if children:
            connection.execute(
                text("""INSERT INTO platform.catalog_fanout
                  (tenant_id,source_id,work_id,root_work,entity_type,entity_id)
                  SELECT :tenant,r.source_id,r.work_id,:root,r.kind,r.id
                  FROM jsonb_to_recordset(CAST(:children AS jsonb))
                    AS r(work_id uuid,source_id text,kind text,id text)
                  ON CONFLICT DO NOTHING"""),
                {
                    "tenant": work["tenant_id"],
                    "root": work["root_work"],
                    "children": canonical_json(
                        [
                            {
                                "work_id": str(uuid4()),
                                "source_id": child["source_id"],
                                "kind": child["child_type"],
                                "id": child["child_id"],
                            }
                            for child in children
                        ]
                    ),
                },
            )
        if checkpoint:
            checkpoint("fanout_enqueued")
        changed = connection.execute(
            text("""UPDATE platform.catalog_fanout SET state=:state,token=NULL,lease_until=NULL,
          cursor_type=:cursor_type,cursor_id=:cursor_id WHERE tenant_id=:tenant_id AND work_id=:work_id
          AND token=:token AND lease_until>clock_timestamp() RETURNING 1"""),
            {
                **work,
                "state": "pending" if len(children) == 100 else "completed",
                "cursor_type": children[-1]["child_type"] if children else active["cursor_type"],
                "cursor_id": children[-1]["child_id"] if children else active["cursor_id"],
            },
        ).scalar_one_or_none()
        if changed is None:
            raise LeaseLost()
        if checkpoint:
            checkpoint("before_fanout_commit")
    if checkpoint:
        checkpoint("after_fanout_commit")
    return True
