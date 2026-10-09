"""Privileged offline reconstruction of a lost active managed search index.

Stop writers/connectors before running with the migration/operator database role.
Admission remains closed until a separately validated serving transition and
explicit operator reopening. Partial reconstruction is resumable by exact external
versions and immutable compiled ownership; it never changes serving authority.
"""

import argparse
import json
from typing import Any

from sqlalchemy import Engine, create_engine, text

from search_platform.catalog.projection import assemble
from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import convert
from search_platform.indexing.store import lock_resource, lock_tenant
from search_platform.infrastructure.opensearch import OpenSearch


def reconstruct(engine: Engine, adapter: OpenSearch, tenant: str) -> dict[str, Any]:
    with engine.begin() as connection:
        privileged = connection.execute(
            text("""SELECT rolsuper OR rolbypassrls
          FROM pg_roles WHERE rolname=current_user""")
        ).scalar_one()
        if not privileged:
            raise ValueError("Privileged offline restore role required")
        count = connection.execute(
            text("""INSERT INTO platform.source_search_policy
          (tenant_id,source_id,admitted,reason)
          SELECT tenant_id,source_id,false,'offline canonical search reconstruction'
          FROM platform.source_registration WHERE tenant_id=:tenant
          ON CONFLICT(tenant_id,source_id) DO UPDATE SET admitted=false,
          reason=excluded.reason,updated_at=clock_timestamp() RETURNING source_id"""),
            {"tenant": tenant},
        ).all()
        if not count:
            raise ValueError("Restore tenant not registered")
    with engine.execution_options(isolation_level="REPEATABLE READ").begin() as connection:
        lock_tenant(connection, tenant)
        connection.execute(
            text("""SELECT scope_id FROM platform.ownership_scope
          WHERE tenant_id=:tenant ORDER BY source_id,scope_id FOR UPDATE"""),
            {"tenant": tenant},
        )
        generation = (
            connection.execute(
                text("""SELECT * FROM platform.search_generation
          WHERE tenant_id=:tenant AND state='active'"""),
                {"tenant": tenant},
            )
            .mappings()
            .one()
        )
        if generation["generation_plan_id"] is None:
            raise ValueError("Managed generation required for compiled reconstruction")
        lock_resource(connection, generation["generation_id"], shared=False)
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        expected = construction_body(
            artifact, compiled_index_construction._ownership(generation, contract_digest(artifact))
        )
        name = str(generation["physical_index"])
        if adapter.request("HEAD", "/" + name).status_code == 404:
            adapter.create_compiled(name, expected)
        else:
            adapter.verify_compiled(name, expected, require_empty=False)
        cursor = ""
        rebuilt = 0
        while True:
            rows = (
                connection.execute(
                    text("""SELECT c.*,m.document,m.content_hash,
              m.projection_revision,m.source_head_revision,m.source_domain_revision,
              m.incarnation AS projected_incarnation FROM platform.canonical_item c
              LEFT JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
              WHERE c.tenant_id=:tenant AND c.item_id COLLATE "C">:cursor COLLATE "C"
              ORDER BY c.item_id COLLATE "C" LIMIT 100"""),
                    {"tenant": tenant, "cursor": cursor},
                )
                .mappings()
                .all()
            )
            if not rows:
                break
            for row in rows:
                if (
                    row["document"] is None
                    or row["source_head_revision"] != row["head_revision"]
                    or row["projected_incarnation"] != row["incarnation"]
                    or row["source_domain_revision"] != row["domain_revision"]
                    or (row["document"].get("catalog") or {}) != assemble(connection, row)
                ):
                    raise ValueError("Canonical projections must converge before reconstruction")
                document = convert(
                    row["document"],
                    tenant,
                    row["item_id"],
                    row["incarnation"],
                    row["head_revision"],
                    row["projection_revision"],
                    row["content_hash"],
                    include_catalog=artifact.index_contract.schema_version.startswith(
                        "catalog-index-"
                    ),
                    source_id=row["source_id"],
                    catalog_schema=artifact.index_contract.schema_version,
                    grouping=None
                    if artifact.grouping is None
                    else artifact.grouping.model_dump(mode="json"),
                )
                adapter.write_compiled(name, document, expected)
                rebuilt += 1
            cursor = rows[-1]["item_id"]
        adapter.refresh(name)
        adapter.verify_compiled(name, expected, require_empty=False)
        response = adapter.request("GET", "/" + name + "/_count")
        if response.status_code != 200 or response.json().get("count") != rebuilt:
            raise ValueError("Reconstructed generation count mismatch")
        return {
            "tenant": tenant,
            "generation": str(generation["generation_id"]),
            "documents": rebuilt,
            "admission": "closed",
            "authority": "unchanged",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant")
    args = parser.parse_args()
    settings = Settings()
    engine = create_engine(settings.database_url.get_secret_value())
    adapter = OpenSearch(settings)
    try:
        print(json.dumps(reconstruct(engine, adapter, args.tenant)))
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
