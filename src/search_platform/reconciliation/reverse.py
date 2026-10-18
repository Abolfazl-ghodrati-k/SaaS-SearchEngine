"""Bounded reverse engine discovery; repairs use canonical work or managed replacement.

Only trusted internal workers may inspect every document of an owned physical
generation. Foreign document content is never retained or returned to operators.
"""

import argparse
import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from search_platform.indexing.document import identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction
from search_platform.reconciliation.store import request_items
from search_platform.search.candidates import complete_shards

FIELDS = [
    "tenant_id",
    "source_id",
    "item_id",
    "incarnation",
    "canonical_revision",
    "projection_revision",
    "projection_hash",
    "lifecycle",
    "searchable",
]
OWNED = """tenant_id=:tenant_id AND generation_id=:generation_id
  AND generation_epoch=:generation_epoch AND state='scanning'
  AND lease_token=:lease_token AND lease_until>clock_timestamp()"""


@dataclass(frozen=True)
class Finding:
    kind: str
    digest: str
    item_id: str | None = None
    source_id: str | None = None
    replacement: bool = False


def classify(
    tenant: str, hit: dict[str, Any], canonical: Mapping[str, Any] | None
) -> Finding | None:
    """Never use engine-provided tenant/source values as canonical read authority."""
    digest = hashlib.sha256(str(hit.get("_id", "")).encode()).hexdigest()
    body = hit.get("_source")
    if not isinstance(body, dict) or body.get("tenant_id") != tenant:
        return Finding("foreign_or_missing_tenant", digest, replacement=True)
    item = body.get("item_id")
    if (
        not isinstance(item, str)
        or not 1 <= len(item) <= 128
        or hit.get("_id") != identity(tenant, item)
    ):
        return Finding("invalid_document_identity", digest, replacement=True)
    if canonical is None:
        return Finding("orphan_document", digest, replacement=True)
    revision, version = body.get("projection_revision"), hit.get("_version")
    head = body.get("canonical_revision")
    if (
        type(revision) is not int
        or type(version) is not int
        or type(head) is not int
        or revision < 1
        or head < 1
        or version != revision
    ):
        return Finding("invalid_version_evidence", digest, replacement=True)
    if revision > canonical["projection_revision"] or head > canonical["head_revision"]:
        return Finding("future_version_conflict", digest, replacement=True)
    source = canonical["source_id"]
    stale = (
        body.get("incarnation") != str(canonical["incarnation"])
        or head != canonical["head_revision"]
        or revision != canonical["projection_revision"]
        or body.get("lifecycle") != canonical["lifecycle"]
        or body.get("searchable") != (canonical["lifecycle"] == "active")
        or (body.get("source_id") is not None and body["source_id"] != source)
    )
    if stale:
        # Strict external versions cannot repair different content at an equal
        # version, nor overwrite an old incarnation with an unproved higher one.
        replacement = (
            revision == canonical["projection_revision"] and head == canonical["head_revision"]
        )
        return Finding("canonical_state_drift", digest, item, source, replacement)
    return None


def parse_page(payload: Any, limit: int) -> tuple[str, list[dict[str, Any]]]:
    if not isinstance(payload, dict) or payload.get("timed_out") is not False:
        raise EngineFailure("REVERSE_SCAN_INCOMPLETE")
    complete_shards(payload)
    shards = payload.get("_shards")
    hits = payload.get("hits", {}).get("hits")
    token = payload.get("_scroll_id")
    if (
        not isinstance(shards, dict)
        or shards.get("failed") != 0
        or not isinstance(hits, list)
        or len(hits) > limit
        or not all(isinstance(hit, dict) for hit in hits)
        or not isinstance(token, str)
        or not 1 <= len(token) <= 65536
    ):
        raise EngineFailure("REVERSE_SCAN_RESPONSE_INVALID")
    return token, hits


def fetch_page(
    adapter: OpenSearch, work: dict[str, Any], limit: int
) -> tuple[str, list[dict[str, Any]]]:
    if not 1 <= limit <= 100:
        raise ValueError("Reverse scan pages admit 1 to 100 documents")
    if work["physical_index"] != index_name(UUID(str(work["generation_id"]))):
        raise EngineFailure("REVERSE_SCAN_GENERATION_OWNERSHIP", True)
    if work["scroll_id"] is None:
        response = adapter.request(
            "POST",
            f"/{work['physical_index']}/_search",
            params={"scroll": "60s", "allow_partial_search_results": "false"},
            json={
                "size": limit,
                "sort": ["_doc"],
                "query": {"match_all": {}},
                "version": True,
                "_source": FIELDS,
            },
            max_response_bytes=1048576,
        )
    else:
        response = adapter.request(
            "POST",
            "/_search/scroll",
            json={"scroll": "60s", "scroll_id": work["scroll_id"]},
            max_response_bytes=1048576,
        )
    if response.status_code != 200:
        raise EngineFailure("REVERSE_SCAN_CONTEXT_UNAVAILABLE")
    return parse_page(response.json(), limit)


