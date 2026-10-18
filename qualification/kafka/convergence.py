"""Offline, bounded-memory canonical/dependency/engine convergence audit.

Reads canonical catalog bodies afresh instead of treating materializations or
visibility counters as truth. Never writes PostgreSQL or OpenSearch documents.
The disk ledger is private runtime data; only bounded diagnostics enter reports.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import create_engine, text

from search_platform.catalog.projection import assemble
from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, convert, identity, index_name
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.candidates import complete_shards

SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def digest(value):
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


class ReferenceReads:
    """Cache shared reference reads only inside one immutable SQL snapshot.

    Product offers, inventory, offer-set revisions and ordering still use the
    real connection. Cache entries come from canonical bodies, never projections.
    Both entry count and serialized bytes are bounded.
    """

    def __init__(self, connection):
        self.connection, self.rows, self.bytes = connection, OrderedDict(), 0

    def execute(self, statement, parameters):
        # Boundary scans stream many rows; these assembly reads admit at most65
        # offers or one reference. Avoid inheriting a server cursor per tiny read.
        self.connection.execution_options(stream_results=False, yield_per=None)
        if "i.entity_type=:kind AND i.entity_id=:id" not in str(statement):
            return self.connection.execute(statement, parameters)
        key = tuple(parameters[k] for k in ("tenant", "source", "kind", "id"))
        if key in self.rows:
            row, size = self.rows.pop(key)
            self.rows[key] = row, size
        else:
            result = self.connection.execute(statement, parameters)
            row = result.mappings().one_or_none()
            size = len(json.dumps(dict(row) if row is not None else None, default=str).encode())
            if size <= 65536:
                while self.rows and (len(self.rows) >= 4096 or self.bytes + size > 8388608):
                    _, (_, removed) = self.rows.popitem(last=False)
                    self.bytes -= removed
                self.rows[key] = row, size
                self.bytes += size
        return ReferenceResult(row)


class ReferenceResult:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


def boundary(connection, tenant):
    """Mutation scopes plus all dependency heads catch writes during the audit."""
    result = {}
    for name, sql in {
        "scope": "SELECT to_jsonb(s) AS body FROM platform.ownership_scope s WHERE tenant_id=:t ORDER BY source_id,scope_id",
        "dependencies": "SELECT to_jsonb(i) AS body FROM platform.catalog_identity i WHERE tenant_id=:t ORDER BY source_id,entity_type,entity_id",
        "offer_sets": "SELECT to_jsonb(o) AS body FROM platform.catalog_offer_set o WHERE tenant_id=:t ORDER BY item_id",
        "ordering": "SELECT to_jsonb(o) AS body FROM platform.catalog_ordering o WHERE tenant_id=:t ORDER BY source_id,entity_type",
        "canonical": 'SELECT to_jsonb(c) AS body FROM platform.canonical_item c WHERE tenant_id=:t ORDER BY item_id COLLATE "C"',
        "generation": "SELECT to_jsonb(g) AS body FROM platform.search_generation g WHERE tenant_id=:t AND state IN ('building','active') ORDER BY generation_id",
    }.items():
        hasher = hashlib.sha256()
        for row in connection.execution_options(yield_per=100).execute(text(sql), {"t": tenant}):
            hasher.update(canonical_json(row.body).encode())
            hasher.update(b"\n")
        result[name] = hasher.hexdigest()
    return result


def canonical_page(connection, tenant, bucket, cursor, limit=100):
    """Bound canonical identities before reading full materializations.

    Native deterministic key order uses the existing primary key. This is only
    audit traversal order; document hashes and user search ordering are unchanged.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Canonical audit page must contain1..100 products")
    return (
        connection.execution_options(stream_results=False, yield_per=None)
        .execute(
            text("""
      WITH page AS MATERIALIZED (
        SELECT placement_bucket,tenant_id,item_id FROM platform.canonical_item
        WHERE placement_bucket=:b AND tenant_id=:t AND item_id>:cursor
        ORDER BY item_id LIMIT :limit)
      SELECT c.*,m.document AS material_document,m.content_hash,
        m.incarnation AS material_incarnation,m.source_head_revision,
        m.projection_revision AS material_projection_revision
      FROM page p JOIN platform.canonical_item c USING(placement_bucket,tenant_id,item_id)
      LEFT JOIN LATERAL (
        SELECT document,content_hash,incarnation,source_head_revision,projection_revision
        FROM platform.item_materialization m WHERE m.placement_bucket=:b AND m.tenant_id=:t
          AND m.item_id=p.item_id LIMIT 1) m ON true
      WHERE c.placement_bucket=:b AND c.tenant_id=:t ORDER BY p.item_id
    """),
            {"t": tenant, "b": bucket, "cursor": cursor, "limit": limit},
        )
        .mappings()
        .all()
    )


