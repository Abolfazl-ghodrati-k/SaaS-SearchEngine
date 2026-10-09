"""Equal native full versions journal a semantic no-op without advancing state."""

from typing import Any
from uuid import uuid4

from sqlalchemy import Connection, text

from search_platform.contracts.acceptance import (
    ItemCreate,
    ItemDelete,
    ItemMutation,
    ItemReplace,
    ItemSetVisibility,
)
from search_platform.contracts.errors import AcceptanceError


def noop(
    connection: Connection,
    params: dict[str, Any],
    mutation: ItemMutation,
    request_id: str,
    principal: str,
    canonical: str,
    digest: str,
) -> Any:
    current = (
        connection.execute(
            text(
                "SELECT * FROM platform.canonical_item WHERE tenant_id=:tenant AND source_id=:source AND item_id=:item"
            ),
            {**params, "item": mutation.entity.id},
        )
        .mappings()
        .one_or_none()
    )
    same = False
    if current is not None and (
        getattr(mutation, "incarnation", None) in (None, current["incarnation"])
    ):
        if isinstance(mutation, (ItemCreate, ItemReplace)) and current["lifecycle"] != "tombstoned":
            same = mutation.payload.model_dump(mode="json") == current["metadata"]
        elif isinstance(mutation, ItemSetVisibility):
            same = current["lifecycle"] == ("active" if mutation.payload.active else "unpublished")
        elif isinstance(mutation, ItemDelete):
            same = current["lifecycle"] == "tombstoned"
    if not same:
        raise AcceptanceError(
            409,
            "SOURCE_VERSION_STALE",
            "Equal native versions must describe the same canonical state.",
        )
    assert current is not None
    values = {
        **params,
        "item": mutation.entity.id,
        "receipt": uuid4(),
        "work": uuid4(),
        "inc": current["incarnation"],
        "head": current["head_revision"],
        "domain": current["domain_revision"],
        "epoch": current["scope_epoch"],
        "digest": digest,
        "request": request_id,
        "principal": principal,
        "canonical": canonical,
        "placement_epoch": connection.execute(
            text("SELECT placement_epoch FROM platform.tenant WHERE tenant_id=:tenant"), params
        ).scalar_one(),
    }
    row = (
        connection.execute(
            text("""INSERT INTO platform.mutation_receipt
      (placement_bucket,tenant_id,source_id,receipt_id,event_id,normalized_hash,item_id,incarnation,head_revision,domain_revision,scope_epoch,accepted_at,request_id,principal_id)
      VALUES(:bucket,:tenant,:source,:receipt,:event,:digest,:item,:inc,:head,:domain,:epoch,clock_timestamp(),:request,:principal) RETURNING *"""),
            values,
        )
        .mappings()
        .one()
    )
    connection.execute(
        text("""INSERT INTO platform.mutation_journal
      (placement_bucket,tenant_id,source_id,receipt_id,accepted_at,normalized_request,normalized_hash,principal_id,request_id)
      VALUES(:bucket,:tenant,:source,:receipt,:at,CAST(:canonical AS jsonb),:digest,:principal,:request)"""),
        {**values, "at": row["accepted_at"]},
    )
    connection.execute(
        text("""INSERT INTO platform.outbox
      (placement_bucket,tenant_id,source_id,work_id,receipt_id,kind,item_id,incarnation,target_head_revision,placement_epoch,created_at)
      VALUES(:bucket,:tenant,:source,:work,:receipt,'item_projection_requested',:item,:inc,:head,:placement_epoch,:at)"""),
        {**values, "at": row["accepted_at"]},
    )
    return row
