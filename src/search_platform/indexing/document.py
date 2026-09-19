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
    return indexed


def mapping(generation: UUID) -> dict[str, Any]:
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
        title={"type": "text", "analyzer": "catalog_text_v1"},
    )
    body: dict[str, Any] = {
        "settings": {
            "number_of_shards": 1,
            "number_of_replicas": 0,
            "analysis": {
                "char_filter": {"zwnj_space": {"type": "mapping", "mappings": ["\u200c=>\u0020"]}},
                "analyzer": {
                    "catalog_text_v1": {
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