def audit(engine, adapter, tenant, ledger, expected_count, generation_id=None):
    began = time.perf_counter()
    counts, examples = Counter(), []

    def mismatch(kind, item=None):
        counts[kind] += 1
        if len(examples) < 100:
            examples.append({"kind": kind, **({"item": item} if item else {})})

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c, c.begin():
        c.execute(text("SET TRANSACTION READ ONLY"))
        c.execute(text("SET LOCAL statement_timeout='120s'"))
        before = boundary(c, tenant)
        generation = dict(
            c.execute(
                text("""SELECT g.*,r.compiled_artifact FROM platform.search_generation g
                  LEFT JOIN platform.lexical_registry_compilation r
                    ON r.tenant_id=g.tenant_id AND r.compilation_id=g.compilation_id
                  WHERE g.tenant_id=:t AND
                    ((CAST(:g AS uuid) IS NULL AND g.state='active') OR
                     (g.generation_id=:g AND g.state IN ('building','active')))"""),
                {"t": tenant, "g": generation_id},
            )
            .mappings()
            .one()
        )
        if generation["physical_index"] != index_name(UUID(str(generation["generation_id"]))):
            raise ValueError("Generation physical ownership failed")
        artifact = generation["compiled_artifact"]
        reference_reads = ReferenceReads(c)
        cursor = ""
        while True:
            rows = canonical_page(c, tenant, generation["placement_bucket"], cursor)
            if not rows:
                break
            for row in rows:
                item = row["item_id"]
                counts["canonical_documents"] += 1
                counts["canonical_" + row["lifecycle"]] += 1
                fresh = {
                    "schema_version": "item-title-v1",
                    "tenant_id": tenant,
                    "item_id": item,
                    "incarnation": str(row["incarnation"]),
                    "lifecycle": row["lifecycle"],
                    "metadata": {}
                    if row["lifecycle"] == "tombstoned"
                    else {"title": row["metadata"]["title"]},
                }
                if row["lifecycle"] != "tombstoned":
                    catalog = assemble(reference_reads, row)
                    if catalog:
                        fresh["catalog"] = catalog
                content_hash = digest(fresh)
                if (
                    row["material_document"] != fresh
                    or row["content_hash"] != content_hash
                    or row["material_incarnation"] != row["incarnation"]
                    or row["source_head_revision"] != row["head_revision"]
                    or row["material_projection_revision"] != row["projection_revision"]
                ):
                    mismatch("materialization_not_fresh", item)
                if row["projection_revision"] < 1:
                    mismatch("projection_revision_missing", item)
                    # Retain identity even if no valid version exists yet.
                    expected_hash = None
                else:
                    indexed = convert(
                        fresh,
                        tenant,
                        item,
                        row["incarnation"],
                        row["head_revision"],
                        row["projection_revision"],
                        content_hash,
                        include_catalog=artifact is not None
                        and artifact["index_contract"]["schema_version"].startswith(
                            "catalog-index-"
                        ),
                        source_id=row["source_id"],
                        catalog_schema=artifact["index_contract"]["schema_version"]
                        if artifact
                        else "catalog-index-v1",
                        grouping=artifact.get("grouping") if artifact else None,
                    )
                    expected_hash = digest(indexed)
                ledger.execute(
                    "INSERT INTO expected VALUES(?,?,?,?,0)",
                    (item, expected_hash, row["projection_revision"], row["lifecycle"]),
                )
                cursor = item
            ledger.commit()
            if counts["canonical_documents"] % 1000 == 0:
                print(
                    json.dumps(
                        {"tenant": tenant, "canonical_assembled": counts["canonical_documents"]}
                    ),
                    flush=True,
                )
    canonical_counts, canonical_examples = counts.copy(), list(examples)
    for scan_attempt in range(1, 4):
        counts.clear()
        counts.update(canonical_counts)
        examples[:] = canonical_examples
        ledger.execute("UPDATE expected SET seen=0")
        ledger.commit()
        token, streamed, total = None, 0, None
        try:
            while True:
                if token is None:
                    response = adapter.request(
                        "POST",
                        f"/{generation['physical_index']}/_search",
                        params={"scroll": "60s", "allow_partial_search_results": "false"},
                        json={
                            "size": 100,
                            "sort": ["_doc"],
                            "query": {"match_all": {}},
                            "version": True,
                            "track_total_hits": True,
                        },
                        max_response_bytes=8388608,
                    )
                else:
                    response = adapter.request(
                        "POST",
                        "/_search/scroll",
                        json={"scroll": "60s", "scroll_id": token},
                        max_response_bytes=8388608,
                    )
                response.raise_for_status()
                payload = response.json()
                complete_shards(payload)
                if payload.get("timed_out") is not False:
                    raise ValueError("Incomplete engine audit")
                token = payload.get("_scroll_id")
                if not isinstance(token, str) or not 1 <= len(token) <= 65536:
                    raise ValueError("Invalid engine scroll")
                exact = payload["hits"]["total"]
                if exact.get("relation") != "eq" or type(exact.get("value")) is not int:
                    raise ValueError("Engine total is not exact")
                if total is None:
                    total = exact["value"]
                if total != exact["value"]:
                    raise ValueError("Engine snapshot total changed")
                hits = payload["hits"]["hits"]
                if not isinstance(hits, list) or len(hits) > 100:
                    raise ValueError("Unbounded engine response")
                if not hits:
                    break
                for hit in hits:
                    streamed += 1
                    body = hit.get("_source")
                    if (
                        not isinstance(body, dict)
                        or body.get("tenant_id") != tenant
                        or not isinstance(body.get("item_id"), str)
                        or hit.get("_id") != identity(tenant, body["item_id"])
                    ):
                        mismatch("foreign_or_invalid_engine_identity")
                        continue
                    item = body["item_id"]
                    row = ledger.execute(
                        "SELECT hash,revision,lifecycle,seen FROM expected WHERE item=?", (item,)
                    ).fetchone()
                    if row is None:
                        mismatch("orphan_engine_document", item)
                        continue
                    expected_hash, revision, lifecycle, seen = row
                    if seen:
                        mismatch("duplicate_engine_identity", item)
                    if (
                        digest(body) != expected_hash
                        or type(hit.get("_version")) is not int
                        or hit["_version"] != revision
                    ):
                        mismatch("engine_content_or_version_mismatch", item)
                    counts["engine_" + lifecycle] += 1
                    ledger.execute("UPDATE expected SET seen=1 WHERE item=?", (item,))
                ledger.commit()
        except httpx.HTTPStatusError as exc:
            if token is not None and exc.response.status_code == 404 and scan_attempt < 3:
                print(
                    json.dumps(
                        {
                            "tenant": tenant,
                            "engine_scan_restart": scan_attempt,
                            "reason": "expired_scroll_fresh_complete_pass",
                        }
                    ),
                    flush=True,
                )
                continue
            raise
        finally:
            if token:
                closed = adapter.request("DELETE", "/_search/scroll", json={"scroll_id": [token]})
                if closed.status_code not in (200, 404):
                    closed.raise_for_status()
        break
    missing = ledger.execute("SELECT count(*) FROM expected WHERE seen=0").fetchone()[0]
    counts["missing_engine_documents"] = missing
    for row in ledger.execute("SELECT item FROM expected WHERE seen=0 LIMIT 100"):
        if len(examples) < 100:
            examples.append({"kind": "missing_engine_document", "item": row[0]})
    with engine.begin() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))
        after = boundary(c, tenant)
    failures = sum(
        v
        for k, v in counts.items()
        if k
        not in {
            "canonical_documents",
            "canonical_active",
            "canonical_tombstoned",
            "canonical_unpublished",
            "engine_active",
            "engine_tombstoned",
            "engine_unpublished",
        }
    )
    return {
        "tenant": tenant,
        "generation": str(generation["generation_id"]),
        "physical_index": generation["physical_index"],
        "counts": dict(counts),
        "engine_exact_total": total,
        "engine_streamed": streamed,
        "engine_scan_attempts": scan_attempt,
        "canonical_read_method": "native-key-bounded-page-before-materialization-lookup",
        "boundary_before": before,
        "boundary_after": after,
        "boundary_unchanged": before == after,
        "examples": examples,
        "elapsed_seconds": time.perf_counter() - began,
        "converged": not failures
        and before == after
        and total == streamed == counts["canonical_documents"]
        and counts["canonical_active"] == expected_count,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), required=True)
    parser.add_argument("--writers-stopped", action="store_true")
    parser.add_argument("--generation-map", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    args.output.chmod(0o700)
    state = json.loads(args.state.read_text())
    tenants = [c["tenant"] for c in state["customers"]]
    if (
        len(tenants) != 3
        or len(set(tenants)) != 3
        or any(not t.startswith("pilot-" + state["run_id"] + "-") for t in tenants)
    ):
        raise ValueError("Expected three explicitly owned retained pilot tenants")
    generation_map = json.loads(args.generation_map.read_text()) if args.generation_map else {}
    if generation_map and set(generation_map) != set(tenants):
        raise ValueError("Shadow generation map must cover exactly the declared tenants")
    generation_map = {tenant: str(UUID(value)) for tenant, value in generation_map.items()}
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Fresh canonical/dependency assembly and complete unfiltered owned engine snapshot; no materialization oracle",
        "writers_stopped": args.writers_stopped,
        "source_sha256": SOURCE_SHA256,
        "generation_selection": "explicit_owned_shadow" if generation_map else "active",
        "tenants": [],
        "qualified": False,
    }
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    adapter = OpenSearch(Settings())
    try:
        for i, tenant in enumerate(tenants):
            with sqlite3.connect(args.output / f"private-ledger-{i}.sqlite") as ledger:
                ledger.execute(
                    "CREATE TABLE expected(item TEXT PRIMARY KEY,hash TEXT,revision INTEGER,lifecycle TEXT,seen INTEGER)"
                )
                report["tenants"].append(
                    audit(engine, adapter, tenant, ledger, args.count, generation_map.get(tenant))
                )
            (args.output / "result.json").write_text(json.dumps(report, indent=2))
        report["qualified"] = args.writers_stopped and all(
            t["converged"] for t in report["tenants"]
        )
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        (args.output / "result.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report), flush=True)
        return 0 if report["qualified"] else 2
    finally:
        engine.dispose()
        adapter.close()


if __name__ == "__main__":
    sys.exit(main())
