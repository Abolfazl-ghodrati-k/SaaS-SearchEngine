"""Prepare an owned 200,000-product public corpus for paid-search serving tests.

The small anchor catalog goes through normal ingestion and generation activation.
Administrative COPY and versioned bulk indexing extend that stable fixture for a
serving benchmark. No ingestion or rebuild throughput is measured by this command.
"""

import argparse
import csv
import fcntl
import hashlib
import heapq
import json
import os
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from psycopg.types.json import Jsonb
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from qualification.kafka.convergence import ReferenceReads, digest
from qualification.relevance.import_public_catalog import clean, import_snapshot, key, select
from scripts.build_experiment_fixture import Api, WorkerPump, family, write_json
from search_platform.catalog.projection import assemble
from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, convert, identity, index_name
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.opensearch import OpenSearch

CATALOG_SIZE = 200_000
BRAND_LIMIT = 256
BATCH_SIZE = 500


def select_products(path: Path, anchors: list[dict], count: int | None = None) -> list[dict]:
    """Use a fixed hash over source IDs while preserving all relevance anchors."""
    by_id = {row["item_id"]: row for row in anchors}
    target = (CATALOG_SIZE if count is None else count) - len(anchors)
    if target < 1:
        raise ValueError("Catalog size must exceed the relevance anchor count")
    retained: list[tuple[int, str, str, str]] = []
    selected_ids = set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            raw_id, title = row["id"], clean(row["title_fa"])
            if not raw_id or not raw_id.isascii() or not raw_id.isdigit() or len(raw_id) > 120:
                continue
            item = f"dk-{raw_id}"
            if (
                item in by_id
                or item in selected_ids
                or not title
                or len(title) > 1024
                or "\x00" in title
            ):
                continue
            rank = -int(key(f"p2-public-large-v1:{raw_id}"), 16)
            if len(retained) == target and rank <= retained[0][0]:
                continue
            brand = clean(row["Brand"])
            if not brand or len(brand) > 256 or "\x00" in brand:
                brand = "متفرقه"
            candidate = rank, item, title, brand
            if len(retained) == target:
                selected_ids.remove(heapq.heapreplace(retained, candidate)[1])
            else:
                heapq.heappush(retained, candidate)
            selected_ids.add(item)
    if len(retained) != target:
        raise ValueError("Pinned public source did not provide enough distinct valid listings")
    for _, item, title, brand in retained:
        by_id[item] = {
            "item_id": item,
            "title": title,
            "brand": "brand-" + key(brand)[:18],
            "identifiers": ["DKP-" + item.removeprefix("dk-")],
            "attributes": {"brand": brand},
        }
    return sorted(by_id.values(), key=lambda row: row["item_id"])


