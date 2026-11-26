"""Audit every product in an isolated 200,000-product paid-search fixture."""

from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import closing
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import psycopg
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, identity, index_name
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search.candidates import complete_shards

CATALOG_COUNT = 200_000
SQL_PAGE_SIZE = 1000
SEARCH_PAGE_SIZE = 500
MAX_RESPONSE_BYTES = 16 * 1024 * 1024

PROJECTION_PROOF = """SELECT
    c.item_id, c.lifecycle, c.metadata, c.incarnation::text AS incarnation, c.source_id,
    c.head_revision, c.projection_revision, m.document, m.content_hash, v.document_hash,
    m.state='complete' AND m.indexing_state='indexed'
        AND (m.incarnation,m.source_head_revision,m.source_domain_revision,m.projection_revision)
        = (c.incarnation,c.head_revision,c.domain_revision,c.projection_revision) AS materialized,
    (i.incarnation,i.canonical_revision,i.projection_revision,i.materialization_hash)
        = (c.incarnation,c.head_revision,c.projection_revision,m.content_hash) AS indexed,
    (v.incarnation,v.canonical_revision,v.projection_revision,v.materialization_hash)
        = (c.incarnation,c.head_revision,c.projection_revision,m.content_hash) AS visible
FROM platform.canonical_item c
LEFT JOIN LATERAL (
    SELECT * FROM platform.item_materialization m
    WHERE m.placement_bucket=%(bucket)s AND m.tenant_id=%(tenant)s AND m.item_id=c.item_id
    LIMIT 1
) m ON true
LEFT JOIN LATERAL (
    SELECT * FROM platform.index_progress i
    WHERE i.placement_bucket=%(bucket)s AND i.tenant_id=%(tenant)s AND i.item_id=c.item_id
        AND i.generation_id=%(generation)s
    LIMIT 1
) i ON true
LEFT JOIN LATERAL (
    SELECT * FROM platform.visibility_progress v
    WHERE v.placement_bucket=%(bucket)s AND v.tenant_id=%(tenant)s AND v.item_id=c.item_id
        AND v.generation_id=%(generation)s
    LIMIT 1
) v ON true
WHERE c.placement_bucket=%(bucket)s AND c.tenant_id=%(tenant)s
ORDER BY c.item_id
"""


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def digest(value: object) -> str:
    return "sha256:" + sha256(canonical_json(value).encode()).hexdigest()


def read_products(sample: Path) -> dict[str, tuple[str, list[str], str]]:
    if sample.stat().st_size > 256 * 1024 * 1024:
        raise ValueError("Catalog sample exceeds the audit input budget.")
    products = json.loads(sample.read_bytes())
    if not isinstance(products, list) or len(products) != CATALOG_COUNT:
        raise ValueError("Catalog sample does not contain exactly 200,000 products.")
    expected = {
        product["item_id"]: (product["title"], product["identifiers"], product["brand"])
        for product in products
    }
    if len(expected) != CATALOG_COUNT:
        raise ValueError("Catalog sample contains duplicate product IDs.")
    return expected


def database_connection(database: str):
    url = make_url(os.environ["TEST_ADMIN_URL"])
    if (
        not database.startswith("diag_phase2_")
        or database != os.environ["P2_OWNED_DB"]
        or database != url.database
        or url.get_backend_name() != "postgresql"
        or url.host != "127.0.0.1"
        or not url.port
    ):
        raise ValueError("Expected the explicit loopback phase 2 database.")
    return psycopg.connect(
        host=url.host,
        port=url.port,
        dbname=database,
        user=url.username,
        password=url.password,
        connect_timeout=5,
        options="-c default_transaction_read_only=on",
        row_factory=dict_row,
    )


def generation_state(connection, tenant: str, generation: UUID, physical: str) -> dict:
    row = connection.execute(
        """SELECT placement_bucket, epoch, version, compiled_semantic_digest
           FROM platform.search_generation
           WHERE tenant_id=%s AND generation_id=%s AND physical_index=%s AND state='active'""",
        (tenant, generation, physical),
    ).fetchone()
    if row is None or not row["compiled_semantic_digest"]:
        raise ValueError("Manifest generation is not the compiled active database generation.")
    return row


