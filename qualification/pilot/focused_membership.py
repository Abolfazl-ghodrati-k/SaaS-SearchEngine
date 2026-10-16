"""Read-only complete canonical/dependency/engine membership audit.

This does not infer coverage from jobs or counters. It compares every concrete
engine envelope with a canonical materialization and independently reads all
dependency heads. Run with consumers stopped for qualification; live runs are
explicitly observational and must be repeated after convergence.
"""

import argparse
import hashlib
import math
import time
from datetime import datetime, timezone

from common import ROOT, admin_engine, load_state, save
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, convert, identity
from search_platform.infrastructure.opensearch import OpenSearch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--consumers-stopped", action="store_true")
    args = parser.parse_args()
    assert args.label.replace("-", "").isalnum()
    filename = "focused-membership-" + args.label + ".json"
    assert not (ROOT / filename).exists()
    engine, adapter = admin_engine(), OpenSearch(Settings())
    report = {
        "began_utc": datetime.now(timezone.utc).isoformat(),
        "consumers_stopped": args.consumers_stopped,
        "tenants": [],
    }
    try:
        for customer in load_state()["customers"]:
            began = time.perf_counter()
            tenant, source = customer["tenant"], customer["source"]
            with (
                engine.connect().execution_options(
                    isolation_level="REPEATABLE READ"
                ) as c,
                c.begin(),
            ):
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='120s'"))
                generation = dict(
                    c.execute(
                        text("""SELECT g.*,r.compiled_artifact
                    FROM platform.search_generation g JOIN platform.lexical_registry_compilation r
                    ON r.tenant_id=g.tenant_id AND r.compilation_id=g.compilation_id
                    WHERE g.tenant_id=:t AND g.state='active'"""),
                        {"t": tenant},
                    )
                    .mappings()
                    .one()
                )
                dependencies = {
                    (r["entity_type"], r["entity_id"]): dict(r)
                    for r in c.execute(
                        text(
                            "SELECT entity_type,entity_id,incarnation,head_revision,lifecycle FROM platform.catalog_identity WHERE tenant_id=:t"
                        ),
                        {"t": tenant},
                    ).mappings()
                }
                rows = (
                    c.execution_options(yield_per=500)
                    .execute(
                        text("""SELECT c.item_id,c.incarnation,c.head_revision,c.metadata,c.source_id,
                    m.incarnation AS material_incarnation,m.source_head_revision,m.projection_revision,m.content_hash,m.document,
                    v.incarnation AS visible_incarnation,v.canonical_revision AS visible_canonical_revision,
                    v.projection_revision AS visible_projection_revision,v.materialization_hash AS visible_hash,v.document_hash AS visible_document_hash,
                    v.visible_at,r.accepted_at,coalesce(o.revision,0) AS offer_revision
                    FROM platform.canonical_item c LEFT JOIN platform.item_materialization m USING(placement_bucket,tenant_id,item_id)
                    LEFT JOIN platform.visibility_progress v ON v.placement_bucket=c.placement_bucket AND v.tenant_id=c.tenant_id AND v.item_id=c.item_id AND v.generation_id=:g
                    LEFT JOIN platform.catalog_offer_set o ON o.tenant_id=c.tenant_id AND o.item_id=c.item_id
                    LEFT JOIN (
                      SELECT item_id,incarnation,head_revision,min(accepted_at) AS accepted_at
                      FROM (
                        SELECT item_id,incarnation,head_revision,accepted_at
                        FROM platform.mutation_receipt WHERE tenant_id=:t AND source_id=:s
                        UNION ALL
                        SELECT pi.item_id,pi.incarnation,pi.resulting_head_revision,p.published_at
                        FROM platform.publication_item pi JOIN platform.publication p
                          USING(placement_bucket,tenant_id,source_id,publication_id)
                        WHERE pi.tenant_id=:t AND pi.source_id=:s AND p.state='published'
                      ) accepted GROUP BY item_id,incarnation,head_revision
                    ) r ON r.item_id=c.item_id AND r.incarnation=c.incarnation
                      AND r.head_revision=c.head_revision
                    WHERE c.tenant_id=:t AND c.source_id=:s AND c.lifecycle='active'
                    ORDER BY c.item_id COLLATE "C"
                    """),
                        {"t": tenant, "s": source, "g": generation["generation_id"]},
                    )
                    .mappings()
                )
                expected, invalid, delays, servable_delays, canonical = (
                    {},
                    [],
                    [],
                    [],
                    set(),
                )
                artifact = generation["compiled_artifact"]
                for row in rows:
                    item = row["item_id"]
                    canonical.add(item)
                    reason = None
                    if (
                        row["material_incarnation"] != row["incarnation"]
                        or row["source_head_revision"] != row["head_revision"]
                    ):
                        reason = "materialization_not_current"
                    elif (
                        row["visible_incarnation"] != row["incarnation"]
                        or row["visible_canonical_revision"] != row["head_revision"]
                        or row["visible_projection_revision"]
                        != row["projection_revision"]
                        or row["visible_hash"] != row["content_hash"]
                    ):
                        reason = "visibility_not_current"
                    elif row["document"].get("metadata", {}).get("title") != row[
                        "metadata"
                    ].get("title"):
                        reason = "canonical_title_mismatch"
                    catalog = (row["document"] or {}).get("catalog", {})
                    refs = catalog.get("dependencies", [])
                    if not reason and (not isinstance(refs, list) or len(refs) > 256):
                        reason = "invalid_dependencies"
                    if not reason and row["offer_revision"] != catalog.get(
                        "catalog_offer_set_revision", 0
                    ):
                        reason = "offer_set_not_current"
                    if not reason:
                        for ref in refs:
                            head = dependencies.get((ref["type"], ref["id"]))
                            current = (
                                head is None
                                if ref.get("missing") is True
                                else head is not None
                                and str(head["incarnation"]) == ref.get("incarnation")
                                and str(head["head_revision"]) == str(ref.get("head"))
                                and head["lifecycle"] == ref.get("lifecycle")
                            )
                            if not current:
                                reason = "dependency_not_current"
                                break
                    if reason:
                        invalid.append({"item": item, "reason": reason})
                        continue
                    document = convert(
                        row["document"],
                        tenant,
                        item,
                        row["incarnation"],
                        row["head_revision"],
                        row["projection_revision"],
                        row["content_hash"],
                        include_catalog=True,
                        source_id=source,
                        catalog_schema=artifact["index_contract"]["schema_version"],
                        grouping=artifact.get("grouping"),
                    )
                    if document.get("searchable") is not True:
                        invalid.append(
                            {"item": item, "reason": "canonical_not_searchable"}
                        )
                        continue
                    document_hash = (
                        "sha256:"
                        + hashlib.sha256(canonical_json(document).encode()).hexdigest()
                    )
                    if document.get("source_id") != source:
                        invalid.append(
                            {"item": item, "reason": "canonical_source_mismatch"}
                        )
                        continue
                    if row["visible_document_hash"] != document_hash:
                        invalid.append(
                            {
                                "item": item,
                                "reason": "visibility_document_hash_mismatch",
                            }
                        )
                        continue
                    expected[item] = document_hash
                    if row["accepted_at"] is not None:
                        delays.append(
                            (row["visible_at"] - row["accepted_at"]).total_seconds()
                        )
                        if generation["activated_at"] is not None:
                            servable_delays.append(
                                (
                                    max(row["visible_at"], generation["activated_at"])
                                    - row["accepted_at"]
                                ).total_seconds()
                            )
            observed, mismatches, pit = set(), [], None
            engine_total, streamed_hits = None, 0
            response = adapter.request(
                "POST",
                "/" + generation["physical_index"] + "/_search/point_in_time",
                params={"keep_alive": "2m"},
            )
            response.raise_for_status()
            pit = response.json()["pit_id"]
            try:
                after = None
                while True:
                    body = {
                        "size": 500,
                        "pit": {"id": pit, "keep_alive": "2m"},
                        "query": {"term": {"searchable": True}},
                        # Identity is tenant+item. Include the tenant tie-breaker
                        # so a foreign extra with the same item ID cannot be
                        # skipped at a search_after page boundary.
                        "sort": [{"item_id": "asc"}, {"tenant_id": "asc"}],
                        "track_total_hits": True,
                    }
                    if after is not None:
                        body["search_after"] = after
                    response = adapter.request("POST", "/_search", json=body)
                    response.raise_for_status()
                    payload = response.json()["hits"]
                    total = payload["total"]
                    assert total["relation"] == "eq" and type(total["value"]) is int
                    if engine_total is None:
                        engine_total = total["value"]
                    assert total["value"] == engine_total, "PIT exact total changed"
                    hits = payload["hits"]
                    if not hits:
                        break
                    for hit in hits:
                        streamed_hits += 1
                        item = hit["_source"]["item_id"]
                        if (
                            item in observed
                            or hit["_id"] != identity(tenant, item)
                            or "sha256:"
                            + hashlib.sha256(
                                canonical_json(hit["_source"]).encode()
                            ).hexdigest()
                            != expected.get(item)
                        ):
                            mismatches.append(item)
                        observed.add(item)
                    after = hits[-1]["sort"]
            finally:
                response = adapter.request(
                    "DELETE", "/_search/point_in_time", json={"pit_id": [pit]}
                )
                response.raise_for_status()
            result = {
                "tenant": tenant,
                "generation": str(generation["generation_id"]),
                "index": generation["physical_index"],
                "canonical": len(canonical),
                "canonical_dependency_visibility_current": len(expected),
                "engine_unique": len(observed),
                "engine_exact_hits_total": engine_total,
                "engine_streamed_hits": streamed_hits,
                "invalid_count": len(invalid),
                "invalid_examples": invalid[:100],
                "engine_mismatch_count": len(mismatches),
                "engine_mismatch_examples": mismatches[:100],
                "missing_count": len(canonical - observed),
                "missing_examples": sorted(canonical - observed)[:100],
                "extra_count": len(observed - canonical),
                "extra_examples": sorted(observed - canonical)[:100],
                "canonical_membership_sha256": hashlib.sha256(
                    canonical_json(sorted(canonical)).encode()
                ).hexdigest(),
                "engine_membership_sha256": hashlib.sha256(
                    canonical_json(sorted(observed)).encode()
                ).hexdigest(),
                "elapsed_seconds": time.perf_counter() - began,
            }
            result["exact_current_membership"] = (
                len(canonical) == len(expected) == len(observed) == args.count
                and engine_total == streamed_hits == len(observed)
                and canonical == observed
                and not mismatches
                and not invalid
            )
            delays.sort()
            result["current_head_accepted_to_visible_seconds"] = {
                "samples": len(delays),
                "missing_acceptance_timestamps": len(expected) - len(delays),
                "negative_delay_samples": sum(delay < 0 for delay in delays),
                "p50": delays[max(0, math.ceil(len(delays) * 0.5) - 1)]
                if delays
                else None,
                "p95": delays[max(0, math.ceil(len(delays) * 0.95) - 1)]
                if delays
                else None,
                "p99": delays[max(0, math.ceil(len(delays) * 0.99) - 1)]
                if delays
                else None,
                "maximum": max(delays) if delays else None,
                "scope": "Earliest durable mutation or publication acceptance for the same incarnation/current head to current visibility timestamp; later no-op receipts do not restart the clock. Includes delayed/repaired visibility, not isolated ingestion throughput or catalog-dependency acceptance freshness.",
            }
            servable_delays.sort()
            result["current_generation_accepted_to_ready_seconds"] = {
                "samples": len(servable_delays),
                "missing_timestamps": len(expected) - len(servable_delays),
                "negative_delay_samples": sum(delay < 0 for delay in servable_delays),
                "p50": servable_delays[
                    max(0, math.ceil(len(servable_delays) * 0.5) - 1)
                ]
                if servable_delays
                else None,
                "p95": servable_delays[
                    max(0, math.ceil(len(servable_delays) * 0.95) - 1)
                ]
                if servable_delays
                else None,
                "p99": servable_delays[
                    max(0, math.ceil(len(servable_delays) * 0.99) - 1)
                ]
                if servable_delays
                else None,
                "maximum": max(servable_delays) if servable_delays else None,
                "scope": "Current-head mutation/publication acceptance to the later of current-generation activation and engine visibility. This proves readiness in the audited generation; an earlier generation may have served the item sooner. Includes downtime and repairs, not isolated fresh-ingestion throughput or dependency acceptance freshness.",
            }
            report["tenants"].append(result)
            save(filename, report)
            print(result, flush=True)
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["qualified"] = args.consumers_stopped and all(
            r["exact_current_membership"] for r in report["tenants"]
        )
        save(filename, report)
        raise SystemExit(0 if report["qualified"] else 2)
    finally:
        engine.dispose()
        adapter.close()


if __name__ == "__main__":
    main()
