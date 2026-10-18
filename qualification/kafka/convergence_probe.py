"""Check the qualification oracle against isolated real PostgreSQL/OpenSearch drift."""

import json
import sqlite3
import sys
from contextlib import ExitStack, contextmanager

import httpx

sys.path.insert(0, "/app/tests")
sys.path.insert(0, "/qualification/kafka")

from conftest import dependency_inventory
from convergence import audit, canonical_page
from sqlalchemy import text
from test_acceptance import body, post, setup
from test_indexing import indexing
from test_projection import projection
from test_search import searchable_generation

from search_platform.indexing.document import identity, index_name


def checked(f, tenant, adapter=None):
    with sqlite3.connect(":memory:") as ledger:
        ledger.execute(
            "CREATE TABLE expected(item TEXT PRIMARY KEY,hash TEXT,revision INTEGER,lifecycle TEXT,seen INTEGER)"
        )
        return audit(f["admin"], adapter or f["adapter"], tenant, ledger, 1)


class ExpiringScroll:
    def __init__(self, adapter, persistent=False):
        self.adapter, self.persistent, self.expired, self.starts = adapter, persistent, 0, 0

    def request(self, method, path, **kwargs):
        if method == "POST" and path.endswith("/_search"):
            self.starts += 1
        if method == "POST" and path == "/_search/scroll" and (self.persistent or not self.expired):
            self.expired += 1
            return httpx.Response(
                404,
                json={"error": "search_context_missing_exception"},
                request=httpx.Request(method, "https://qualification/_search/scroll"),
            )
        return self.adapter.request(method, path, **kwargs)


def main():
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        f = stack.enter_context(contextmanager(indexing.__wrapped__)(f))
        tenant = f["tenants"][0]
        generation = searchable_generation(f, 0, [("item", "Canonical title")])
        fresh = checked(f, tenant)
        assert fresh["converged"], fresh
        recovering = ExpiringScroll(f["adapter"])
        recovered = checked(f, tenant, recovering)
        assert recovered["converged"] and recovered["engine_scan_attempts"] == 2
        assert recovered["counts"]["engine_active"] == 1
        broken = ExpiringScroll(f["adapter"], persistent=True)
        try:
            checked(f, tenant, broken)
        except httpx.HTTPStatusError:
            assert broken.starts == 3
        else:
            raise AssertionError("Expired contexts must not produce incomplete qualification")
        with f["admin"].begin() as c:
            c.execute(
                text("""UPDATE platform.canonical_item
                  SET metadata=jsonb_set(metadata,'{title}','"Fresh canonical title"')
                  WHERE tenant_id=:t AND item_id='item'"""),
                {"t": tenant},
            )
        stale = checked(f, tenant)
        assert not stale["converged"]
        assert stale["counts"]["materialization_not_fresh"] == 1
        assert stale["counts"]["engine_content_or_version_mismatch"] == 1
        source = f["adapter"].get(generation, tenant, "item")["_source"]
        f["adapter"].request(
            "PUT",
            f"/{index_name(generation)}/_doc/{identity(tenant, 'orphan')}",
            params={"version": 1, "version_type": "external", "refresh": "true"},
            json={**source, "item_id": "orphan"},
        ).raise_for_status()
        orphan = checked(f, tenant)
        assert not orphan["converged"]
        assert orphan["counts"]["orphan_engine_document"] == 1
        other = f["tenants"][1]
        for item in ("a", "A", "z"):
            response = post(
                f,
                body(event_id="walk-" + item, entity={"type": "item", "id": item}),
                token=f["tokens"][1],
            )
            assert response.status_code == 202, response.text
        with f["admin"].begin() as c:
            bucket = c.execute(
                text("SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t"),
                {"t": other},
            ).scalar_one()
            cursor = ""
            seen = []
            while rows := canonical_page(c, other, bucket, cursor, limit=1):
                assert len(rows) == 1
                cursor = rows[0]["item_id"]
                seen.append(cursor)
            assert len(seen) == len(set(seen)) == 3 and set(seen) == {"a", "A", "z"}
        print(
            json.dumps(
                {
                    "fresh_converges": True,
                    "matching_stale_materialization_and_engine_rejected": True,
                    "extra_engine_document_rejected": True,
                    "expired_scroll_restarts_complete_engine_pass": True,
                    "persistent_expiry_fails_after_three_attempts": True,
                    "bounded_native_key_pages_cover_case_distinct_identifiers": True,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    before = dependency_inventory()
    main()
    after = dependency_inventory()
    assert before == after, {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    print(json.dumps({"fixture_resources_restored": True}), flush=True)
