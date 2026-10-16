"""Read-only nested proof plans; compare the same query with a derived bucket."""

import argparse
import time

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    output = "focused-proof-plan-" + args.label + ".json"
    assert not (ROOT / output).exists()
    engine = admin_engine()
    reports = []
    try:
        for customer in load_state()["customers"]:
            with (
                engine.connect().execution_options(isolation_level="REPEATABLE READ") as c,
                c.begin(),
            ):
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='20s'"))
                valid = c.execute(
                    text("SELECT platform.authenticate_source_context(:t,:s,:p,:v)"),
                    {
                        "t": customer["tenant"],
                        "s": customer["source"],
                        "p": customer["principal"],
                        "v": customer["credential_version"],
                    },
                ).scalar_one()
                assert valid
                owner = c.execute(
                    text(
                        "SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid='platform.search_candidate_proofs(text,uuid,text[])'::regprocedure"
                    )
                ).scalar_one()
                assert owner == "search_admin", (
                    "Raw plan role must match the authority function owner"
                )
                parameters = dict(
                    c.execute(
                        text(
                            "SELECT t.placement_bucket AS bucket,g.generation_id AS generation FROM platform.tenant t JOIN platform.search_generation g USING(tenant_id) WHERE t.tenant_id=:t AND g.state='active'"
                        ),
                        {"t": customer["tenant"]},
                    )
                    .mappings()
                    .one()
                )
                parameters["tenant"] = customer["tenant"]
                parameters["items"] = list(
                    c.execute(
                        text(
                            'SELECT c.item_id FROM platform.canonical_item c JOIN platform.visibility_progress v USING(placement_bucket,tenant_id,item_id) WHERE c.tenant_id=:t AND v.generation_id=:g AND c.head_revision=v.canonical_revision ORDER BY c.item_id COLLATE "C" LIMIT 100'
                        ),
                        {"t": customer["tenant"], "g": parameters["generation"]},
                    ).scalars()
                )
                assert len(parameters["items"]) == 100
                sql = """SELECT v.item_id,v.projection_revision,v.canonical_revision,v.incarnation,
            v.materialization_hash,c.metadata->>'title' AS title FROM platform.visibility_progress v
            JOIN platform.canonical_item c USING(placement_bucket,tenant_id,item_id)
            JOIN platform.search_generation g USING(placement_bucket,tenant_id,generation_id)
            WHERE v.tenant_id=:tenant AND v.generation_id=:generation AND v.item_id=ANY(CAST(:items AS text[]))
              AND c.lifecycle='active' AND c.incarnation=v.incarnation AND c.head_revision=v.canonical_revision"""
                old_rows = [
                    dict(r)
                    for r in c.execute(
                        text(
                            "SELECT * FROM platform.search_candidate_proofs(:tenant,:generation,CAST(:items AS text[]))"
                        ),
                        parameters,
                    ).mappings()
                ]
                variants = []
                for scoped in (False, True):
                    query = sql + (" AND v.placement_bucket=:bucket" if scoped else "")
                    rows = [dict(r) for r in c.execute(text(query), parameters).mappings()]
                    assert sorted(rows, key=lambda r: r["item_id"]) == sorted(
                        old_rows, key=lambda r: r["item_id"]
                    )
                    began = time.perf_counter()
                    plan = c.execute(
                        text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + query), parameters
                    ).scalar_one()
                    variants.append(
                        {
                            "bucket_predicate": scoped,
                            "client_ms": (time.perf_counter() - began) * 1000,
                            "plan": plan,
                        }
                    )
                # Actual function timings include the existing authority checks.
                durations = []
                for _ in range(5):
                    began = time.perf_counter()
                    observed = (
                        c.execute(
                            text(
                                "SELECT * FROM platform.search_candidate_proofs(:tenant,:generation,CAST(:items AS text[]))"
                            ),
                            parameters,
                        )
                        .mappings()
                        .all()
                    )
                    assert len(observed) == len(old_rows)
                    durations.append((time.perf_counter() - began) * 1000)
                reports.append(
                    {
                        "tenant": customer["tenant"],
                        "function_owner": owner,
                        "scope": "Same REPEATABLE READ snapshot,100 actual visible inputs; raw SQL same effective owner as SECURITY DEFINER. Custom raw plans are diagnostic, not generic PL/pgSQL or HTTP qualification.",
                        "plans": variants,
                        "actual_function_client_ms": durations,
                        "input_count": 100,
                        "returned_count": len(old_rows),
                    }
                )
            save(output, reports)
    finally:
        engine.dispose()
    print(
        [
            {
                "tenant": r["tenant"],
                "plans": [
                    {"bucket": v["bucket_predicate"], "ms": v["plan"][0]["Execution Time"]}
                    for v in r["plans"]
                ],
                "actual_ms": r["actual_function_client_ms"],
            }
            for r in reports
        ],
        flush=True,
    )


if __name__ == "__main__":
    main()
