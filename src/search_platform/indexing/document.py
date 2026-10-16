"""Strict title-only index schema derived from the frozen identity/lifecycle contract."""

import base64
import hashlib
import json
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from search_platform.contracts.acceptance import ItemMetadata


class MaterializedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: str
    tenant_id: str
    item_id: str
    incarnation: UUID
    lifecycle: str
    metadata: dict[str, Any]
    catalog: dict[str, Any] | None = None


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def identity(tenant: str, item: str) -> str:
    encoded = b"\x01"
    for part in (tenant, item):
        data = part.encode("utf-8")
        encoded += len(data).to_bytes(4, "big") + data
    # OpenSearch limits _id bytes. Retain/check original IDs before writes.
    return "v1-" + base64.urlsafe_b64encode(hashlib.sha256(encoded).digest()).decode().rstrip("=")


def index_name(generation: UUID) -> str:
    return "sp-title-v1-" + generation.hex


def convert(
    document: dict[str, Any],
    tenant: str,
    item: str,
    incarnation: UUID,
    canonical_revision: int,
    projection_revision: int,
    content_hash: str,
    *,
    include_catalog: bool = False,
    source_id: str | None = None,
    catalog_schema: str = "catalog-index-v1",
    grouping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    model = MaterializedItem.model_validate(document)
    if (
        model.schema_version != "item-title-v1"
        or model.tenant_id != tenant
        or model.item_id != item
        or model.incarnation != incarnation
        or model.lifecycle not in ("active", "unpublished", "tombstoned")
        or canonical_revision < 1
        or projection_revision < 1
    ):
        raise ValueError("Unsupported or inconsistent materialization")
    if "sha256:" + hashlib.sha256(canonical_json(document).encode()).hexdigest() != content_hash:
        raise ValueError("Materialization hash mismatch")
    if model.lifecycle == "tombstoned":
        if model.metadata:
            raise ValueError("Tombstone materialization must not retain metadata")
        title = None
    else:
        title = ItemMetadata.model_validate(model.metadata).title
    indexed = {
        "schema_version": "title-index-v1",
        "tenant_id": tenant,
        "item_id": item,
        "incarnation": str(incarnation),
        "canonical_revision": canonical_revision,
        "projection_revision": projection_revision,
        "projection_hash": content_hash,
        "lifecycle": model.lifecycle,
        "searchable": model.lifecycle == "active",
    }
    if title is not None:
        indexed["title"] = title
    if include_catalog:
        indexed.update(
            catalog_index_fields(model.catalog, tenant, item, source_id, catalog_schema, grouping)
        )
        indexed["schema_version"] = catalog_schema
    return indexed


def mapping(generation: UUID, analyzer_version: str = "1.0") -> dict[str, Any]:
    if analyzer_version not in ("1.0", "1.1"):
        raise ValueError("Unsupported analyzer version")
    analyzer = "catalog_text_v1" if analyzer_version == "1.0" else "catalog_text_v2"
    rule = "\u200c=>\u0020" if analyzer_version == "1.0" else r"\u200c=>\u0020"
    properties: dict[str, Any] = {
        key: {"type": "keyword"}
        for key in (
            "schema_version",
            "tenant_id",
            "item_id",
            "incarnation",
            "projection_hash",
            "lifecycle",
        )
    }
    properties.update(
        canonical_revision={"type": "long", "coerce": False},
        projection_revision={"type": "long", "coerce": False},
        searchable={"type": "boolean"},
        title={"type": "text", "analyzer": analyzer},
    )
    body: dict[str, Any] = {
        "settings": {
            "number_of_shards": 1,
            "number_of_replicas": 0,
            "analysis": {
                "char_filter": {"zwnj_space": {"type": "mapping", "mappings": [rule]}},
                "analyzer": {
                    analyzer: {
                        "type": "custom",
                        "char_filter": ["zwnj_space"],
                        "tokenizer": "standard",
                        "filter": [
                            "lowercase",
                            "decimal_digit",
                            "arabic_normalization",
                            "persian_normalization",
                        ],
                    }
                },
            },
        },
        "mappings": {"dynamic": "strict", "properties": properties},
    }
    fingerprint = hashlib.sha256(canonical_json(body).encode()).hexdigest()
    body["mappings"]["_meta"] = {
        "generation_id": str(generation),
        "schema_version": "title-index-v1",
        "mapping_hash": fingerprint,
    }
    return body


def generation_has_catalog(connection: Any, tenant: str, generation: UUID) -> bool:
    from sqlalchemy import text

    artifact = connection.execute(
        text("""SELECT c.compiled_artifact FROM platform.search_generation g
      LEFT JOIN platform.lexical_registry_compilation c ON c.tenant_id=g.tenant_id AND c.compilation_id=g.compilation_id
      WHERE g.tenant_id=:tenant AND g.generation_id=:generation"""),
        {"tenant": tenant, "generation": generation},
    ).scalar_one()
    return artifact is not None and artifact["index_contract"]["schema_version"].startswith(
        "catalog-index-"
    )


def catalog_index_fields(
    catalog: dict[str, Any] | None,
    tenant: str,
    item: str,
    source: str | None,
    schema: str = "catalog-index-v1",
    grouping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from search_platform.catalog.projection import OFFER_TYPES_V1, ROOT_TYPES, ROOT_TYPES_V1

    body = catalog or {}
    roots = ROOT_TYPES if schema == "catalog-index-v2" else ROOT_TYPES_V1
    result = {
        key: value
        for key, value in body.items()
        if key in roots or key == "offers" or schema == "catalog-index-v2" and key == "attributes"
    }
    if schema == "catalog-index-v1" and "offers" in result:
        result["offers"] = [
            {key: value for key, value in offer.items() if key in OFFER_TYPES_V1}
            for offer in result["offers"]
        ]
    result["catalog_dependencies"] = body.get("dependencies", [])
    if source is not None:
        result.setdefault("source_id", source)
    result.setdefault("source_priority", 0)
    result.setdefault("catalog_offer_set_revision", 0)
    if grouping is not None:
        result["group_key"] = grouping_key(result, tenant, item, grouping)
    elif "group_key" not in result:
        # Avoid hashing an unused default for an existing canonical group key.
        result["group_key"] = "item:" + identity(tenant, item)
    return result


def grouping_key(body: dict[str, Any], tenant: str, item: str, recipe: dict[str, Any]) -> str:
    singleton = "item:" + identity(tenant, item)
    if recipe["mode"] == "none" or not body.get("group_id"):
        return singleton
    group_id = body["group_id"]
    dependency = next(
        (
            d
            for d in body.get("catalog_dependencies", [])
            if d.get("type") == "group" and d.get("id") == group_id
        ),
        None,
    )
    if dependency is None or dependency.get("lifecycle") != "active":
        return singleton
    parts = ["group", tenant, group_id, dependency["incarnation"]]
    for key in recipe.get("attribute_keys", []):
        attribute = next(
            (
                a
                for a in body.get("attributes", [])
                if a.get("key") == key and a.get("kind") == "categorical"
            ),
            None,
        )
        if attribute is None or len(attribute["value_ids"]) != 1:
            return singleton
        parts.extend([key, attribute["value_ids"][0]])
    encoded = b"\x02"
    for part in parts:
        value = part.encode("utf-8")
        encoded += len(value).to_bytes(4, "big") + value
    return "g2-" + base64.urlsafe_b64encode(encoded).decode().rstrip("=")


def generation_grouping(connection: Any, tenant: str, generation: UUID) -> dict[str, Any] | None:
    from sqlalchemy import text

    value = connection.execute(
        text("""SELECT c.compiled_artifact->'grouping' FROM platform.search_generation g
      LEFT JOIN platform.lexical_registry_compilation c ON c.tenant_id=g.tenant_id AND c.compilation_id=g.compilation_id
      WHERE g.tenant_id=:tenant AND g.generation_id=:generation"""),
        {"tenant": tenant, "generation": generation},
    ).scalar_one()
    return dict(value) if value is not None else None


def generation_catalog_schema(connection: Any, tenant: str, generation: UUID) -> str:
    from sqlalchemy import text

    value = connection.execute(
        text("""SELECT c.compiled_artifact#>>'{index_contract,schema_version}' FROM platform.search_generation g
      LEFT JOIN platform.lexical_registry_compilation c ON c.tenant_id=g.tenant_id AND c.compilation_id=g.compilation_id
      WHERE g.tenant_id=:tenant AND g.generation_id=:generation"""),
        {"tenant": tenant, "generation": generation},
    ).scalar_one()
    return value or "title-index-v1"