def discover(engine: Engine, tenant: str) -> None:
    with worker_transaction(engine, tenant) as connection:
        connection.execute(
            text("""INSERT INTO platform.reverse_reconciliation_scan
          (tenant_id,generation_id,placement_bucket,generation_epoch,physical_index)
          SELECT tenant_id,generation_id,placement_bucket,epoch,physical_index
          FROM platform.search_generation WHERE tenant_id=:tenant AND state IN ('building','active')
          ON CONFLICT(tenant_id,generation_id) DO UPDATE SET
            generation_epoch=excluded.generation_epoch,state='pending',scroll_id=NULL,
            lease_token=NULL,lease_until=NULL,next_attempt_at=clock_timestamp(),updated_at=clock_timestamp()
          WHERE platform.reverse_reconciliation_scan.generation_epoch<>excluded.generation_epoch"""),
            {"tenant": tenant},
        )


def claim(engine: Engine, tenant: str) -> dict[str, Any] | None:
    with worker_transaction(engine, tenant) as connection:
        row = (
            connection.execute(
                text("""WITH candidate AS (
          SELECT s.tenant_id,s.generation_id FROM platform.reverse_reconciliation_scan s
          JOIN platform.search_generation g ON g.tenant_id=s.tenant_id AND g.generation_id=s.generation_id
          WHERE s.tenant_id=:tenant AND s.generation_epoch=g.epoch AND g.state IN ('building','active')
          AND ((s.state IN ('pending','idle') AND s.next_attempt_at<=clock_timestamp())
            OR (s.state='scanning' AND s.lease_until<=clock_timestamp()))
          ORDER BY s.next_attempt_at,s.generation_id FOR UPDATE OF s SKIP LOCKED LIMIT 1)
          UPDATE platform.reverse_reconciliation_scan s SET state='scanning',lease_token=:token,
            lease_until=clock_timestamp()+interval '30 seconds',attempts=s.attempts+1,
            scroll_id=CASE WHEN s.state='scanning' THEN NULL ELSE s.scroll_id END,
            restart_count=s.restart_count+CASE WHEN s.state='scanning' THEN 1 ELSE 0 END,
            updated_at=clock_timestamp()
          FROM candidate c WHERE s.tenant_id=c.tenant_id AND s.generation_id=c.generation_id RETURNING s.*"""),
                {"tenant": tenant, "token": uuid4()},
            )
            .mappings()
            .one_or_none()
        )
        return dict(row) if row else None


def _close(adapter: OpenSearch, token: str | None) -> None:
    if token:
        try:
            adapter.request("DELETE", "/_search/scroll", json={"scroll_id": [token]})
        except Exception:
            pass  # The 60-second context expiry bounds orphaned engine resources.


