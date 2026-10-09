"""Consistent rich assembly and canonical dependency evidence."""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, text

from search_platform.catalog.service import read_body
from search_platform.contracts.catalog import ItemCatalog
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

    def resolve(kind: str, ref: Any) -> dict[str, Any] | None:
        if ref is None:
            return None
        entity_id = ref.id if hasattr(ref, "id") else ref["id"]
        incarnation = (
            str(ref.incarnation) if hasattr(ref, "incarnation") else str(ref["incarnation"])
        )
        row = (
            connection.execute(
                text("""SELECT * FROM platform.catalog_identity WHERE tenant_id=:tenant
          AND source_id=:source AND entity_type=:kind AND entity_id=:id"""),
                {"tenant": tenant, "source": source, "kind": kind, "id": entity_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            dependencies[(kind, entity_id)] = {"type": kind, "id": entity_id, "missing": True}
            return None
        dependencies[(kind, entity_id)] = {
            "type": kind,
            "id": entity_id,
            "incarnation": str(row["incarnation"]),
            "head": row["head_revision"],
            "lifecycle": row["lifecycle"],
        }
        if row["lifecycle"] != "active" or str(row["incarnation"]) != incarnation:
            return None
        return read_body(connection, tenant, kind, entity_id)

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
            text("""SELECT i.* FROM platform.catalog_identity i JOIN platform.catalog_offer o
      ON o.tenant_id=i.tenant_id AND o.entity_id=i.entity_id AND i.entity_type='offer'
      WHERE i.tenant_id=:tenant AND i.source_id=:source AND o.item->>'id'=:item
      AND o.item->>'incarnation'=:inc ORDER BY i.entity_id COLLATE "C" LIMIT 65"""),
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
    offer_set_revision = (
        connection.execute(
            text(
                "SELECT revision FROM platform.catalog_offer_set WHERE tenant_id=:tenant AND item_id=:item"
            ),
            {"tenant": tenant, "item": item["item_id"]},
        ).scalar_one_or_none()
        or 0
    )
    priority = (
        connection.execute(
            text(
                "SELECT priority FROM platform.catalog_ordering WHERE tenant_id=:tenant AND source_id=:source AND entity_type='item'"
            ),
            {"tenant": tenant, "source": source},
        ).scalar_one_or_none()
        or 0
    )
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