def check_origins(args: argparse.Namespace, settings: Settings) -> None:
    for url, schemes in ((args.api, ("http",)), (settings.opensearch_url, ("http", "https"))):
        parsed = urlsplit(url)
        if (
            parsed.hostname != "127.0.0.1"
            or parsed.scheme not in schemes
            or parsed.port is None
            or parsed.path
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Use explicit, isolated loopback API and engine ports")
    if not args.database.startswith("diag_phase2_") or settings.kafka_enabled:
        raise ValueError("Use an owned Phase 2 PostgreSQL-only benchmark database")
    for name in ("TEST_ADMIN_URL", "TEST_WORKER_URL", "DATABASE_URL"):
        url = make_url(os.environ[name])
        if url.database != args.database or url.host != "127.0.0.1" or url.port is None:
            raise ValueError(f"{name} must address the same owned loopback database")


def bind_fixture(admin, engine, credential: dict, anchor: dict, database: str) -> dict:
    with admin.connect() as connection:
        db, schema = connection.execute(
            text("SELECT current_database(), version_num FROM alembic_version")
        ).one()
        if (db, schema) != (database, SCHEMA_REVISION):
            raise ValueError("Database identity or migration revision does not match")
        tenants = set(connection.execute(text("SELECT tenant_id FROM platform.tenant")).scalars())
        if tenants != {credential["tenant_id"], "p2-public-import-scope-check"}:
            raise ValueError("Database contains a tenant outside the owned bootstrap fixture")
        authority = (
            connection.execute(
                text("""SELECT g.generation_id, g.physical_index, g.placement_bucket,
                      g.compiled_semantic_digest, t.placement_epoch, s.scope_id,
                      s.authority_generation, s.scope_epoch, r.compiled_artifact
                   FROM platform.search_generation g JOIN platform.tenant t USING(tenant_id)
                   JOIN platform.ownership_scope s USING(tenant_id)
                   JOIN platform.lexical_registry_compilation r
                     ON r.tenant_id=g.tenant_id AND r.compilation_id=g.compilation_id
                   WHERE g.tenant_id=:tenant AND s.source_id=:source AND s.scope_id='items'
                     AND g.state='active' AND g.registry_id='p2-public-eval'"""),
                {"tenant": credential["tenant_id"], "source": credential["source_id"]},
            )
            .mappings()
            .one()
        )
    generation = UUID(anchor["generation_id"])
    index = anchor["index_name"]
    if (
        authority["generation_id"] != generation
        or authority["physical_index"] != index_name(generation)
        or index != authority["physical_index"]
    ):
        raise ValueError("Owned active generation disagrees with the anchor manifest")
    response = engine.request("GET", f"/{index}")
    response.raise_for_status()
    resource = response.json()[index]
    owner = resource["mappings"]["_meta"]
    if (
        owner["tenant_id"] != credential["tenant_id"]
        or owner["generation_id"] != str(generation)
        or owner["compiled_semantic_digest"] != authority["compiled_semantic_digest"]
        or resource["aliases"]
    ):
        raise ValueError("Engine generation identity does not match the owned database")
    return dict(authority) | {"index_uuid": resource["settings"]["index"]["uuid"]}


def prepare_brands(admin, api, pump, credential: dict, products: list[dict]) -> dict:
    counts = Counter(product["brand"] for product in products)
    names = {product["brand"]: product["attributes"]["brand"] for product in products}
    with admin.connect() as connection:
        brands = {
            row.entity_id: {"id": row.entity_id, "incarnation": str(row.incarnation)}
            for row in connection.execute(
                text("""SELECT entity_id, incarnation FROM platform.catalog_identity
                      WHERE tenant_id=:tenant AND source_id=:source
                        AND entity_type='brand' AND lifecycle='active'"""),
                {"tenant": credential["tenant_id"], "source": credential["source_id"]},
            )
        }
    frequent = sorted(counts, key=lambda brand: (-counts[brand], brand))[:BRAND_LIMIT]
    for brand in frequent:
        if brand not in brands:
            brands[brand] = family(api, credential, "brand", brand, {"name": names[brand]})
    pump.drain(credential["tenant_id"])
    return brands


def bulk_index(engine: OpenSearch, index: str, documents: dict[str, dict]) -> None:
    lines = []
    for document_id, document in documents.items():
        lines.append(canonical_json({"create": {"_index": index, "_id": document_id}}))
        lines.append(canonical_json(document))
    response = engine.request(
        "POST",
        "/_bulk",
        content="\n".join(lines) + "\n",
        headers={"Content-Type": "application/x-ndjson"},
    )
    response.raise_for_status()
    items = response.json()["items"]
    if len(items) != len(documents):
        raise RuntimeError("Engine bulk receipt count did not match submission")
    duplicates = []
    for document_id, item in zip(documents, items, strict=True):
        result = item["create"]
        if result["_id"] != document_id or result["_index"] != index:
            raise RuntimeError("Engine bulk receipt had unexpected index or document identity")
        if result["status"] == 409:
            duplicates.append(document_id)
        elif result["status"] != 201 or result["_version"] != 1:
            raise RuntimeError(
                f"Engine rejected fixture bulk document with HTTP {result['status']}"
            )
    if duplicates:
        response = engine.request("POST", f"/{index}/_mget", json={"ids": duplicates})
        response.raise_for_status()
        items = response.json()["docs"]
        if len(items) != len(duplicates) or any(
            hit.get("_id") != document_id
            or hit.get("_version") != 1
            or hit.get("_source") != documents[document_id]
            for document_id, hit in zip(duplicates, items, strict=True)
        ):
            raise RuntimeError("Existing engine document conflicts with exact resume content")


def append_products(
    admin,
    engine,
    fixture: dict,
    authority: dict,
    extras: list[dict],
    brands: dict,
    *,
    categories: dict | None = None,
) -> None:
    tenant, source = fixture["tenant_id"], fixture["source_id"]
    bucket, generation = authority["placement_bucket"], authority["generation_id"]
    index = authority["physical_index"]
    artifact = authority["compiled_artifact"]
    catalog_schema = artifact["index_contract"]["schema_version"]
    if not catalog_schema.startswith("catalog-index-"):
        raise ValueError("Serving fixture requires the compiled catalog index")
    now = datetime.fromisoformat(fixture["evaluation_time"])
    with admin.connect() as connection:
        references = ReferenceReads(connection)
        for start in range(0, len(extras), BATCH_SIZE):
            products = extras[start : start + BATCH_SIZE]
            with connection.begin():
                present = connection.execute(
                    text("""SELECT count(*) FROM platform.canonical_item
                         WHERE tenant_id=:tenant AND placement_bucket=:bucket AND item_id=ANY(:ids)"""),
                    {"tenant": tenant, "bucket": bucket, "ids": [p["item_id"] for p in products]},
                ).scalar_one()
                if present:
                    if present != len(products):
                        raise RuntimeError("Canonical resume found a partial committed batch")
                    continue
                batches: dict[str, list[tuple]] = {
                    name: [] for name in ("canonical", "materialization", "index", "visibility")
                }
                documents = {}
                for product in products:
                    item = product["item_id"]
                    incarnation = uuid5(NAMESPACE_URL, tenant + ":" + item)
                    catalog = {"identifiers": product["identifiers"]}
                    if categories is not None:
                        from qualification.relevance.category_evidence import item_catalog

                        catalog.update(item_catalog(product, categories))
                    if product["brand"] in brands:
                        catalog["brand"] = brands[product["brand"]]
                    metadata = {"title": product["title"], "catalog": catalog}
                    item_row = {
                        "tenant_id": tenant,
                        "source_id": source,
                        "item_id": item,
                        "incarnation": incarnation,
                        "metadata": metadata,
                    }
                    projected = assemble(references, item_row)
                    material = {
                        "schema_version": "item-title-v1",
                        "tenant_id": tenant,
                        "item_id": item,
                        "incarnation": str(incarnation),
                        "lifecycle": "active",
                        "metadata": {"title": product["title"]},
                        "catalog": projected,
                    }
                    content_hash = digest(material)
                    document = convert(
                        material,
                        tenant,
                        item,
                        incarnation,
                        1,
                        1,
                        content_hash,
                        include_catalog=True,
                        source_id=source,
                        catalog_schema=catalog_schema,
                        grouping=artifact.get("grouping"),
                    )
                    documents[identity(tenant, item)] = document
                    batches["canonical"].append(
                        (
                            bucket,
                            tenant,
                            source,
                            item,
                            incarnation,
                            1,
                            1,
                            "active",
                            Jsonb(metadata),
                            authority["scope_id"],
                            authority["authority_generation"],
                            authority["scope_epoch"],
                            now,
                            1,
                        )
                    )
                    batches["materialization"].append(
                        (
                            bucket,
                            tenant,
                            item,
                            incarnation,
                            1,
                            1,
                            1,
                            "item-title-v1",
                            authority["placement_epoch"],
                            Jsonb(material),
                            content_hash,
                            Jsonb({"item_head": 1, "metadata": 1, "incarnation": str(incarnation)}),
                            "complete",
                            "indexed",
                            now,
                        )
                    )
                    proof = (bucket, tenant, generation, item, 1, 1, incarnation, content_hash)
                    batches["index"].append((*proof, now))
                    batches["visibility"].append((*proof, digest(document), now))
                with connection.connection.driver_connection.cursor() as cursor:
                    for name in ("canonical", "materialization"):
                        copy_rows(cursor, COPY_QUERIES[name], batches[name])
                    bulk_index(engine, index, documents)
                    for name in ("index", "visibility"):
                        copy_rows(cursor, COPY_QUERIES[name], batches[name])
            if start % 5000 == 0 or start + BATCH_SIZE >= len(extras):
                print(
                    f"Appended {min(start + BATCH_SIZE, len(extras)):,}/{len(extras):,} listings.",
                    flush=True,
                )


COPY_QUERIES = {
    "canonical": """COPY platform.canonical_item
      (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,
       lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at,projection_revision) FROM STDIN""",
    "materialization": """COPY platform.item_materialization
      (placement_bucket,tenant_id,item_id,incarnation,source_head_revision,source_domain_revision,
       projection_revision,schema_version,placement_epoch,document,content_hash,dependencies,
       state,indexing_state,materialized_at) FROM STDIN""",
    "index": """COPY platform.index_progress
      (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
       incarnation,materialization_hash,indexed_at) FROM STDIN""",
    "visibility": """COPY platform.visibility_progress
      (placement_bucket,tenant_id,generation_id,item_id,projection_revision,canonical_revision,
       incarnation,materialization_hash,document_hash,visible_at) FROM STDIN""",
}


def copy_rows(cursor, query: str, rows: list[tuple]) -> None:
    with cursor.copy(query) as writer:
        for row in rows:
            writer.write_row(row)


def check_counts(admin, engine, fixture: dict, expected_count: int | None = None) -> dict:
    index = fixture["index_name"]
    engine.refresh(index)
    with admin.connect() as connection:
        counts = dict(
            connection.execute(
                text("""SELECT
              (SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t AND lifecycle='active') AS canonical_active,
              (SELECT count(*) FROM platform.item_materialization WHERE tenant_id=:t AND indexing_state='indexed') AS materialized_indexed,
              (SELECT count(*) FROM platform.index_progress WHERE tenant_id=:t AND generation_id=:g) AS index_progress,
              (SELECT count(*) FROM platform.visibility_progress WHERE tenant_id=:t AND generation_id=:g) AS visibility_progress
            """),
                {"t": fixture["tenant_id"], "g": fixture["generation_id"]},
            )
            .mappings()
            .one()
        )
    response = engine.request(
        "POST",
        f"/{index}/_count",
        json={
            "query": {
                "bool": {
                    "filter": [
                        {"term": {"tenant_id": fixture["tenant_id"]}},
                        {"term": {"searchable": True}},
                    ]
                }
            }
        },
    )
    response.raise_for_status()
    payload = response.json()
    if payload["_shards"]["failed"] != 0:
        raise RuntimeError("Owned search engine returned an incomplete count")
    counts["engine_active"] = payload["count"]
    if set(counts.values()) != {CATALOG_SIZE if expected_count is None else expected_count}:
        raise RuntimeError(f"Active catalog and serving proof counts disagree: {counts}")
    return counts


def run(args: argparse.Namespace) -> None:
    started = time.monotonic()
    settings = Settings()
    check_origins(args, settings)
    directory = args.directory
    sample_path = directory / "sample.json"
    anchor_path = directory / "anchor-snapshot.json"
    credential_path = directory / "customer.json"
    snapshot_path = directory / "snapshot.json"
    if snapshot_path.exists():
        raise ValueError("A finished large-catalog manifest already exists")
    anchors = select(args.csv)
    products = select_products(args.csv, anchors, getattr(args, "products", CATALOG_SIZE))
    preserve_catalog = getattr(args, "preserve_catalog", False)
    references = None
    if preserve_catalog:
        from qualification.relevance.category_evidence import enrich_products

        products = enrich_products(args.csv, products)
        anchor_ids = {p["item_id"] for p in anchors}
        anchors = [p for p in products if p["item_id"] in anchor_ids]
    if args.resume:
        if json.loads(sample_path.read_bytes()) != products:
            raise ValueError("Resumed catalog selection differs from the owned sample")
        anchor = json.loads(anchor_path.read_bytes())
    else:
        write_json(sample_path, products, private=True, initial=True)
        print(
            f"Selected {len(products):,} listings including {len(anchors):,} anchors.", flush=True
        )
        anchor = import_snapshot(
            anchors, args.api, args.database, credential_path, preserve_catalog=preserve_catalog
        )
        write_json(anchor_path, anchor, private=True, initial=True)
        print(
            "Prepaid anchor catalog and its active generation passed the content audit.", flush=True
        )
    credential = json.loads(credential_path.read_bytes())
    if credential["credential_kind"] != "customer" or any(
        credential[field] != anchor[field] for field in ("tenant_id", "source_id")
    ):
        raise ValueError("Anchor manifest owner does not match the prepaid credential")
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    try:
        with (
            closing(OpenSearch(settings)) as engine,
            httpx.Client(base_url=args.api, trust_env=False) as client,
        ):
            authority = bind_fixture(admin, engine, credential, anchor, args.database)
            api = Api(client, settings, time.monotonic() + 3600)
            if args.resume:
                login = api.request(
                    "POST",
                    "/v1/auth/login",
                    {field: credential[field] for field in ("email", "password")},
                )
                if login["account"]["tenant_id"] != credential["tenant_id"]:
                    raise ValueError("Resumed login changed the owned prepaid account")
                credential.update(
                    access_token=login["access_token"], refresh_token=login["refresh_token"]
                )
                write_json(credential_path, credential, private=True)
            scope = api.request("GET", "/v1/canonical/owned-item-scope", credential=credential)
            if (scope["tenant_id"], scope["source_id"]) != (
                anchor["tenant_id"],
                anchor["source_id"],
            ):
                raise ValueError("Live API does not match the owned fixture")
            pump = WorkerPump(worker, engine, settings, api)
            brands = prepare_brands(admin, api, pump, credential, products)
            if preserve_catalog:
                from qualification.relevance.category_evidence import prepare_references

                references = prepare_references(
                    api, credential, products, existing=anchor.get("category_references")
                )
                pump.drain(credential["tenant_id"])
            anchor_ids = {product["item_id"] for product in anchors}
            extras = [product for product in products if product["item_id"] not in anchor_ids]
            print(
                f"Active brand references ready. Appending {len(extras):,} serving products.",
                flush=True,
            )
            append_products(admin, engine, anchor, authority, extras, brands, categories=references)
            counts = check_counts(admin, engine, anchor, len(products))
            write_json(credential_path, credential, private=True)
        with sample_path.open("rb") as sample:
            sample_sha256 = hashlib.file_digest(sample, "sha256").hexdigest()
        result = anchor | {
            "catalog_products": len(products),
            "sample_sha256": sample_sha256,
            "index_uuid": authority["index_uuid"],
            "catalog_counts": counts,
            "anchor_products": len(anchors),
            "indexed_brand_count": len(brands),
            "products_with_brand_reference": sum(
                product["brand"] in brands for product in products
            ),
            "fixture_preparation_elapsed_seconds": time.monotonic() - started,
            "preserve_catalog": preserve_catalog,
            **({"category_references": references} if preserve_catalog else {}),
        }
        write_json(snapshot_path, result, private=True)
        print(json.dumps(counts, sort_keys=True), flush=True)
    finally:
        admin.dispose()
        worker.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--api", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--products", type=int, default=CATALOG_SIZE)
    parser.add_argument("--preserve-catalog", action="store_true")
    args = parser.parse_args()
    if not 1000 <= args.products <= 200_000:
        parser.error("--products must be between 1000 and 200000")
    args.directory.mkdir(mode=0o700, exist_ok=True)
    if args.directory.is_symlink() or args.directory.stat().st_mode & 0o077:
        raise ValueError("Use a private, owned output directory with mode 0700")
    with (args.directory / ".import.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)


if __name__ == "__main__":
    main()
