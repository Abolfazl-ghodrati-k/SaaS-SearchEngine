"""Consistent rich assembly and canonical dependency evidence."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, text

from search_platform.catalog.service import body_from_row
from search_platform.contracts.catalog import MODELS, ItemCatalog
from search_platform.indexing.document import identity

ROOT_TYPES = {
    "brand_id": "keyword",
    "brand_name": "text",
    "model_id": "keyword",
    "model_name": "text",
    "category_ids": "keyword",
    "taxonomy_ids": "keyword",
    "group_id": "keyword",
    "group_key": "keyword",
    "source_id": "keyword",
    "source_priority": "long",
    "catalog_offer_set_revision": "long",
}
OFFER_TYPES = {
    "offer_id": "keyword",
    "incarnation": "keyword",
    "seller_id": "keyword",
    "market": "keyword",
    "condition": "keyword",
    "price_amount": "long",
    "currency": "keyword",
    "amount_scale": "long",
    "eligible": "boolean",
    "valid_until": "date",
    "delivery_days": "long",
    "discount_amount": "long",
    "inventory_id": "keyword",
    "stock_state": "keyword",
    "stock_verified_until": "date",
}

ROOT_TYPES_V1 = ROOT_TYPES.copy()
OFFER_TYPES_V1 = OFFER_TYPES.copy()
ROOT_TYPES.update(
    description="text",
    identifiers="keyword",
    category_direct_ids="keyword",
    views="long",
    sales="long",
    popularity="long",
    business_score="long",
    created_at="long",
)
OFFER_TYPES.update(
    discount_bps="long",
    delivery_minutes="long",
    payment_methods="keyword",
    delivery_methods="keyword",
    service_area_ids="keyword",
    quantity="keyword",
    quantity_unit="keyword",
    commercial_valid_from="date",
    commercial_verified_until="date",
)
ATTRIBUTE_TYPES = {
    "key": "keyword",
    "kind": "keyword",
    "value_ids": "keyword",
    "labels": "text",
    "numeric_scaled": "long",
    "numeric_scale": "long",
    "unit": "keyword",
    "boolean_value": "boolean",
    "text": "text",
}


def assemble(connection: Connection, item: Any) -> dict[str, Any]:
    tenant, source = item["tenant_id"], item["source_id"]
    catalog = ItemCatalog.model_validate(item["metadata"].get("catalog") or {})
    dependencies: dict[tuple[str, str], dict[str, Any]] = {}
    resolved: dict[tuple[str, str, str], dict[str, Any] | None] = {}
    prefetched: dict[tuple[str, str], Any] = {}

    def resolve(kind: str, ref: Any) -> dict[str, Any] | None:
        if ref is None:
            return None
        entity_id = ref.id if hasattr(ref, "id") else ref["id"]
        incarnation = (
            str(ref.incarnation) if hasattr(ref, "incarnation") else str(ref["incarnation"])
        )
        key = (kind, entity_id, incarnation)
        if key in resolved:
            return resolved[key]
        if kind not in MODELS:
            raise ValueError("Unsupported catalog family")
        row = (
            prefetched[(kind, entity_id)]
            if (kind, entity_id) in prefetched
            else (
                connection.execute(
                    text(f"""SELECT i.*,to_jsonb(e) AS body FROM platform.catalog_identity i
          LEFT JOIN platform.catalog_{kind} e USING(tenant_id,source_id,entity_type,entity_id)
          WHERE i.tenant_id=:tenant AND i.source_id=:source AND i.entity_type=:kind AND i.entity_id=:id"""),
                    {"tenant": tenant, "source": source, "kind": kind, "id": entity_id},
                )
                .mappings()
                .one_or_none()
            )
        )
        if row is None:
            dependencies[(kind, entity_id)] = {"type": kind, "id": entity_id, "missing": True}
            resolved[key] = None
            return None
        dependencies[(kind, entity_id)] = {
            "type": kind,
            "id": entity_id,
            "incarnation": str(row["incarnation"]),
            "head": row["head_revision"],
            "lifecycle": row["lifecycle"],
        }
        if row["lifecycle"] != "active" or str(row["incarnation"]) != incarnation:
            resolved[key] = None
            return None
        result = body_from_row(kind, row["body"])
        resolved[key] = result
        return result

    brand = resolve("brand", catalog.brand)
    model = resolve("model", catalog.model)
    if model is not None and resolve("brand", model["brand"]) is None:
        model = None
    group = resolve("group", catalog.group)
    categories: set[str] = set()
    taxonomies: set[str] = set()
    for category_ref in catalog.categories:
        ref: Any = category_ref
        seen: set[str] = set()
        for _ in range(32):
            node = resolve("category", ref)
            if node is None:
                break
            category_id = ref.id if hasattr(ref, "id") else ref["id"]
            if category_id in seen:
                raise ValueError("Category cycle")
            seen.add(category_id)
            if resolve("taxonomy", node["taxonomy"]) is not None:
                categories.add(category_id)
                taxonomies.add(node["taxonomy"]["id"])
            ref = node["parent"]
            if ref is None:
                break
        else:
            raise ValueError("Category depth exceeds admitted 32 levels")
    offers = []
    rows = (
        connection.execute(
            text("""SELECT i.*,to_jsonb(o) AS offer_body,
        to_jsonb(v) AS inventory_identity,to_jsonb(b) AS inventory_body
      FROM platform.catalog_identity i JOIN platform.catalog_offer o
      ON o.tenant_id=i.tenant_id AND o.entity_id=i.entity_id AND i.entity_type='offer'
      LEFT JOIN LATERAL (SELECT v.* FROM platform.catalog_identity v
        WHERE v.tenant_id=i.tenant_id AND v.source_id=i.source_id
        AND v.entity_type='inventory' AND v.entity_id=o.inventory->>'id' LIMIT 1) v ON true
      LEFT JOIN platform.catalog_inventory b ON b.tenant_id=v.tenant_id
        AND b.source_id=v.source_id AND b.entity_type=v.entity_type AND b.entity_id=v.entity_id
      WHERE i.tenant_id=:tenant AND i.source_id=:source AND o.item_id_lookup=:item
      AND o.item_incarnation_lookup=:inc ORDER BY i.entity_id COLLATE "C" LIMIT 65"""),
            {
                "tenant": tenant,
                "source": source,
                "item": item["item_id"],
                "inc": str(item["incarnation"]),
            },
        )
        .mappings()
        .all()
    )
    if len(rows) > 64:
        raise ValueError("More than 64 offers exceeds admitted assembly bound")
    for row in rows:
        prefetched[("offer", row["entity_id"])] = {**dict(row), "body": row["offer_body"]}
        inventory_ref = row["offer_body"]["inventory"]
        if inventory_ref is None:
            continue
        inventory_id = inventory_ref["id"]
        inventory = row["inventory_identity"]
        prefetched[("inventory", inventory_id)] = (
            {**inventory, "body": row["inventory_body"]} if inventory is not None else None
        )
    for row in rows:
        body = resolve("offer", {"id": row["entity_id"], "incarnation": str(row["incarnation"])})
        if body is None:
            continue
        inv = resolve("inventory", body["inventory"])
        offer = {k: body[k] for k in OFFER_TYPES if k in body}
        offer.update(
            offer_id=row["entity_id"], incarnation=str(row["incarnation"]), stock_state="unknown"
        )
        if inv is not None and inv["seller_id"] == body["seller_id"]:
            offer.update(
                inventory_id=body["inventory"]["id"],
                stock_state=inv["stock_state"],
                stock_verified_until=inv["verified_until"],
                quantity=inv["quantity"],
                quantity_unit=inv["unit"],
            )
        offers.append(offer)
    versions = (
        connection.execute(
            text(
                """SELECT COALESCE((SELECT revision FROM platform.catalog_offer_set
                  WHERE tenant_id=:tenant AND item_id=:item),0) AS offer_revision,
                  COALESCE((SELECT priority FROM platform.catalog_ordering
                  WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item'),0) AS priority"""
            ),
            {"tenant": tenant, "source": source, "item": item["item_id"]},
        )
        .mappings()
        .one()
    )
    offer_set_revision, priority = versions["offer_revision"], versions["priority"]
    if (
        not item["metadata"].get("catalog")
        and not rows
        and not offer_set_revision
        and priority == 0
    ):
        return {}
    result: dict[str, Any] = {
        "catalog_offer_set_revision": offer_set_revision,
        "source_id": source,
        "source_priority": priority,
        "group_key": "item:" + identity(tenant, item["item_id"]),
        "category_ids": sorted(categories),
        "taxonomy_ids": sorted(taxonomies),
        "offers": offers,
        "dependencies": sorted(dependencies.values(), key=lambda d: (d["type"], d["id"])),
        "attributes": [attribute.model_dump(mode="json") for attribute in catalog.attributes],
        "identifiers": catalog.identifiers,
        "category_direct_ids": sorted(ref.id for ref in catalog.categories if ref.id in categories),
    }
    if catalog.description is not None:
        result["description"] = catalog.description
    if catalog.created_at is not None:
        result["created_at"] = int(catalog.created_at.timestamp() * 1000)
    if catalog.ranking is not None:
        result.update(catalog.ranking.model_dump(exclude_none=True, exclude={"feature_revision"}))
    if brand is not None and catalog.brand is not None:
        result.update(brand_id=catalog.brand.id, brand_name=brand["name"])
    if model is not None and catalog.model is not None:
        result.update(model_id=catalog.model.id, model_name=model["name"])
    if group is not None and catalog.group is not None:
        result.update(
            group_id=catalog.group.id, group_key="group:" + identity(tenant, catalog.group.id)
        )
    return result


def eligible(offer: dict[str, Any], now: datetime) -> bool:
    return bool(offer["eligible"]) and datetime.fromisoformat(
        offer["valid_until"].replace("Z", "+00:00")
    ) > now.astimezone(timezone.utc)
