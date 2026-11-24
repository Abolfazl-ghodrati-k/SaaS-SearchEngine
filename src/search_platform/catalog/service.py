"""Canonical typed family CRUD and atomic receipt/journal/fan-out acceptance."""

import hashlib
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from search_platform.contracts.catalog import (
    MODELS,
    REFERENCES,
    CatalogMutation,
    ItemCatalog,
    Reference,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.snapshot.fence import reject_active_apply
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def conflict(code: str) -> AcceptanceError:
    return AcceptanceError(409, code, "Catalog canonical precondition failed.")


def lock_scope(connection: Connection, tenant: str, source: str) -> Any:
    row = (
        connection.execute(
            text("""SELECT * FROM platform.ownership_scope WHERE tenant_id=:tenant
      AND source_id=:source AND entity_type='item' AND domain='metadata' FOR UPDATE"""),
            {"tenant": tenant, "source": source},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or not row["lifecycle_allowed"]:
        raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Catalog source authority required.")
    return row


def reference(connection: Connection, tenant: str, source: str, kind: str, ref: Reference) -> Any:
    table = "canonical_item" if kind == "item" else "catalog_identity"
    key = "item_id" if kind == "item" else "entity_id"
    extra = "" if kind == "item" else " AND entity_type=:kind"
    row = (
        connection.execute(
            text(
                f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source AND {key}=:id{extra}"
            ),
            {"tenant": tenant, "source": source, "id": ref.id, "kind": kind},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["lifecycle"] == "tombstoned" or row["incarnation"] != ref.incarnation:
        raise conflict("REFERENCE_INVALID")
    return row


def sync_edges(
    connection: Connection,
    tenant: str,
    source: str,
    kind: str,
    entity: str,
    refs: list[tuple[str, Reference]],
) -> None:
    params = {"tenant": tenant, "source": source, "kind": kind, "id": entity}
    for parent_kind, ref in refs:
        reference(connection, tenant, source, parent_kind, ref)
        if parent_kind == kind and ref.id == entity:
            raise conflict("REFERENCE_CYCLE")
        cycle = connection.execute(
            text("""WITH RECURSIVE ancestors(kind,id) AS (
          SELECT :parent_kind,:parent_id UNION SELECT e.parent_type,e.parent_id FROM platform.catalog_edge e
          JOIN ancestors a ON e.child_type=a.kind AND e.child_id=a.id WHERE e.tenant_id=:tenant)
          SELECT 1 FROM ancestors WHERE kind=:kind AND id=:id LIMIT 1"""),
            {**params, "parent_kind": parent_kind, "parent_id": ref.id},
        ).scalar_one_or_none()
        if cycle:
            raise conflict("REFERENCE_CYCLE")
    connection.execute(
        text(
            "DELETE FROM platform.catalog_edge WHERE tenant_id=:tenant AND child_type=:kind AND child_id=:id"
        ),
        params,
    )
    for parent_kind, ref in refs:
        connection.execute(
            text("""INSERT INTO platform.catalog_edge
          (tenant_id,source_id,child_type,child_id,parent_type,parent_id,parent_incarnation)
          VALUES(:tenant,:source,:kind,:id,:parent_kind,:parent_id,:inc) ON CONFLICT DO NOTHING"""),
            {**params, "parent_kind": parent_kind, "parent_id": ref.id, "inc": ref.incarnation},
        )


def validate_item(
    connection: Connection, tenant: str, source: str, entity: str, catalog: ItemCatalog | None
) -> None:
    refs = (
        []
        if catalog is None
        else [(k, r) for k in ("brand", "model", "group") if (r := getattr(catalog, k)) is not None]
        + [("category", r) for r in catalog.categories]
    )
    if catalog and catalog.model:
        model = reference(connection, tenant, source, "model", catalog.model)
        body = read_body(connection, tenant, "model", model["entity_id"])
        if catalog.brand and body["brand"] != {
            "id": catalog.brand.id,
            "incarnation": str(catalog.brand.incarnation),
        }:
            raise conflict("REFERENCE_INVALID")
    sync_edges(connection, tenant, source, "item", entity, refs)


def body_from_row(kind: str, row: Any) -> dict[str, Any]:
    if kind not in MODELS:
        raise ValueError("Unsupported catalog family")
    return (
        MODELS[kind]
        .model_validate(
            {"type": kind, **{k: row[k] for k in MODELS[kind].model_fields if k != "type"}}
        )
        .model_dump(mode="json")
    )


def read_body(connection: Connection, tenant: str, kind: str, entity: str) -> dict[str, Any]:
    if kind not in MODELS:
        raise ValueError("Unsupported catalog family")
    row = (
        connection.execute(
            text(
                f"SELECT * FROM platform.catalog_{kind} WHERE tenant_id=:tenant AND entity_id=:id"
            ),
            {"tenant": tenant, "id": entity},
        )
        .mappings()
        .one()
    )
    return body_from_row(kind, row)


def read(engine: Engine, claims: Claims, kind: str, entity: str) -> dict[str, Any]:
    with authenticated_transaction(engine, claims) as (connection, context):
        row = (
            connection.execute(
                text(
                    "SELECT * FROM platform.catalog_identity WHERE tenant_id=:tenant AND source_id=:source AND entity_type=:kind AND entity_id=:id"
                ),
                {
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "kind": kind,
                    "id": entity,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Catalog identity not found.")
        return {
            **dict(row),
            "payload": None
            if row["lifecycle"] == "tombstoned"
            else read_body(connection, context.tenant_id, kind, entity),
        }


def accept(
    engine: Engine | Connection,
    claims: Claims,
    request: CatalogMutation,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    normalized = request.model_dump(mode="json")
    digest = "sha256:" + hashlib.sha256(canonical_json(normalized).encode()).hexdigest()
    with authenticated_transaction(engine, claims) as (connection, context):
        if request.source_id != context.source_id:
            raise AcceptanceError(403, "AUTHORIZATION_FAILED", "Source routing failed.")
        from search_platform.indexing.store import lock_tenant

        lock_tenant(connection, context.tenant_id)
        scope = lock_scope(connection, context.tenant_id, context.source_id)
        params: dict[str, Any] = {
            "tenant": context.tenant_id,
            "source": context.source_id,
            "kind": request.entity_type,
            "id": request.entity_id,
            "event": request.event_id,
            "hash": digest,
        }
        previous = (
            connection.execute(
                text(
                    "SELECT * FROM platform.catalog_receipt WHERE tenant_id=:tenant AND source_id=:source AND event_id=:event"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if previous:
            if previous["request_hash"] != digest:
                raise conflict("IDEMPOTENCY_CONFLICT")
            return {**previous["result"], "duplicate": True}
        reject_active_apply(connection, context.tenant_id, context.source_id, scope["scope_id"])
        if (request.authority_generation, request.scope_epoch) != (
            scope["authority_generation"],
            scope["scope_epoch"],
        ):
            raise conflict("SCOPE_FENCE_CONFLICT")
        policy = (
            connection.execute(
                text(
                    "SELECT mode FROM platform.catalog_ordering WHERE tenant_id=:tenant AND source_id=:source AND entity_type=:kind"
                ),
                params,
            ).scalar_one_or_none()
            or "platform_cas"
        )
        if policy != request.mode:
            raise conflict("ORDERING_MODE_CONFLICT")
        current = (
            connection.execute(
                text(
                    "SELECT * FROM platform.catalog_identity WHERE tenant_id=:tenant AND source_id=:source AND entity_type=:kind AND entity_id=:id FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one_or_none()
        )
        native_domain = (
            "lifecycle" if request.operation in ("delete", "set_visibility") else "metadata"
        )
        native_floor = None
        if request.mode == "native":
            assert request.source_version is not None
            native_floor = (
                connection.execute(
                    text("""SELECT * FROM platform.native_catalog_version
              WHERE tenant_id=:tenant AND source_id=:source AND entity_type=:kind AND entity_id=:id
              AND domain=:native_domain FOR UPDATE"""),
                    {**params, "native_domain": native_domain},
                )
                .mappings()
                .one_or_none()
            )
            if native_floor is not None and (
                native_floor["authority_generation"],
                native_floor["scope_epoch"],
            ) != (scope["authority_generation"], scope["scope_epoch"]):
                native_floor = None
            if (
                native_floor is not None
                and request.source_version <= native_floor["source_version"]
            ):
                same = False
                if current is not None and (
                    request.incarnation is None or current["incarnation"] == request.incarnation
                ):
                    if (
                        request.operation in ("create", "replace")
                        and current["lifecycle"] != "tombstoned"
                    ):
                        same = request.payload is not None and request.payload.model_dump(
                            mode="json"
                        ) == read_body(
                            connection, context.tenant_id, request.entity_type, request.entity_id
                        )
                    elif request.operation == "set_visibility":
                        same = current["lifecycle"] == (
                            "active" if request.active else "unpublished"
                        )
                    elif request.operation == "delete":
                        same = current["lifecycle"] == "tombstoned"
                if request.source_version != native_floor["source_version"] or not same:
                    raise conflict("SOURCE_VERSION_STALE")
                assert current is not None
                result = {
                    "entity_type": request.entity_type,
                    "entity_id": request.entity_id,
                    "incarnation": str(current["incarnation"]),
                    "head_revision": current["head_revision"],
                    "domain_revision": current["domain_revision"],
                    "lifecycle": current["lifecycle"],
                    "semantic_noop": True,
                }
                connection.execute(
                    text("""INSERT INTO platform.catalog_receipt
                  (tenant_id,source_id,event_id,request_hash,normalized_request,result)
                  VALUES(:tenant,:source,:event,:hash,CAST(:body AS jsonb),CAST(:result AS jsonb))"""),
                    {
                        **params,
                        "body": canonical_json(normalized),
                        "result": canonical_json(result),
                    },
                )
                return {**result, "duplicate": False}
        if request.operation == "create":
            if current is not None or request.expected_head_revision != 0:
                raise conflict("REVISION_CONFLICT")
            incarnation, head, domain, lifecycle = uuid4(), 1, 1, "unpublished"
        else:
            if current is None:
                raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Catalog identity not found.")
            if current["incarnation"] != request.incarnation:
                raise conflict("INCARNATION_CONFLICT")
            if request.mode == "platform_cas" or request.operation == "patch":
                if current["head_revision"] != request.expected_head_revision:
                    raise conflict("REVISION_CONFLICT")
            if (current["lifecycle"] == "tombstoned") != (request.operation == "recreate"):
                raise conflict("ENTITY_TOMBSTONED")
            incarnation = uuid4() if request.operation == "recreate" else current["incarnation"]
            head = current["head_revision"] + 1
            domain = current["domain_revision"] + (
                request.operation in ("replace", "patch", "recreate")
            )
            lifecycle = "unpublished" if request.operation == "recreate" else current["lifecycle"]
        payload: Any = request.payload
        if request.operation == "patch":
            assert current is not None
            body = read_body(connection, context.tenant_id, request.entity_type, request.entity_id)
            try:
                payload = MODELS[request.entity_type].model_validate(
                    {**body, **(request.changes or {})}
                )
            except ValidationError as exc:
                raise AcceptanceError(
                    400, "SCHEMA_VALIDATION_FAILED", "Invalid typed catalog patch."
                ) from exc
        if request.operation == "delete":
            lifecycle = "tombstoned"
        if request.operation == "set_visibility":
            lifecycle = "active" if request.active else "unpublished"
        if payload:
            body = payload.model_dump(mode="json")
            if current is not None and request.operation != "recreate":
                old_body = read_body(
                    connection, context.tenant_id, request.entity_type, request.entity_id
                )
                fixed = (
                    ("item", "seller_id", "market")
                    if request.entity_type == "offer"
                    else ("seller_id",)
                    if request.entity_type == "inventory"
                    else ()
                )
                if any(body[key] != old_body[key] for key in fixed):
                    raise conflict("INCARNATION_ASSOCIATION_CONFLICT")
                if request.entity_type == "model" and body["brand"] != old_body["brand"]:
                    conflict_item = connection.execute(
                        text("""SELECT EXISTS(SELECT FROM platform.catalog_edge e
                        JOIN platform.canonical_item c ON c.tenant_id=e.tenant_id
                          AND c.source_id=e.source_id AND c.item_id=e.child_id
                        WHERE e.tenant_id=:tenant AND e.source_id=:source
                          AND e.parent_type='model' AND e.parent_id=:id
                          AND e.parent_incarnation=:inc AND e.child_type='item'
                          AND c.lifecycle<>'tombstoned'
                          AND c.metadata->'catalog'->'brand' IS NOT NULL
                          AND c.metadata->'catalog'->'brand'<>'null'::jsonb
                          AND c.metadata->'catalog'->'brand'<>CAST(:brand AS jsonb))"""),
                        {**params, "inc": incarnation, "brand": canonical_json(body["brand"])},
                    ).scalar_one()
                    if conflict_item:
                        raise conflict("REFERENCE_INVALID")
                if request.entity_type == "category" and body["taxonomy"] != old_body["taxonomy"]:
                    has_children = connection.execute(
                        text("""SELECT EXISTS(SELECT FROM platform.catalog_edge e
                        JOIN platform.catalog_identity i ON i.tenant_id=e.tenant_id
                          AND i.source_id=e.source_id AND i.entity_type='category'
                          AND i.entity_id=e.child_id
                        WHERE e.tenant_id=:tenant AND e.source_id=:source
                          AND e.parent_type='category' AND e.parent_id=:id
                          AND e.parent_incarnation=:inc AND e.child_type='category'
                          AND i.lifecycle<>'tombstoned')"""),
                        {**params, "inc": incarnation},
                    ).scalar_one()
                    if has_children:
                        raise conflict("REFERENCE_TAXONOMY_CONFLICT")
            refs = [
                (target, Reference.model_validate(body[field]))
                for field, target in REFERENCES.get(request.entity_type, {}).items()
                if body[field] is not None
            ]
            sync_edges(
                connection,
                context.tenant_id,
                context.source_id,
                request.entity_type,
                request.entity_id,
                refs,
            )
            if request.entity_type == "category" and body["parent"]:
                parent = read_body(connection, context.tenant_id, "category", body["parent"]["id"])
                if parent["taxonomy"] != body["taxonomy"]:
                    raise conflict("REFERENCE_TAXONOMY_CONFLICT")
                depth = connection.execute(
                    text("""WITH RECURSIVE chain(id,depth) AS (
                  SELECT :parent,1 UNION ALL SELECT e.parent_id,c.depth+1 FROM platform.catalog_edge e
                  JOIN chain c ON e.child_id=c.id WHERE e.tenant_id=:tenant AND e.child_type='category' AND e.parent_type='category' AND c.depth<=32)
                  SELECT max(depth) FROM chain"""),
                    {**params, "parent": body["parent"]["id"]},
                ).scalar_one()
                if depth >= 32:
                    raise AcceptanceError(
                        413, "CATALOG_DEPTH_LIMIT", "Category ancestry admits at most 32 levels."
                    )
                if (
                    current is not None
                    and request.operation != "recreate"
                    and body["parent"] != old_body["parent"]
                ):
                    # Structural changes must preserve every existing descendant
                    # chain. Bound this canonical validation; durable projection
                    # fan-out still runs asynchronously after acceptance.
                    subtree = connection.execute(
                        text("""WITH RECURSIVE descendants(id,inc,depth) AS (
                          SELECT :id,CAST(:inc AS uuid),0
                          UNION ALL
                          SELECT i.entity_id,i.incarnation,d.depth+1
                          FROM descendants d JOIN platform.catalog_edge e
                            ON e.tenant_id=:tenant AND e.source_id=:source
                            AND e.parent_type='category' AND e.parent_id=d.id
                            AND e.parent_incarnation=d.inc AND e.child_type='category'
                          JOIN platform.catalog_identity i ON i.tenant_id=e.tenant_id
                            AND i.source_id=e.source_id AND i.entity_type='category'
                            AND i.entity_id=e.child_id AND i.lifecycle<>'tombstoned'
                          WHERE d.depth<32)
                        SELECT count(*),max(depth) FROM
                          (SELECT depth FROM descendants LIMIT 1001) bounded"""),
                        {**params, "inc": incarnation},
                    ).one()
                    if subtree[0] > 1000:
                        raise AcceptanceError(
                            413,
                            "CATEGORY_REPARENT_SCOPE_LIMIT",
                            "Category reparenting admits at most 1000 affected categories.",
                        )
                    if depth + 1 + subtree[1] > 32:
                        raise AcceptanceError(
                            413,
                            "CATALOG_DEPTH_LIMIT",
                            "Category ancestry admits at most 32 levels.",
                        )
            if request.entity_type == "offer":
                count = connection.execute(
                    text("""SELECT count(*) FROM platform.catalog_offer WHERE tenant_id=:tenant AND source_id=:source
                  AND item_id_lookup=:item AND item_incarnation_lookup=:item_inc AND entity_id<>:id"""),
                    {**params, "item": body["item"]["id"], "item_inc": body["item"]["incarnation"]},
                ).scalar_one()
                if count >= 64:
                    raise AcceptanceError(
                        413, "CATALOG_OFFER_LIMIT", "An item admits at most 64 offers."
                    )
            if request.entity_type == "offer" and body["inventory"]:
                inv = read_body(connection, context.tenant_id, "inventory", body["inventory"]["id"])
                if inv["seller_id"] != body["seller_id"]:
                    raise conflict("INVENTORY_OWNER_CONFLICT")
        params.update(
            inc=incarnation,
            head=head,
            domain=domain,
            lifecycle=lifecycle,
            authority=scope["authority_generation"],
            epoch=scope["scope_epoch"],
            native=request.source_version,
        )
        connection.execute(
            text("""INSERT INTO platform.catalog_identity
          (tenant_id,source_id,entity_type,entity_id,incarnation,head_revision,domain_revision,lifecycle,authority_generation,scope_epoch,native_version)
          VALUES(:tenant,:source,:kind,:id,:inc,:head,:domain,:lifecycle,:authority,:epoch,:native)
          ON CONFLICT(tenant_id,entity_type,entity_id) DO UPDATE SET incarnation=excluded.incarnation,
          head_revision=excluded.head_revision,domain_revision=excluded.domain_revision,lifecycle=excluded.lifecycle,
          authority_generation=excluded.authority_generation,scope_epoch=excluded.scope_epoch,native_version=excluded.native_version"""),
            params,
        )
        if payload:
            values = payload.model_dump(mode="json", exclude={"type"})
            if request.entity_type == "brand":
                # Empty aliases stay absent from historical request hashes, but
                # replacement and patch-to-empty must still clear stored values.
                values["aliases"] = payload.aliases
            columns = list(values)
            args = {**params}
            for key, value in values.items():
                args[key] = (
                    canonical_json(value.model_dump(mode="json"))
                    if isinstance(value, Reference)
                    else value
                )
            # model_dump already turns nested references into dictionaries.
            for key in REFERENCES.get(request.entity_type, {}):
                if args[key] is not None:
                    args[key] = canonical_json(args[key])
            expressions = [
                f"CAST(:{k} AS jsonb)" if k in REFERENCES.get(request.entity_type, {}) else f":{k}"
                for k in columns
            ]
            connection.execute(
                text(f"""INSERT INTO platform.catalog_{request.entity_type}
              (tenant_id,source_id,entity_id,{",".join(columns)}) VALUES(:tenant,:source,:id,{",".join(expressions)})
              ON CONFLICT(tenant_id,entity_id) DO UPDATE SET {",".join(k + "=excluded." + k for k in columns)}"""),
                args,
            )
        elif request.operation == "delete":
            if request.entity_type == "offer":
                old_offer = read_body(connection, context.tenant_id, "offer", request.entity_id)
                enqueue(
                    connection,
                    context.tenant_id,
                    context.source_id,
                    "item",
                    old_offer["item"]["id"],
                )
            connection.execute(
                text(
                    "DELETE FROM platform.catalog_edge WHERE tenant_id=:tenant AND child_type=:kind AND child_id=:id"
                ),
                params,
            )
            connection.execute(
                text(
                    f"DELETE FROM platform.catalog_{request.entity_type} WHERE tenant_id=:tenant AND entity_id=:id"
                ),
                params,
            )
        result = {
            "entity_type": request.entity_type,
            "entity_id": request.entity_id,
            "incarnation": str(incarnation),
            "head_revision": head,
            "domain_revision": domain,
            "lifecycle": lifecycle,
        }
        connection.execute(
            text("""INSERT INTO platform.catalog_receipt
          (tenant_id,source_id,event_id,request_hash,normalized_request,result)
          VALUES(:tenant,:source,:event,:hash,CAST(:body AS jsonb),CAST(:result AS jsonb))"""),
            {**params, "body": canonical_json(normalized), "result": canonical_json(result)},
        )
        if request.mode == "native":
            connection.execute(
                text("""INSERT INTO platform.native_catalog_version
              (tenant_id,source_id,entity_type,entity_id,domain,authority_generation,scope_epoch,source_version)
              VALUES(:tenant,:source,:kind,:id,:native_domain,:authority,:epoch,:native)
              ON CONFLICT(tenant_id,source_id,entity_type,entity_id,domain) DO UPDATE SET
              authority_generation=excluded.authority_generation,scope_epoch=excluded.scope_epoch,source_version=excluded.source_version"""),
                {**params, "native_domain": native_domain},
            )
        enqueue(
            connection, context.tenant_id, context.source_id, request.entity_type, request.entity_id
        )
        connection.execute(
            text(
                "UPDATE platform.ownership_scope SET mutation_revision=mutation_revision+1 WHERE tenant_id=:tenant AND source_id=:source AND scope_id=:scope"
            ),
            {**params, "scope": scope["scope_id"]},
        )
        if checkpoint:
            checkpoint("before_catalog_commit")
    if checkpoint:
        checkpoint("after_catalog_commit")
    return {**result, "duplicate": False}


def enqueue(
    connection: Connection, tenant: str, source: str, kind: str, entity: str, root: Any = None
) -> None:
    work = uuid4()
    connection.execute(
        text("""INSERT INTO platform.catalog_fanout(tenant_id,source_id,work_id,root_work,entity_type,entity_id)
      VALUES(:tenant,:source,:work,:root,:kind,:id) ON CONFLICT DO NOTHING"""),
        {
            "tenant": tenant,
            "source": source,
            "work": work,
            "root": root or work,
            "kind": kind,
            "id": entity,
        },
    )