def active_brands(connection, tenant: str, source: str) -> set[str]:
    rows = connection.execute(
        """SELECT entity_id FROM platform.catalog_identity
           WHERE tenant_id=%s AND source_id=%s AND entity_type='brand' AND lifecycle='active'
           ORDER BY entity_id LIMIT 1025""",
        (tenant, source),
    ).fetchall()
    if len(rows) > 1024:
        raise ValueError("Registered fixture brands exceed the audit budget.")
    return {row["entity_id"] for row in rows}


def read_database_proofs(
    connection,
    tenant: str,
    source: str,
    generation: UUID,
    bucket: int,
    products: dict[str, tuple[str, list[str], str]],
    brands: set[str],
) -> dict[str, tuple[str, int, int, str, str]]:
    proofs = {}
    with connection.cursor(name="large_catalog_proofs") as cursor:
        cursor.itersize = SQL_PAGE_SIZE
        cursor.execute(
            PROJECTION_PROOF, {"tenant": tenant, "generation": generation, "bucket": bucket}
        )
        for row in cursor:
            item = row["item_id"]
            if item not in products or item in proofs or row["source_id"] != source:
                raise ValueError("Canonical catalog contains an unexpected product identity.")
            title, identifiers, product_brand = products[item]
            brand = product_brand if product_brand in brands else None
            metadata = row["metadata"]
            catalog = metadata.get("catalog") or {}
            if (
                row["lifecycle"] != "active"
                or metadata.get("title") != title
                or catalog.get("identifiers") != identifiers
                or (catalog.get("brand") or {}).get("id") != brand
            ):
                raise ValueError("Canonical product content differs from the catalog sample.")
            document = row["document"] or {}
            projected = document.get("catalog") or {}
            if (
                row["materialized"] is not True
                or document.get("item_id") != item
                or document.get("tenant_id") != tenant
                or document.get("incarnation") != row["incarnation"]
                or document.get("lifecycle") != "active"
                or document.get("metadata", {}).get("title") != title
                or projected.get("identifiers") != identifiers
                or projected.get("brand_id") != brand
                or digest(document) != row["content_hash"]
            ):
                raise ValueError("Materialized product content or version differs.")
            if row["indexed"] is not True or row["visible"] is not True:
                raise ValueError("Product lacks matching indexed or visible PostgreSQL proof.")
            proofs[item] = (
                row["incarnation"],
                row["head_revision"],
                row["projection_revision"],
                row["content_hash"],
                row["document_hash"],
            )
    if len(proofs) != len(products):
        raise ValueError("Canonical or projected products are missing from the catalog.")
    return proofs


def read_engine_identity(
    engine: OpenSearch, index: str, tenant: str, generation: UUID, compiled: str
) -> dict:
    response = engine.request("GET", "/" + index, max_response_bytes=MAX_RESPONSE_BYTES)
    response.raise_for_status()
    contents = response.json()
    if set(contents) != {index} or contents[index]["aliases"]:
        raise ValueError("OpenSearch did not resolve the exact unaliased fixture index.")
    meta = contents[index]["mappings"]["_meta"]
    if (
        meta["tenant_id"] != tenant
        or meta["generation_id"] != str(generation)
        or meta["compiled_semantic_digest"] != compiled
    ):
        raise ValueError("OpenSearch mapping ownership does not match the active generation.")
    settings = contents[index]["settings"]["index"]
    return {
        "index_identity_sha256": digest(
            {"uuid": settings["uuid"], "mappings": contents[index]["mappings"]}
        ),
        "primary_shards": int(settings["number_of_shards"]),
        "replicas": int(settings["number_of_replicas"]),
    }


