"""Atomic bounded publication over staged canonical items."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.publication import (
    PublicationRequest,
    PublicationResponse,
    PublishedItem,
)
from search_platform.snapshot.fence import reject_active_apply
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def normalized_content(publication: PublicationRequest) -> tuple[str, str]:
    canonical = json.dumps(
        publication.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return canonical, "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def response(connection: Any, row: RowMapping, duplicate: bool) -> PublicationResponse:
    items = connection.execute(
        text("""SELECT item_id,incarnation,resulting_head_revision,resulting_domain_revision
        FROM platform.publication_item WHERE placement_bucket=:placement_bucket
          AND tenant_id=:tenant_id AND source_id=:source_id AND publication_id=:publication_id
        ORDER BY item_id"""),
        row,
    ).mappings()
    return PublicationResponse(
        request_id=row["request_id"],
        publication_id=row["publication_id"],
        duplicate=duplicate,
        normalized_hash=row["normalized_hash"],
        authority_generation=row["authority_generation"],
        scope_epoch=row["scope_epoch"],
        scope_id=row["scope_id"],
        published_at=row["published_at"],
        items=[
            PublishedItem(
                item_id=item["item_id"],
                incarnation=str(item["incarnation"]),
                head_revision=item["resulting_head_revision"],
                domain_revision=item["resulting_domain_revision"],
            )
            for item in items
        ],
    )


def publish(
    engine: Engine,
    claims: Claims,
    publication: PublicationRequest,
    request_id: str,
    *,
    checkpoint: Callable[[str, int], None] | None = None,
) -> PublicationResponse:
    canonical, normalized_hash = normalized_content(publication)
    with authenticated_transaction(engine, claims) as (connection, context):
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "publication": publication.publication_id,
        }
        scope = (
            connection.execute(
                text("""SELECT * FROM platform.ownership_scope WHERE tenant_id=:tenant
                AND source_id=:source AND scope_id=:scope FOR UPDATE"""),
                {**params, "scope": publication.scope.scope_id},
            )
            .mappings()
            .one_or_none()
        )
        if scope is None or not scope["lifecycle_allowed"]:
            raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Item lifecycle authority required.")
        placement = (
            connection.execute(
                text(
                    "SELECT placement_bucket,placement_epoch FROM platform.tenant WHERE tenant_id=:tenant"
                ),
                params,
            )
            .mappings()
            .one()
        )
        params["bucket"] = placement["placement_bucket"]
        existing = (
            connection.execute(
                text("""SELECT * FROM platform.publication WHERE placement_bucket=:bucket
                AND tenant_id=:tenant AND source_id=:source AND publication_id=:publication"""),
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
                    "Publication identity already has different content.",
                )
            result = response(connection, existing, True)
        else:
            reject_active_apply(
                connection, context.tenant_id, context.source_id, str(scope["scope_id"])
            )
            if publication.authority_generation != scope["authority_generation"]:
                raise AcceptanceError(
                    403, "AUTHORIZATION_FAILED", "Authority generation is not current."
                )
            if publication.scope_epoch != scope["scope_epoch"]:
                raise AcceptanceError(409, "SCOPE_FENCE_CONFLICT", "Scope epoch is not current.")
            items: list[dict[str, Any]] = []
            for offset in range(0, len(publication.scope.item_ids), 100):
                locked_rows = (
                    connection.execute(
                        text("""WITH wanted AS MATERIALIZED (
                          SELECT item_id FROM unnest(CAST(:items AS text[])) WITH ORDINALITY
                            AS r(item_id,ordinal) ORDER BY ordinal)
                          SELECT w.item_id,p.* FROM wanted w CROSS JOIN LATERAL
                            platform.lock_staged_item(:tenant,:source,:scope,w.item_id) p"""),
                        {
                            **params,
                            "scope": publication.scope.scope_id,
                            "items": publication.scope.item_ids[offset : offset + 100],
                        },
                    )
                    .mappings()
                    .all()
                )
                items.extend(dict(row) for row in locked_rows)
            if len(items) != len(publication.scope.item_ids) or any(
                item["lifecycle"] != "unpublished"
                or item["authority_generation"] != scope["authority_generation"]
                or item["scope_epoch"] != scope["scope_epoch"]
                for item in items
            ):
                raise AcceptanceError(
                    409,
                    "PUBLICATION_STATE_CONFLICT",
                    "The complete staged scope is not publishable.",
                )
            published_at = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            assert isinstance(published_at, datetime)
            params.update(
                normalized_hash=normalized_hash,
                authority=scope["authority_generation"],
                epoch=scope["scope_epoch"],
                scope=scope["scope_id"],
                affected=json.dumps({"item_ids": publication.scope.item_ids}),
                count=len(items),
                principal=claims.sub,
                request=request_id,
                at=published_at,
                canonical=canonical,
                placement_epoch=placement["placement_epoch"],
            )
            publication_row = (
                connection.execute(
                    text("""INSERT INTO platform.publication
                    (placement_bucket,tenant_id,source_id,publication_id,normalized_hash,
                     authority_generation,scope_epoch,scope_id,affected_scope,item_count,
                     principal_id,request_id,published_at)
                    VALUES (:bucket,:tenant,:source,:publication,:normalized_hash,:authority,
                      :epoch,:scope,CAST(:affected AS jsonb),:count,:principal,:request,:at)
                    RETURNING *"""),
                    params,
                )
                .mappings()
                .one()
            )
            connection.execute(
                text("""INSERT INTO platform.publication_journal
                (placement_bucket,tenant_id,source_id,publication_id,published_at,
                 normalized_request,normalized_hash,principal_id,request_id)
                VALUES (:bucket,:tenant,:source,:publication,:at,CAST(:canonical AS jsonb),
                  :normalized_hash,:principal,:request)"""),
                params,
            )
            for offset in range(0, len(items), 100):
                batch = items[offset : offset + 100]
                item_params = {
                    **params,
                    "rows": json.dumps(
                        [
                            {
                                "item": item["item_id"],
                                "incarnation": str(item["incarnation"]),
                                "prior": item["head_revision"],
                                "head": item["head_revision"] + 1,
                                "domain": item["domain_revision"],
                                "work": str(uuid4()),
                            }
                            for item in batch
                        ]
                    ),
                }
                updated = (
                    connection.execute(
                        text("""SELECT platform.activate_staged_item(
                      :bucket,:tenant,:source,r.item,r.incarnation,r.prior,r.head)
                      FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS
                        r(item text,incarnation uuid,prior bigint,head bigint)"""),
                        item_params,
                    )
                    .scalars()
                    .all()
                )
                if len(updated) != len(batch) or not all(updated):
                    raise AcceptanceError(
                        409,
                        "PUBLICATION_STATE_CONFLICT",
                        "Staged state changed during publication.",
                    )
                connection.execute(
                    text("""INSERT INTO platform.publication_item
                    (placement_bucket,tenant_id,source_id,publication_id,item_id,incarnation,
                     prior_head_revision,resulting_head_revision,resulting_domain_revision)
                    SELECT :bucket,:tenant,:source,:publication,r.item,r.incarnation,
                      r.prior,r.head,r.domain FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS
                        r(item text,incarnation uuid,prior bigint,head bigint,domain bigint)"""),
                    item_params,
                )
                connection.execute(
                    text("""INSERT INTO platform.outbox
                    (placement_bucket,tenant_id,source_id,work_id,receipt_id,publication_id,kind,
                     item_id,incarnation,target_head_revision,placement_epoch,created_at)
                    SELECT :bucket,:tenant,:source,r.work,NULL,:publication,
                      'item_projection_requested',r.item,r.incarnation,r.head,:placement_epoch,:at
                      FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS
                        r(work uuid,item text,incarnation uuid,head bigint)"""),
                    item_params,
                )
                if checkpoint:
                    for index in range(len(batch)):
                        checkpoint("item", offset + index + 1)
            connection.execute(
                text("""UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+1
                WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope"""),
                params,
            )
            if checkpoint:
                checkpoint("before_commit", len(items))
            result = response(connection, publication_row, False)
    return result
