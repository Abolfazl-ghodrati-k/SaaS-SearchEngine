"""Read-only diagnosis of canonical oracle query plans on owned pilot data."""

import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text

from search_platform.catalog.projection import assemble


def main():
    state = json.loads(Path(os.environ["PLAN_STATE"]).read_text())
    tenant = state["customers"][0]["tenant"]
    assert tenant.startswith("pilot-" + state["run_id"] + "-")
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    try:
        with engine.begin() as c:
            c.execute(text("SET TRANSACTION READ ONLY"))
            c.execute(text("SET LOCAL statement_timeout='120s'"))
            bucket = c.execute(
                text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t"),
                {"t": tenant},
            ).scalar_one()
            plans = {}
            for label, scope in (
                ("tenant_only", ""),
                ("tenant_and_bucket", "AND c.placement_bucket=:b"),
            ):
                plans[label] = c.execute(
                    text(
                        """EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON)
                  SELECT c.*,m.document AS material_document,m.content_hash,
                    m.incarnation AS material_incarnation,m.source_head_revision,
                    m.projection_revision AS material_projection_revision
                  FROM platform.canonical_item c LEFT JOIN platform.item_materialization m
                    USING(placement_bucket,tenant_id,item_id)
                  WHERE c.tenant_id=:t """
                        + scope
                        + """ AND c.item_id COLLATE "C">:cursor
                  ORDER BY c.item_id COLLATE "C" LIMIT 100"""
                    ),
                    {"t": tenant, "b": bucket, "cursor": ""},
                ).scalar_one()
            item = (
                c.execute(
                    text(
                        "SELECT * FROM platform.canonical_item WHERE tenant_id=:t AND lifecycle='active' LIMIT 1"
                    ),
                    {"t": tenant},
                )
                .mappings()
                .one()
            )
            assembly = []

            class Observe:
                def execute(self, statement, parameters):
                    query_plan = c.execute(
                        text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + str(statement)), parameters
                    ).scalar_one()
                    assembly.append({"sql": str(statement), "plan": query_plan})
                    return c.execute(statement, parameters)

            assemble(Observe(), item)
            print(json.dumps({"tenant": tenant, "plans": plans, "assembly": assembly}), flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
