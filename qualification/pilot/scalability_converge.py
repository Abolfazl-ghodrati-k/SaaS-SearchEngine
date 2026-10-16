"""Observe complete canonical/index/visibility coverage without writing state."""

import argparse
import json
import re
import time

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=[500, 5000, 50000], required=True)
    parser.add_argument("--deadline", type=int, default=43200)
    parser.add_argument("--label", default="")
    parser.add_argument("--interval", type=int, default=10)
    args = parser.parse_args()
    if args.deadline < 1 or (
        args.label and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.label)
    ):
        parser.error("Use a positive deadline and a bounded lowercase observation label")
    if not 1 <= args.interval <= 300:
        parser.error("Use a sampling interval between 1 and 300 seconds")
    state = load_state()
    engine = admin_engine()
    start = time.perf_counter()
    name = f"s{args.count}-convergence" + (f"-{args.label}" if args.label else "")
    path = ROOT / f"{name}.jsonl"
    try:
        while time.perf_counter() - start < args.deadline:
            rows = []
            with engine.connect() as c:
                for customer in state["customers"]:
                    row = dict(
                        c.execute(
                            text("""SELECT count(*) AS canonical_active,
                      count(*) FILTER(WHERE m.incarnation=c.incarnation
                        AND m.source_head_revision=c.head_revision) AS materialized,
                      count(*) FILTER(WHERE m.incarnation=c.incarnation
                        AND m.source_head_revision=c.head_revision
                        AND COALESCE(o.revision,0)=COALESCE((m.document#>>'{catalog,catalog_offer_set_revision}')::bigint,0)
                        AND v.incarnation=c.incarnation AND v.canonical_revision=c.head_revision
                        AND v.projection_revision=m.projection_revision
                        AND v.materialization_hash=m.content_hash) AS visible_current
                      FROM platform.canonical_item c
                      LEFT JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
                      JOIN platform.search_generation g ON g.tenant_id=c.tenant_id AND g.state='active'
                      LEFT JOIN platform.visibility_progress v ON v.placement_bucket=c.placement_bucket
                        AND v.tenant_id=c.tenant_id AND v.item_id=c.item_id AND v.generation_id=g.generation_id
                      LEFT JOIN platform.catalog_offer_set o ON o.tenant_id=c.tenant_id AND o.item_id=c.item_id
                      WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'"""),
                            {"tenant": customer["tenant"], "source": customer["source"]},
                        )
                        .mappings()
                        .one()
                    )
                    rows.append({"tenant": customer["tenant"], **row})
            observation = {"elapsed_seconds": time.perf_counter() - start, "coverage": rows}
            with path.open("a") as f:
                f.write(json.dumps(observation) + "\n")
            print(json.dumps(observation), flush=True)
            if all(
                r["canonical_active"] == r["materialized"] == r["visible_current"] == args.count
                for r in rows
            ):
                save(f"{name}.json", observation)
                return
            time.sleep(args.interval)
        raise TimeoutError(observation)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
