"""Build and reload P5 profiles from an owned, fully audited indexed fixture."""

import argparse
import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url

from qualification.relevance.category_evidence import audit_coverage, audit_taxonomy, direct_ids
from qualification.relevance.import_large_public_catalog import bind_fixture
from scripts.build_experiment_fixture import write_json
from search_platform.category_intelligence.contracts import (
    CatalogScope,
    CategoryNode,
    TaxonomySnapshot,
    fingerprint,
)
from search_platform.category_intelligence.profile_store import (
    load_profile_bundle,
    write_profile_bundle,
)
from search_platform.category_intelligence.profiles import (
    ProfileAttribute,
    ProfileProduct,
    build_profiles,
)
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch


def products(
    connection: Connection, scope: CatalogScope, bucket: int, selected: list[dict[str, Any]]
) -> Iterator[ProfileProduct]:
    expected = {p["item_id"]: p for p in selected}
    ids = sorted(expected)
    query = text("""
        SELECT c.item_id,c.tenant_id,c.source_id,m.document,m.content_hash
        FROM platform.canonical_item c
        JOIN platform.item_materialization m
          ON m.placement_bucket=c.placement_bucket AND m.tenant_id=c.tenant_id AND m.item_id=c.item_id
        JOIN platform.index_progress i
          ON i.placement_bucket=c.placement_bucket AND i.tenant_id=c.tenant_id AND i.item_id=c.item_id AND i.generation_id=:generation
        JOIN platform.visibility_progress v
          ON v.placement_bucket=c.placement_bucket AND v.tenant_id=c.tenant_id AND v.item_id=c.item_id AND v.generation_id=:generation
        WHERE c.placement_bucket=:bucket AND c.tenant_id=:tenant
          AND c.item_id=ANY(:ids) AND c.source_id=ANY(:sources) AND c.lifecycle='active'
          AND m.state='complete' AND m.indexing_state='indexed'
          AND (m.incarnation,m.source_head_revision,m.source_domain_revision,m.projection_revision)
             =(c.incarnation,c.head_revision,c.domain_revision,c.projection_revision)
          AND (i.incarnation,i.canonical_revision,i.projection_revision,i.materialization_hash)
             =(c.incarnation,c.head_revision,c.projection_revision,m.content_hash)
          AND (v.incarnation,v.canonical_revision,v.projection_revision,v.materialization_hash)
             =(c.incarnation,c.head_revision,c.projection_revision,m.content_hash)
    """)
    parameters = {
        "tenant": scope.tenant_id,
        "sources": list(scope.source_ids),
        "generation": scope.generation_id,
        "bucket": bucket,
    }
    count = connection.execute(
        text("""SELECT count(*) FROM platform.canonical_item
        WHERE placement_bucket=:bucket AND tenant_id=:tenant AND lifecycle='active'"""),
        parameters,
    ).scalar_one()
    if count != len(ids):
        raise ValueError("Fixture membership changed before profile export")
    for start in range(0, len(ids), 500):
        batch = ids[start : start + 500]
        rows = connection.execute(query, parameters | {"ids": batch}).mappings().all()
        if {r["item_id"] for r in rows} != set(batch) or len(rows) != len(batch):
            raise ValueError("Profile export is missing current indexed proof")
        for row in rows:
            if fingerprint(row["document"]) != row["content_hash"]:
                raise ValueError("Materialized product content hash changed")
            material = row["document"]
            catalog = material["catalog"]
            sample = expected[row["item_id"]]
            if (
                material["metadata"]["title"] != sample["title"]
                or catalog.get("identifiers", []) != sample["identifiers"]
                or catalog.get("category_direct_ids", []) != direct_ids(sample)
                or catalog.get("attributes", []) != sample["source_attributes"]
            ):
                raise ValueError("Profile export differs from the frozen source sample")
            attributes = []
            for value in catalog.get("attributes", []):
                if value["kind"] == "text":
                    labels = (value["text"],)
                elif value["kind"] == "categorical":
                    labels = tuple(value.get("labels", []))
                else:
                    continue
                if labels:
                    attributes.append(ProfileAttribute(key=value["key"], values=labels))
            if "brand_name" in catalog and not any(a.key == "brand" for a in attributes):
                attributes.append(ProfileAttribute(key="brand", values=(catalog["brand_name"],)))
            yield ProfileProduct(
                tenant_id=row["tenant_id"],
                source_id=row["source_id"],
                generation_id=scope.generation_id,
                item_id=row["item_id"],
                title=material["metadata"]["title"],
                category_ids=tuple(catalog.get("category_direct_ids", [])),
                attributes=tuple(attributes),
            )
        if start % 5000 == 0 or start + 500 >= len(ids):
            print(
                f"Exported {min(start + 500, len(ids)):,}/{len(ids):,} indexed products.",
                flush=True,
            )


