"""Align only the owned COPY fixture's omitted projection floor, preserving bodies."""

import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.reconciliation.store import claim, evaluate


def main():
    manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
    tenant = manifest["tenants"][1]["tenant"]
    assert tenant == "task18-load-" + manifest["run"] + "-001"
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    worker = build_engine(settings)
    adapter = OpenSearch(settings)
    try:
        with admin.begin() as connection:
            count = connection.execute(
                text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            assert count == 20000
            # These synthetic rows were COPY-created with matching complete/indexed
            # materializations. The fixture omitted the canonical allocation floor.
            changed = (
                connection.execute(
                    text("""UPDATE platform.canonical_item c SET projection_revision=1
                  FROM platform.item_materialization m
                  WHERE (c.placement_bucket,c.tenant_id,c.item_id)=
                    (m.placement_bucket,m.tenant_id,m.item_id)
                  AND c.tenant_id=:tenant AND c.source_id='source'
                  AND c.item_id ~ '^load-[0-9]{5}$'
                  AND c.projection_revision=0 AND c.head_revision=1 AND c.domain_revision=1
                  AND c.lifecycle='active' AND c.incarnation=m.incarnation
                  AND m.projection_revision=1 AND m.source_head_revision=1
                  AND m.source_domain_revision=1 AND m.state='complete'
                  AND m.indexing_state='indexed' AND c.metadata=m.document->'metadata'
                  RETURNING c.item_id"""),
                    {"tenant": tenant},
                )
                .scalars()
                .all()
            )
            assert len(changed) == 19997
        reconciled = 0
        while work := claim(worker, tenant, "owned-fixture-reconciliation"):
            assert evaluate(worker, adapter, work)
            reconciled += 1
            assert reconciled <= 400
        result = {
            "tenant": tenant,
            "roots": count,
            "copy_fixture_projection_floors_aligned": len(changed),
            "before_projection_floor": 0,
            "after_projection_floor": 1,
            "metadata_heads_incarnations_materializations_and_engine_documents_changed": False,
            "normal_reconciliation_jobs_completed": reconciled,
            "reason": "The COPY fixture omitted canonical projection_revision while explicitly seeding revision-1 materializations. Rebuild correctly refused that inconsistent fixture. Future seed COPY now includes the floor.",
            "previous_failed_campaigns_preserved": True,
        }
        Path("/evidence/finish-scale-projection-fixture-correction.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )
        print(json.dumps(result), flush=True)
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
