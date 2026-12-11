"""Capture real embeddings, then benchmark exact cosine on a small frozen catalog."""

import heapq
import math
from decimal import Decimal, InvalidOperation

from search_platform.evaluation.contracts import (
    Dataset,
    Product,
    RankedQuery,
    Run,
    context_digest,
    hash_document,
)
from search_platform.hybrid.contracts import EmbeddingCapture
from search_platform.hybrid.encoder import HTTPEncoder, encode_batches
from search_platform.hybrid.inputs import CONTENT_ATTRIBUTES, prepare

FILTERS = frozenset((*CONTENT_ATTRIBUTES, "in_stock", "price_lt_irr"))


def validate_filters(dataset: Dataset) -> None:
    for query in dataset.queries:
        if query.filters.keys() - FILTERS:
            raise ValueError("unsupported offline filter; supply an explicit benchmark adapter")
        if "price_lt_irr" in query.filters:
            price(query.filters["price_lt_irr"])


def price(value: str) -> Decimal:
    try:
        amount = Decimal(value)
        if amount.is_finite() and amount >= 0:
            return amount
    except InvalidOperation:
        pass
    raise ValueError("offline price filters require a finite nonnegative amount")


def eligible(product: Product, filters: dict[str, str]) -> bool:
    for key, value in filters.items():
        if key == "price_lt_irr":
            if "price_irr" not in product.attributes:
                return False
            if price(product.attributes["price_irr"]) >= price(value):
                return False
        elif product.attributes.get(key) != value:
            return False
    return True


def capture(dataset: Dataset, encoder: HTTPEncoder) -> EmbeddingCapture:
    validate_filters(dataset)
    entries = prepare(dataset, encoder.manifest)
    timings: list[float] = []
    products = encode_batches(encoder, entries["products"], timings)
    queries = encode_batches(encoder, entries["queries"], timings)
    return EmbeddingCapture.model_validate(
        {
            "context_sha256": context_digest(dataset),
            "tenant_id": dataset.tenant_id,
            "source_id": dataset.source_id,
            "manifest": encoder.manifest.model_dump(mode="json"),
            "products": products,
            "queries": queries,
            "batch_seconds": timings,
        }
    )


def benchmark(dataset: Dataset, captured: EmbeddingCapture, *, run_id: str) -> Run:
    validate_filters(dataset)
    entries = prepare(dataset, captured.manifest)
    if (
        captured.context_sha256 != context_digest(dataset)
        or captured.tenant_id != dataset.tenant_id
        or captured.source_id != dataset.source_id
    ):
        raise ValueError("embedding capture does not match the frozen tenant/source context")
    for role, rows in (("products", captured.products), ("queries", captured.queries)):
        if {row.id: row.input_sha256 for row in rows} != {
            identity: fingerprint for identity, _, fingerprint in entries[role]
        }:
            raise ValueError("embedding capture input fingerprints or coverage do not match")
    products = {p.item_id: p for p in dataset.products}
    vectors = {row.id: row.vector for row in captured.products}
    queries = {row.id: row.vector for row in captured.queries}
    results: list[RankedQuery] = []
    for query in dataset.queries:
        candidates = [p for p in products.values() if eligible(p, query.filters)]
        vector = queries[query.query_id]
        # Exact reference on the bounded subset; never a production ANN replacement.
        ranked = heapq.nsmallest(
            200,
            candidates,
            key=lambda p: (
                -math.fsum(a * b for a, b in zip(vector, vectors[p.item_id], strict=True)),
                p.item_id,
            ),
        )
        results.append(
            RankedQuery(
                query_id=query.query_id,
                status="ok",
                item_ids=[p.item_id for p in ranked],
                exhausted=len(candidates) <= 200,
            )
        )
    return Run(
        schema_version="1.0",
        run_id=run_id,
        context_sha256=context_digest(dataset),
        tenant_id=dataset.tenant_id,
        source_id=dataset.source_id,
        engine="offline-exact-cosine",
        engine_revision="p4-01-v1",
        configuration_revision=captured.manifest.space_id,
        index_generation=hash_document(
            {"context": captured.context_sha256, "space": captured.manifest.space_id}
        ),
        queries=results,
    )