def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = Settings()
    url = make_url(os.environ["TEST_ADMIN_URL"])
    origin = urlsplit(settings.opensearch_url)
    if (
        url.database != args.database
        or url.host != "127.0.0.1"
        or not url.port
        or not args.database.startswith("diag_phase2_")
        or origin.hostname != "127.0.0.1"
    ):
        raise ValueError("Use the explicit owned loopback fixture database and engine")
    if any(
        getattr(settings, name, False)
        for name in (
            "search_hybrid_enabled",
            "search_hybrid_worker_enabled",
            "search_hybrid_vector_enabled",
            "search_hybrid_query_enabled",
            "search_hybrid_public_enabled",
        )
    ):
        raise ValueError("Keep the hybrid enable switches off")
    if args.output.exists():
        raise ValueError("Use a new private output directory")
    fixture = json.loads((args.fixture / "snapshot.json").read_bytes())
    sample_path = args.fixture / "sample.json"
    with sample_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != fixture["sample_sha256"]:
            raise ValueError("Fixture sample changed since import")
    if not fixture.get("preserve_catalog"):
        raise ValueError("Profile qualification requires the source-preserving fixture")
    selected = json.loads(sample_path.read_bytes())
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with closing(OpenSearch(settings)) as engine:
            authority = bind_fixture(admin, engine, fixture, fixture, args.database)
            if authority["index_uuid"] != fixture["index_uuid"]:
                raise ValueError("Fixture engine identity changed")
            audit_coverage(admin, engine, fixture, selected, preserved=True)
            audit_taxonomy(admin, fixture, selected)
            print("Source catalog and indexed evidence audit passed.", flush=True)
        with admin.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                generation = connection.execute(
                    text("""SELECT version,epoch FROM platform.search_generation
                    WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"""),
                    {"tenant": fixture["tenant_id"], "generation": UUID(fixture["generation_id"])},
                ).one()
                scope = CatalogScope(
                    tenant_id=fixture["tenant_id"],
                    source_ids=(fixture["source_id"],),
                    generation_id=UUID(fixture["generation_id"]),
                    generation_version=generation.version,
                    generation_epoch=generation.epoch,
                )
                nodes = (
                    connection.execute(
                        text("""SELECT i.entity_id,i.source_id,i.incarnation,i.head_revision,c.name,c.taxonomy,c.parent
                    FROM platform.catalog_identity i JOIN platform.catalog_category c USING(tenant_id,source_id,entity_type,entity_id)
                    WHERE i.tenant_id=:tenant AND i.source_id=:source AND i.entity_type='category' AND i.lifecycle='active'
                    ORDER BY i.entity_id"""),
                        {"tenant": scope.tenant_id, "source": fixture["source_id"]},
                    )
                    .mappings()
                    .all()
                )
                taxonomy = TaxonomySnapshot(
                    tenant_id=scope.tenant_id,
                    source_ids=scope.source_ids,
                    revision="fixture-taxonomy-1",
                    nodes=tuple(
                        CategoryNode(
                            category_id=r["entity_id"],
                            source_id=r["source_id"],
                            taxonomy_id=r["taxonomy"]["id"],
                            incarnation=r["incarnation"],
                            head_revision=r["head_revision"],
                            label=r["name"],
                            parent_id=r["parent"]["id"] if r["parent"] else None,
                        )
                        for r in nodes
                    ),
                )
                catalog = build_profiles(
                    scope,
                    taxonomy,
                    products(connection, scope, authority["placement_bucket"], selected),
                    corpus_revision=fixture["sample_sha256"],
                    revision="fixture-profiles-1",
                )
        if catalog.artifact.products != len(selected):
            raise ValueError("Indexed proof export did not cover every fixture product")
        cold = build_profiles(
            scope, taxonomy, (), corpus_revision="names-only-1", revision="names-only-profiles-1"
        )
        args.output.mkdir(mode=0o700)
        result = {"schema_version": "1.0", "fixture_sample_sha256": fixture["sample_sha256"]}
        for name, profiles in (("catalog", catalog), ("names-only", cold)):
            write_profile_bundle(args.output / name, profiles)
            restored = load_profile_bundle(args.output / name, profiles.snapshot.binding)
            rebuilt = None
            if name == "names-only":
                rebuilt = build_profiles(
                    scope,
                    taxonomy,
                    (),
                    corpus_revision="names-only-1",
                    revision="names-only-profiles-1",
                )
                if rebuilt.snapshot.binding != profiles.snapshot.binding:
                    raise ValueError("Names-only build was not deterministic")
            result[name] = {
                "products": restored.artifact.products,
                "labeled_products": restored.artifact.labeled_products,
                "profiles": len(restored.artifact.profiles),
                "brands": len(restored.artifact.brands or ()),
                "measured_terms": len(restored.artifact.measured_terms or ()),
                "title_phrases": len(restored.artifact.title_phrases or ()),
                "profiles_with_product_evidence": sum(
                    p.subtree_products > 0 for p in restored.artifact.profiles
                ),
                "terms": sum(len(p.terms) for p in restored.artifact.profiles),
                "examples": sum(len(p.examples) for p in restored.artifact.profiles),
                "binding": restored.snapshot.binding.model_dump(mode="json"),
                "artifact_sha256": restored.snapshot.profiles.artifact_sha256,
                "artifact_bytes": (args.output / name / "profiles.json").stat().st_size,
                "loaded": True,
            }
        write_json(args.output / "summary.json", result, private=True, initial=True)
        return result
    finally:
        admin.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", required=True)
    result = run(parser.parse_args())
    print(json.dumps({key: result[key] for key in ("catalog", "names-only")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
