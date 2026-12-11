"""Stable text recipe: no price, inventory, seller or behavioral inputs."""

from search_platform.evaluation.contracts import Dataset, Product, hash_document
from search_platform.hybrid.contracts import EmbeddingManifest
from search_platform.search.normalization import normalize_query_text

MAX_CHARACTERS = 4096
# Explicit content allowlist; new fields require a new recipe version.
CONTENT_ATTRIBUTES = (
    "brand",
    "model",
    "sku",
    "category",
    "color",
    "size",
    "material",
    "capacity_gb",
)


def passage(product: Product) -> str:
    fields = [normalize_query_text(product.title)]
    fields.extend(
        f"{key}: {normalize_query_text(product.attributes[key])}"
        for key in CONTENT_ATTRIBUTES
        if key in product.attributes
    )
    return "\n".join(fields)[:MAX_CHARACTERS]


def prepare(dataset: Dataset, manifest: EmbeddingManifest) -> dict[str, list[tuple[str, str, str]]]:
    if manifest.recipe_version != "catalog-text-1":
        raise ValueError("offline evaluation requires the catalog-text-1 recipe")
    if len(dataset.products) > 10000 or len(dataset.queries) > 1000:
        raise ValueError("embedding evaluation is limited to 10000 products and 1000 queries")
    result: dict[str, list[tuple[str, str, str]]] = {}
    for role, entries in (
        ("products", [(p.item_id, manifest.passage_prefix + passage(p)) for p in dataset.products]),
        (
            "queries",
            [
                (q.query_id, manifest.query_prefix + normalize_query_text(q.text))
                for q in dataset.queries
            ],
        ),
    ):
        result[role] = [
            (
                identity,
                text,
                hash_document(
                    {
                        "tenant": dataset.tenant_id,
                        "source": dataset.source_id,
                        "space": manifest.space_id,
                        "role": role,
                        "text": text,
                    }
                ),
            )
            for identity, text in entries
        ]
    return result
