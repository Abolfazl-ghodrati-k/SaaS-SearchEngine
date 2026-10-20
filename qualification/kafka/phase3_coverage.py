"""Fresh read-only identity/revision/content and eligible coverage before scale load.

The earlier independent canonical assembly audit is retained, not silently rerun
as Phase 1/2. This scan checks every current engine document against freshly
loaded canonical/materialized rows plus current eligible offer bounds, and checks
before/after catalog boundary digests. Never run during timed search windows.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from convergence import boundary, digest

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import convert, identity, index_name
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.candidates import complete_shards


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--diagnose-ineligible", action="store_true")
    args = parser.parse_args()
    assert not args.output.exists()
    customers = json.loads(args.state.read_text())["customers"]
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    adapter = OpenSearch(Settings())
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "count": args.count,
        "method": "Fresh canonical identity/head/title + materialization full-document conversion; complete unfiltered engine scan and live eligible offer coverage. Does not repeat independent dependency assembly.",
        "tenants": [],
    }
    try:
        for customer in customers:
            tenant, source = customer["tenant"], customer["source"]
            with (
                engine.connect().execution_options(isolation_level="REPEATABLE READ") as c,
                c.begin(),
            ):
                c.execute(text("SET TRANSACTION READ ONLY"))
                before = boundary(c, tenant)
                g = (
                    c.execute(
                        text(
                            "SELECT g.*,r.compiled_artifact FROM platform.search_generation g JOIN platform.lexical_registry_compilation r USING(tenant_id,compilation_id) WHERE g.tenant_id=:t AND g.state='active'"
                        ),
                        {"t": tenant},
                    )
                    .mappings()
                    .one()
                )
                generation = customer["generations"][str(customer["serving_version"])][
                    "construction"
                ]["generation_id"]
                assert str(g["generation_id"]) == generation
                rows = (
                    c.execution_options(yield_per=500)
                    .execute(
                        text("""SELECT c.item_id,c.source_id,c.incarnation,c.head_revision,c.metadata,c.lifecycle,m.document,m.content_hash,m.projection_revision,m.source_head_revision,m.incarnation AS material_incarnation
                    FROM platform.canonical_item c LEFT JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id) WHERE c.tenant_id=:t"""),
                        {"t": tenant},
                    )
                    .mappings()
                )
                expected = {}
                now = datetime.now(timezone.utc)
                eligible = active = 0
                earliest = None
                for row in rows:
                    assert row["source_id"] == source
                    active += row["lifecycle"] == "active"
                    assert (
                        row["head_revision"] == row["source_head_revision"]
                        and row["incarnation"] == row["material_incarnation"]
                    )
                    document = row["document"]
                    if row["lifecycle"] == "active":
                        assert document["metadata"]["title"] == row["metadata"]["title"]
                    assert digest(document) == row["content_hash"]
                    valid = []
                    for offer in document.get("catalog", {}).get("offers", []):
                        if offer.get("eligible"):
                            expiry = min(
                                datetime.fromisoformat(offer[k].replace("Z", "+00:00"))
                                for k in (
                                    "valid_until",
                                    "commercial_verified_until",
                                    "stock_verified_until",
                                )
                                if offer.get(k)
                            )
                            valid.append(expiry > now)
                            earliest = min(earliest, expiry) if earliest else expiry
                    eligible += any(valid)
                    artifact = g["compiled_artifact"]
                    indexed = convert(
                        document,
                        tenant,
                        row["item_id"],
                        row["incarnation"],
                        row["head_revision"],
                        row["projection_revision"],
                        row["content_hash"],
                        include_catalog=True,
                        source_id=source,
                        catalog_schema=artifact["index_contract"]["schema_version"],
                        grouping=artifact.get("grouping"),
                    )
                    expected[row["item_id"]] = (digest(indexed), row["projection_revision"])
            assert active == args.count
            if not args.diagnose_ineligible:
                assert eligible == args.count, (tenant, eligible)
            physical = index_name(UUID(generation))
            assert physical == g["physical_index"]
            scroll = None
            seen = set()
            try:
                while True:
                    response = adapter.request(
                        "POST",
                        "/_search/scroll" if scroll else f"/{physical}/_search",
                        **(
                            {"json": {"scroll": "60s", "scroll_id": scroll}}
                            if scroll
                            else {
                                "params": {
                                    "scroll": "60s",
                                    "allow_partial_search_results": "false",
                                },
                                "json": {
                                    "size": 500,
                                    "sort": ["_doc"],
                                    "query": {"match_all": {}},
                                    "version": True,
                                    "track_total_hits": True,
                                },
                            }
                        ),
                        max_response_bytes=8388608,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    complete_shards(payload)
                    assert payload["timed_out"] is False
                    assert payload["hits"]["total"] == {"value": len(expected), "relation": "eq"}
                    scroll = payload["_scroll_id"]
                    hits = payload["hits"]["hits"]
                    if not hits:
                        break
                    for hit in hits:
                        doc = hit["_source"]
                        item = doc["item_id"]
                        assert doc["tenant_id"] == tenant and hit["_id"] == identity(tenant, item)
                        assert item not in seen and (digest(doc), hit["_version"]) == expected[item]
                        seen.add(item)
            finally:
                if scroll:
                    adapter.request(
                        "DELETE", "/_search/scroll", json={"scroll_id": [scroll]}
                    ).raise_for_status()
            assert seen == set(expected)
            with engine.begin() as c:
                c.execute(text("SET TRANSACTION READ ONLY"))
                after = boundary(c, tenant)
            assert before == after
            report["tenants"].append(
                {
                    "tenant": tenant,
                    "source": source,
                    "generation": generation,
                    "canonical_active": active,
                    "canonical_all": len(expected),
                    "eligible": eligible,
                    "engine_matched": len(seen),
                    "earliest_eligible_expiry": earliest.isoformat() if earliest else None,
                    "boundary_before": before,
                    "boundary_after": after,
                    "identity_coverage_passed": True,
                    "eligible_coverage_passed": eligible == args.count,
                    "passed": eligible == args.count,
                }
            )
            print(
                json.dumps(
                    {"tenant": tenant, "count": len(seen), "passed": eligible == args.count}
                ),
                flush=True,
            )
        report["identity_coverage_passed"] = len(report["tenants"]) == 3
        report["passed"] = len(report["tenants"]) == 3 and all(
            t["passed"] for t in report["tenants"]
        )
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