def verify_engine_products(
    engine: OpenSearch,
    index: str,
    tenant: str,
    proofs: dict[str, tuple[str, int, int, str, str]],
) -> int:
    scroll = None
    seen = set()
    try:
        while True:
            if scroll is None:
                response = engine.request(
                    "POST",
                    f"/{index}/_search",
                    params={"scroll": "60s", "allow_partial_search_results": "false"},
                    json={
                        "size": SEARCH_PAGE_SIZE,
                        "sort": ["_doc"],
                        "query": {"match_all": {}},
                        "version": True,
                        "track_total_hits": True,
                    },
                    max_response_bytes=MAX_RESPONSE_BYTES,
                )
            else:
                response = engine.request(
                    "POST",
                    "/_search/scroll",
                    json={"scroll": "60s", "scroll_id": scroll},
                    max_response_bytes=MAX_RESPONSE_BYTES,
                )
            response.raise_for_status()
            page = response.json()
            next_scroll = page.get("_scroll_id")
            if not isinstance(next_scroll, str) or not 1 <= len(next_scroll) <= 65536:
                raise ValueError("OpenSearch did not return a bounded scroll token.")
            scroll = next_scroll
            complete_shards(page)
            if page.get("timed_out") is not False or page["hits"]["total"] != {
                "relation": "eq",
                "value": len(proofs),
            }:
                raise ValueError("OpenSearch did not return the exact complete catalog total.")
            hits = page["hits"]["hits"]
            if not isinstance(hits, list) or len(hits) > SEARCH_PAGE_SIZE:
                raise ValueError("OpenSearch returned an unbounded result page.")
            if not hits:
                break
            for hit in hits:
                body = hit["_source"]
                item = body["item_id"]
                if item not in proofs or item in seen:
                    raise ValueError("OpenSearch contains an unexpected product identity.")
                incarnation, canonical_revision, projection_revision, content_hash, doc_hash = (
                    proofs[item]
                )
                if (
                    hit.get("_index") != index
                    or hit.get("_id") != identity(tenant, item)
                    or hit.get("_version") != projection_revision
                    or body.get("tenant_id") != tenant
                    or body.get("incarnation") != incarnation
                    or body.get("canonical_revision") != canonical_revision
                    or body.get("projection_revision") != projection_revision
                    or body.get("projection_hash") != content_hash
                    or body.get("lifecycle") != "active"
                    or body.get("searchable") is not True
                    or digest(body) != doc_hash
                ):
                    raise ValueError("Search document content or proof differs from PostgreSQL.")
                seen.add(item)
    finally:
        if scroll:
            result = engine.request("DELETE", "/_search/scroll", json={"scroll_id": [scroll]})
            result.raise_for_status()
            if result.json().get("succeeded") is not True:
                raise ValueError("OpenSearch did not acknowledge closing the audit scroll.")
    if len(seen) != len(proofs):
        raise ValueError("Products are missing from the OpenSearch scroll.")
    return len(seen)


def post_run_state(connection, engine: OpenSearch) -> dict:
    state = connection.execute(
        """SELECT
          (SELECT count(*) FROM platform.search_request_lease) AS request_leases,
          (SELECT count(*) FROM platform.indexed_search_session) AS indexed_sessions,
          (SELECT count(*) FROM platform.indexed_search_boundary) AS indexed_boundaries,
          (SELECT count(*) FROM platform.billed_search WHERE state='pending') AS pending_bills,
          (SELECT coalesce(sum(price),0)::bigint FROM platform.billed_search WHERE state='pending')
             AS reserved_rial"""
    ).fetchone()
    response = engine.request(
        "GET",
        "/_nodes/stats/indices",
        params={"filter_path": "nodes.*.indices.search.open_contexts"},
        max_response_bytes=MAX_RESPONSE_BYTES,
    )
    response.raise_for_status()
    nodes = response.json()["nodes"]
    if len(nodes) != 1:
        raise ValueError("Expected one owned OpenSearch node.")
    state["open_engine_contexts"] = next(iter(nodes.values()))["indices"]["search"]["open_contexts"]
    return state


