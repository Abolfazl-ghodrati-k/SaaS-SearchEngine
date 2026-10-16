"""Compare client round trips while retaining the same bounded authority calls."""

import argparse
import time

from common import ROOT, admin_engine, load_state, save, token
from sqlalchemy import event, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.search.profile import _candidate_proofs
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def reference(connection, tenant, generation, hits, batch_size):
    result = {}
    for offset in range(0, len(hits), batch_size):
        batch = hits[offset : offset + batch_size]
        rows = connection.execute(
            text("""SELECT v.*,p.source_id,p.catalog,p.dependencies_current
          FROM platform.search_candidate_proofs(:tenant,:generation,CAST(:items AS text[])) v
          LEFT JOIN platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[])) p USING(item_id)"""),
            {"tenant": tenant, "generation": generation, "items": [h["item_id"] for h in batch]},
        ).mappings()
        result.update({row["item_id"]: row for row in rows})
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    assert not (ROOT / f"proof-roundtrip-{args.label}.json").exists()
    settings = Settings()
    runtime, admin = build_engine(settings), admin_engine()
    reports, plans = [], []
    calls = []

    def capture(connection, cursor, statement, parameters, context, many):
        calls.append((statement, parameters))

    event.listen(runtime, "before_cursor_execute", capture)
    try:
        for customer in load_state()["customers"]:
            tenant = customer["tenant"]
            with admin.connect() as c:
                generation = c.execute(
                    text(
                        "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                    ),
                    {"tenant": tenant},
                ).scalar_one()
                ids = (
                    c.execute(
                        text("""SELECT c.item_id FROM platform.canonical_item c
                  JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
                  JOIN platform.visibility_progress v USING(placement_bucket,tenant_id,item_id)
                  WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'
                    AND v.generation_id=:generation AND c.head_revision=m.source_head_revision
                    AND c.incarnation=m.incarnation AND v.canonical_revision=c.head_revision
                    AND v.projection_revision=m.projection_revision AND v.materialization_hash=m.content_hash
                  ORDER BY c.item_id COLLATE "C" LIMIT 500"""),
                        {"tenant": tenant, "source": customer["source"], "generation": generation},
                    )
                    .scalars()
                    .all()
                )
            assert len(ids) == 500
            hits = [{"item_id": identifier, "rich_digest": "diagnostic"} for identifier in ids]
            claims = verify_bearer("Bearer " + token(customer), settings)
            with authenticated_transaction(
                runtime.execution_options(isolation_level="REPEATABLE READ"), claims, compact=True
            ) as (c, _):
                for batch_size in (25, 50, 100):
                    expected = reference(c, tenant, generation, hits, batch_size)
                    assert set(expected) == set(ids)
                    for repeat in range(args.repeats):
                        # Alternate order to avoid always assigning warmed buffers
                        # to one implementation. No HTTP/load acceptance claim.
                        modes = (
                            ("individual", "combined")
                            if repeat % 2 == 0
                            else ("combined", "individual")
                        )
                        for mode in modes:
                            calls.clear()
                            began = time.perf_counter()
                            actual = (reference if mode == "individual" else _candidate_proofs)(
                                c, tenant, generation, hits, batch_size
                            )
                            elapsed = (time.perf_counter() - began) * 1000
                            assert actual == expected
                            reports.append(
                                {
                                    "tenant": tenant,
                                    "mode": mode,
                                    "repeat": repeat,
                                    "proof_batch_size": batch_size,
                                    "input_rows": len(hits),
                                    "returned_proof_rows": len(actual),
                                    "sql_round_trips": len(calls),
                                    "client_wall_ms": elapsed,
                                }
                            )
                            if mode == "combined" and repeat == 0:
                                statement, parameters = calls[0]
                                plan = c.exec_driver_sql(
                                    "EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement,
                                    parameters,
                                ).scalar_one()
                                plans.append(
                                    {
                                        "tenant": tenant,
                                        "proof_batch_size": batch_size,
                                        "role": c.execute(text("SELECT current_user")).scalar_one(),
                                        "plan": plan,
                                    }
                                )
        save(
            f"proof-roundtrip-{args.label}.json",
            {
                "reports": reports,
                "plans": plans,
                "scope": "500 stable visible IDs; exact proof equivalence in authenticated repeatable-read; diagnostic while S2 converges, excludes OpenSearch/HTTP/cursor/aggregation",
            },
        )
        print({"runs": len(reports), "identical_proofs": True, "label": args.label}, flush=True)
    finally:
        event.remove(runtime, "before_cursor_execute", capture)
        runtime.dispose()
        admin.dispose()


if __name__ == "__main__":
    main()
