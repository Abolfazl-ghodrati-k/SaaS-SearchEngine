"""Reverse generation discovery validates identities and preserves durable checkpoints."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_search import searchable_generation

from search_platform.indexing.document import identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import worker_transaction
from search_platform.reconciliation import reverse


def document(tenant="tenant", item="item", **changes):
    inc = uuid4()
    canonical = {
        "source_id": "source",
        "incarnation": inc,
        "head_revision": 2,
        "projection_revision": 3,
        "lifecycle": "active",
    }
    source = {
        "tenant_id": tenant,
        "item_id": item,
        "source_id": "source",
        "incarnation": str(inc),
        "canonical_revision": 2,
        "projection_revision": 3,
        "searchable": True,
        "lifecycle": "active",
    }
    source.update(changes)
    return {"_id": identity(tenant, item), "_version": 3, "_source": source}, canonical


@pytest.mark.parametrize(
    "change,kind",
    [
        ({"tenant_id": "sensitive-untrusted-tenant-418"}, "foreign_or_missing_tenant"),
        ({"item_id": "bad"}, "invalid_document_identity"),
        ({"projection_revision": True}, "invalid_version_evidence"),
        ({"canonical_revision": 99}, "future_version_conflict"),
    ],
)
def test_invalid_or_foreign_engine_identity_requires_owned_generation_replacement(change, kind):
    hit, canonical = document(**change)
    if change.get("item_id"):
        hit["_id"] = identity("tenant", "item")
    result = reverse.classify("tenant", hit, canonical)
    assert result.kind == kind and result.replacement
    assert result.item_id is None and result.source_id is None
    assert len(result.digest) == 64 and "sensitive-untrusted-tenant-418" not in repr(result)


def test_stale_known_product_uses_existing_canonical_reconciliation():
    hit, canonical = document(canonical_revision=1, projection_revision=2)
    hit["_version"] = 2
    result = reverse.classify("tenant", hit, canonical)
    assert result.item_id == "item" and result.source_id == "source"
    assert result.replacement is False
    fresh, canonical = document()
    assert reverse.classify("tenant", fresh, canonical) is None
    assert reverse.classify("tenant", fresh, None).kind == "orphan_document"


@pytest.mark.parametrize(
    "shards",
    [
        {"total": 2, "successful": 1, "failed": 0},
        {"total": 2, "successful": 1, "failed": 1},
        {"total": 1, "successful": True, "failed": 0},
    ],
)
def test_partial_reverse_page_never_advances_checkpoint(shards):
    with pytest.raises(EngineFailure):
        reverse.parse_page(
            {"timed_out": False, "_shards": shards, "_scroll_id": "token", "hits": {"hits": []}},
            100,
        )


@pytest.fixture
def owned_reverse(indexing):
    yield indexing
    with indexing["admin"].begin() as c:
        for table in (
            "generation_repair_request",
            "reverse_reconciliation_finding",
            "reverse_reconciliation_scan",
        ):
            c.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                {"a": indexing["tenants"][0], "b": indexing["tenants"][1]},
            )


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real dependencies required")
def test_live_reverse_scan_records_orphan_and_fences_expired_lease(owned_reverse):
    f = owned_reverse
    generation = searchable_generation(f, 0, [("item", "Shared")])
    tenant = f["tenants"][0]
    # Isolated failure injection only; production repair never directly mutates
    # an arbitrary engine document or advances canonical projection floors.
    source = f["adapter"].get(generation, tenant, "item")["_source"]
    orphan = {**source, "item_id": "orphan"}
    f["adapter"].request(
        "PUT",
        f"/{index_name(generation)}/_doc/{identity(tenant, 'orphan')}",
        params={"version": 1, "version_type": "external", "refresh": "true"},
        json=orphan,
    ).raise_for_status()
    reverse.discover(f["worker"], tenant)
    abandoned = reverse.claim(f["worker"], tenant)
    assert abandoned is not None
    with f["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.reverse_reconciliation_scan SET lease_until=clock_timestamp()-interval '1 second',scroll_id='abandoned-context' WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )
    work = reverse.claim(f["worker"], tenant)
    assert work["lease_token"] != abandoned["lease_token"] and work["scroll_id"] is None
    assert work["restart_count"] == 1
    assert reverse.process(f["worker"], f["adapter"], work, 100)
    assert reverse.scan_next(f["worker"], f["adapter"], tenant)
    with worker_transaction(f["worker"], tenant) as c:
        findings = c.execute(
            text("SELECT kind,repair_action FROM platform.reverse_reconciliation_finding")
        ).all()
        assert ("orphan_document", "generation_replacement_required") in findings
        request = c.execute(
            text("SELECT state FROM platform.generation_repair_request")
        ).scalar_one()
        assert request == "replacement_required"
        assert (
            c.execute(
                text("SELECT completed_cycles FROM platform.reverse_reconciliation_scan")
            ).scalar_one()
            == 1
        )
    with worker_transaction(f["worker"], f["tenants"][1]) as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.reverse_reconciliation_finding")
            ).scalar_one()
            == 0
        )
