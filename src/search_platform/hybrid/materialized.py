"""Versioned input recipe for accepted item materializations, not offer state."""

from typing import Any

from search_platform.evaluation.contracts import hash_document
from search_platform.hybrid.contracts import EmbeddingManifest
from search_platform.hybrid.inputs import CONTENT_ATTRIBUTES, MAX_CHARACTERS
from search_platform.indexing.document import convert
from search_platform.search.normalization import normalize_query_text


def embedding_input(
    row: dict[str, Any], manifest: EmbeddingManifest
) -> tuple[str | None, str | None]:
    if manifest.recipe_version != "materialized-text-1":
        raise ValueError("generation embeddings require materialized-text-1")
    indexed = convert(
        row["document"],
        row["tenant_id"],
        row["item_id"],
        row["incarnation"],
        row["source_head_revision"],
        row["projection_revision"],
        row["content_hash"],
    )
    if not indexed["searchable"]:
        return None, None
    catalog = row["document"].get("catalog") or {}
    fields = [indexed["title"]]
    for key in ("brand_name", "model_name"):
        if key in catalog:
            fields.append(catalog[key])
    fields.extend(sorted(catalog.get("identifiers", [])))
    attributes = {
        a["key"]: a for a in catalog.get("attributes", []) if a["key"] in CONTENT_ATTRIBUTES
    }
    for key in CONTENT_ATTRIBUTES:
        attribute = attributes.get(key)
        if attribute is None:
            continue
        if attribute["kind"] == "categorical":
            fields.append(f"{key}: " + ", ".join(sorted(attribute.get("labels", []))))
        elif attribute["kind"] == "text":
            fields.append(f"{key}: " + attribute["text"])
    if "description" in catalog:
        fields.append(catalog["description"])
    content = "\n".join(normalize_query_text(field) for field in fields)[:MAX_CHARACTERS]
    text = manifest.passage_prefix + content
    return text, hash_document(
        {
            "tenant": row["tenant_id"],
            "source": row["source_id"],
            "space": manifest.space_id,
            "role": "products",
            "text": text,
        }
    )