def process(engine: Engine, adapter: OpenSearch, work: dict[str, Any], limit: int = 100) -> bool:
    token: str | None = None
    try:
        token, hits = fetch_page(adapter, work, limit)
        findings: list[Finding] = []
        repairs: dict[str, list[str]] = defaultdict(list)
        with worker_transaction(engine, work["tenant_id"]) as connection:
            owned = connection.execute(
                text(
                    "SELECT 1 FROM platform.reverse_reconciliation_scan WHERE "
                    + OWNED
                    + " FOR UPDATE"
                ),
                work,
            ).scalar_one_or_none()
            generation = (
                connection.execute(
                    text("""SELECT epoch,state FROM platform.search_generation
              WHERE tenant_id=:tenant_id AND generation_id=:generation_id FOR SHARE"""),
                    work,
                )
                .mappings()
                .one_or_none()
            )
            if (
                owned is None
                or generation is None
                or generation["epoch"] != work["generation_epoch"]
                or generation["state"] not in ("building", "active")
            ):
                raise LeaseLost()
            items = list(
                {
                    body["item_id"]
                    for hit in hits
                    if isinstance(body := hit.get("_source"), dict)
                    and body.get("tenant_id") == work["tenant_id"]
                    and isinstance(body.get("item_id"), str)
                    and 1 <= len(body["item_id"]) <= 128
                }
            )
            rows = (
                connection.execute(
                    text("""SELECT item_id,source_id,incarnation,head_revision,
              projection_revision,lifecycle FROM platform.canonical_item
              WHERE tenant_id=:tenant_id AND item_id=ANY(CAST(:items AS text[]))"""),
                    {**work, "items": items},
                )
                .mappings()
                .all()
            )
            canonical = {row["item_id"]: dict(row) for row in rows}
            for hit in hits:
                body = hit.get("_source", {})
                finding = classify(
                    work["tenant_id"],
                    hit,
                    canonical.get(body.get("item_id")) if isinstance(body, dict) else None,
                )
                if finding:
                    findings.append(finding)
                    if not finding.replacement and finding.item_id and finding.source_id:
                        repairs[finding.source_id].append(finding.item_id)
        # Enqueue supported canonical work BEFORE advancing the scan checkpoint.
        # A crash here repeats idempotent requests; it never skips durable repair.
        for source, items in repairs.items():
            request_items(
                engine, work["tenant_id"], source, sorted(set(items)), "reverse_engine_scan"
            )
        with worker_transaction(engine, work["tenant_id"]) as connection:
            if (
                connection.execute(
                    text(
                        "SELECT 1 FROM platform.reverse_reconciliation_scan WHERE "
                        + OWNED
                        + " FOR UPDATE"
                    ),
                    work,
                ).scalar_one_or_none()
                is None
            ):
                raise LeaseLost()
            # Recheck generation epoch under the lock before durable findings.
            generation = connection.execute(
                text("""SELECT 1 FROM platform.search_generation
              WHERE tenant_id=:tenant_id AND generation_id=:generation_id AND epoch=:generation_epoch
                AND state IN ('building','active') FOR SHARE"""),
                work,
            ).scalar_one_or_none()
            if generation is None:
                raise LeaseLost()
            for finding in findings:
                connection.execute(
                    text("""INSERT INTO platform.reverse_reconciliation_finding
                  (tenant_id,generation_id,generation_epoch,document_digest,kind,repair_action)
                  VALUES(:tenant_id,:generation_id,:generation_epoch,:digest,:kind,:action)
                  ON CONFLICT(tenant_id,generation_id,generation_epoch,document_digest,kind)
                  DO UPDATE SET observations=platform.reverse_reconciliation_finding.observations+1,last_seen_at=clock_timestamp()"""),
                    {
                        **work,
                        "digest": finding.digest,
                        "kind": finding.kind,
                        "action": "generation_replacement_required"
                        if finding.replacement
                        else "canonical_reconciliation",
                    },
                )
                if finding.replacement:
                    connection.execute(
                        text("""INSERT INTO platform.generation_repair_request
                      (tenant_id,generation_id,generation_epoch,reason)
                      VALUES(:tenant_id,:generation_id,:generation_epoch,:reason)
                      ON CONFLICT(tenant_id,generation_id,generation_epoch) DO NOTHING"""),
                        {**work, "reason": finding.kind},
                    )
            changed = connection.execute(
                text(
                    """UPDATE platform.reverse_reconciliation_scan SET
              state=:state,scroll_id=:scroll,lease_token=NULL,lease_until=NULL,
              processed_count=processed_count+:count,drift_count=drift_count+:drift,
              completed_cycles=completed_cycles+:completed,completed_at=CASE WHEN :completed=1 THEN clock_timestamp() ELSE completed_at END,
              next_attempt_at=clock_timestamp()+:delay*interval '1 second',last_error_code=NULL,updated_at=clock_timestamp()
              WHERE """
                    + OWNED
                    + " RETURNING 1"
                ),
                {
                    **work,
                    "state": "pending" if hits else "idle",
                    "scroll": token if hits else None,
                    "count": len(hits),
                    "drift": len(findings),
                    "completed": int(not hits),
                    "delay": 0 if hits else 60,
                },
            ).scalar_one_or_none()
            if changed is None:
                raise LeaseLost()
        if not hits:
            _close(adapter, token)
        return True
    except Exception as exc:
        _close(adapter, token or work["scroll_id"])
        with worker_transaction(engine, work["tenant_id"]) as connection:
            connection.execute(
                text(
                    """UPDATE platform.reverse_reconciliation_scan SET
              state='pending',scroll_id=NULL,lease_token=NULL,lease_until=NULL,restart_count=restart_count+1,
              last_error_code=:code,next_attempt_at=clock_timestamp()+interval '10 seconds',updated_at=clock_timestamp()
              WHERE """
                    + OWNED
                ),
                {
                    **work,
                    "code": exc.code
                    if isinstance(exc, EngineFailure)
                    else "REVERSE_SCAN_RESTART_REQUIRED",
                },
            )
        return False


def scan_next(engine: Engine, adapter: OpenSearch, tenant: str, limit: int = 100) -> bool:
    discover(engine, tenant)
    work = claim(engine, tenant)
    return process(engine, adapter, work, limit) if work else False


def main() -> None:
    from search_platform.configuration.settings import Settings
    from search_platform.infrastructure.database import build_engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("scan", "status"))
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--pages", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.pages <= 1000:
        parser.error("--pages must be between 1 and 1000")
    settings = Settings()
    engine = build_engine(settings)
    adapter = OpenSearch(settings)
    try:
        if args.command == "scan":
            for _ in range(args.pages):
                if not scan_next(engine, adapter, args.tenant):
                    break
        with worker_transaction(engine, args.tenant) as connection:
            for table in ("reverse_reconciliation_scan", "generation_repair_request"):
                rows = (
                    connection.execute(
                        text(f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant"),
                        {"tenant": args.tenant},
                    )
                    .mappings()
                    .all()
                )
                # Scroll IDs and lease tokens are internal resources, never output.
                print(
                    json.dumps(
                        {
                            table: [
                                {
                                    key: value
                                    for key, value in row.items()
                                    if key not in ("scroll_id", "lease_token")
                                }
                                for row in rows
                            ]
                        },
                        default=str,
                    )
                )
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
