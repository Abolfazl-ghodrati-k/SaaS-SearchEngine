"""Compare equivalent private cursor read policies inside a rolled-back transaction."""

import argparse
import hashlib
import statistics
from pathlib import Path

from common import API, ROOT, admin_engine, load_state, save
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.search.exact_snapshot import decode
from search_platform.search.profile import _same_json

SCOPED_POLICY = """tenant_id=current_setting('app.tenant_id',true)
  AND source_id=current_setting('app.source_id',true)
  AND token_hash IN(SELECT s.token_hash FROM platform.exact_search_snapshot s
    WHERE s.tenant_id=current_setting('app.tenant_id',true)
      AND s.source_id=current_setting('app.source_id',true)
      AND s.principal_id=current_setting('app.principal_id',true)
      AND s.credential_version=NULLIF(current_setting('app.credential_version',true),'')::bigint)"""
READ = (
    "SELECT proof FROM platform.exact_search_snapshot_item WHERE token_hash=:token ORDER BY ordinal"
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=4)
    args = parser.parse_args()
    assert args.repeats > 0 and ROOT.name == "remediation"
    path = ROOT / f"snapshot-policy-{args.label}.json"
    assert not path.exists()
    settings = Settings()
    engine = admin_engine()
    report = {
        "scope": "Isolated read-policy diagnostic; DDL and reads share one rolled-back transaction; no public performance gate claim",
        "candidate_policy": SCOPED_POLICY,
        "tenants": [],
    }
    try:
        for customer in load_state()["customers"]:
            api = API(customer)
            cursor = None
            try:
                result = api.search(
                    {
                        "q": "کالای نمونه آزمونرتبه افزوده A55",
                        "size": 50,
                        "sort": {"field": "identifier", "direction": "asc"},
                    }
                )
                assert result["item_total"] == 5000 and result["total_relation"] == "exact"
                cursor = result["next_cursor"]
                assert cursor
                token_hash, _, _ = decode(cursor, settings)
                samples = []
                with engine.connect() as c:
                    transaction = c.begin()
                    try:
                        assert c.execute(text("SELECT current_database()")).scalar_one() == "search"
                        original = c.execute(
                            text("""SELECT pg_get_expr(polqual,polrelid) FROM pg_policy
                              WHERE polname='exact_item_read'
                                AND polrelid='platform.exact_search_snapshot_item'::regclass""")
                        ).scalar_one()
                        for repeat in range(args.repeats):
                            kinds = (
                                ("before", "candidate")
                                if repeat % 2 == 0
                                else ("candidate", "before")
                            )
                            values = {}
                            for kind in kinds:
                                policy = original if kind == "before" else SCOPED_POLICY
                                c.execute(
                                    text(
                                        "ALTER POLICY exact_item_read ON platform.exact_search_snapshot_item USING ("
                                        + policy
                                        + ")"
                                    )
                                )
                                c.execute(text("SET LOCAL ROLE search_app"))
                                assert c.execute(
                                    text(
                                        "SELECT platform.authenticate_source_context(:tenant,:source,:principal,:version)"
                                    ),
                                    {
                                        "tenant": customer["tenant"],
                                        "source": customer["source"],
                                        "principal": customer["principal"],
                                        "version": customer["credential_version"],
                                    },
                                ).scalar_one()
                                plan = c.execute(
                                    text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + READ),
                                    {"token": token_hash},
                                ).scalar_one()
                                values[kind] = list(
                                    c.execute(text(READ), {"token": token_hash}).scalars()
                                )
                                assert len(values[kind]) == 5000
                                samples.append({"repeat": repeat, "kind": kind, "plan": plan[0]})
                                c.execute(text("RESET ROLE"))
                            assert _same_json(values["before"], values["candidate"])
                    finally:
                        transaction.rollback()
                    restored = c.execute(
                        text("""SELECT pg_get_expr(polqual,polrelid) FROM pg_policy
                          WHERE polname='exact_item_read'
                            AND polrelid='platform.exact_search_snapshot_item'::regclass""")
                    ).scalar_one()
                    assert restored == original
                report["tenants"].append(
                    {
                        "tenant": customer["tenant"],
                        "rows": 5000,
                        "original_policy": original,
                        "typed_proof_equivalence": True,
                        "policy_rollback_verified": True,
                        "samples": samples,
                        "median_execution_ms": {
                            kind: statistics.median(
                                s["plan"]["Execution Time"] for s in samples if s["kind"] == kind
                            )
                            for kind in ("before", "candidate")
                        },
                    }
                )
            finally:
                if cursor:
                    api.post("/v1/search/cursors/release", {"cursor": cursor}, statuses=(204,))
                api.client.close()
        report["helper_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        save(path.name, report)
        print(
            {
                "tenants": [
                    {
                        k: v
                        for k, v in r.items()
                        if k
                        in ("tenant", "rows", "median_execution_ms", "policy_rollback_verified")
                    }
                    for r in report["tenants"]
                ]
            }
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