def audit(pilot: Path, database: str, prior_audit: Path | None) -> dict:
    settings = Settings()
    parsed = urlsplit(settings.opensearch_url)
    if (
        parsed.scheme not in ("http", "https")
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected an explicit loopback OpenSearch origin.")
    sample = pilot / "sample.json"
    products = read_products(sample)
    catalog_sha256 = file_sha256(sample)
    manifest = json.loads((pilot / "snapshot.json").read_bytes())
    tenant, source = manifest["tenant_id"], manifest["source_id"]
    generation = UUID(manifest["generation_id"])
    physical = index_name(generation)
    if manifest["index_name"] != physical:
        raise ValueError("Manifest physical index name does not match its generation.")
    prior = None if prior_audit is None else json.loads(prior_audit.read_bytes())
    with database_connection(database) as connection, closing(OpenSearch(settings)) as engine:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.execute("SET LOCAL statement_timeout='120s'")
        schema = connection.execute("SELECT version_num FROM alembic_version").fetchone()[
            "version_num"
        ]
        if schema != SCHEMA_REVISION:
            raise ValueError("Owned database schema differs from the current application.")
        active = generation_state(connection, tenant, generation, physical)
        compiled = active["compiled_semantic_digest"]
        engine_identity = read_engine_identity(engine, physical, tenant, generation, compiled)
        brands = active_brands(connection, tenant, source)
        proofs = read_database_proofs(
            connection, tenant, source, generation, active["placement_bucket"], products, brands
        )
        indexed = verify_engine_products(engine, physical, tenant, proofs)
        post_run = None if prior is None else post_run_state(connection, engine)
        connection.commit()
        if (
            generation_state(connection, tenant, generation, physical) != active
            or active_brands(connection, tenant, source) != brands
        ):
            raise ValueError("Database generation changed while the audit was running.")
        if read_engine_identity(engine, physical, tenant, generation, compiled) != engine_identity:
            raise ValueError("OpenSearch index changed while the audit was running.")
    if file_sha256(sample) != catalog_sha256:
        raise ValueError("Catalog sample changed while the audit was running.")
    catalog_proofs_hash = sha256()
    for product, proof in proofs.items():
        catalog_proofs_hash.update((canonical_json((product, proof)) + "\n").encode())
    report = {
        "audit_passed": True,
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "catalog_sha256": catalog_sha256,
        "source_sha256": manifest["source_sha256"],
        "catalog_proofs_sha256": catalog_proofs_hash.hexdigest(),
        "database_revision": schema,
        "generation_identity_sha256": digest({"generation": str(generation), **active}),
        "engine": engine_identity,
        "brand_reference_coverage": {
            "distinct_catalog_brand_ids": len({brand for _, _, brand in products.values()}),
            "registered_brand_ids": len(brands),
            "products_with_brand_reference": sum(
                brand in brands for _, _, brand in products.values()
            ),
        },
        "counts": {
            "intended_products": len(products),
            "canonical_active": len(proofs),
            "materialized_indexed": len(proofs),
            "postgres_indexed": len(proofs),
            "postgres_visible": len(proofs),
            "engine_active": indexed,
        },
    }
    if prior is not None:
        identity_keys = (
            "audit_passed",
            "counts",
            "catalog_sha256",
            "catalog_proofs_sha256",
            "database_revision",
            "generation_identity_sha256",
            "engine",
            "brand_reference_coverage",
        )
        if any(prior.get(key) != report[key] for key in identity_keys):
            raise ValueError("The audited catalog, proofs or generation differ from the preflight.")
        report["post_run"] = post_run
        report["prior_audit_matches"] = True
        report["audit_passed"] = not any(post_run.values())
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--owned-database", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--post-run", type=Path, metavar="PREFLIGHT_AUDIT")
    args = parser.parse_args()
    try:
        report = audit(args.pilot, args.owned_database, args.post_run)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
        print(json.dumps(report, allow_nan=False))
        if not report["audit_passed"]:
            raise SystemExit(1)
    except (psycopg.Error, httpx.HTTPError, EngineFailure) as exc:
        print(
            f"Catalog audit failed while reading an owned dependency ({type(exc).__name__}).",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    except (OSError, KeyError, TypeError, ValueError) as exc:
        message = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(f"Catalog audit failed. {message}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
