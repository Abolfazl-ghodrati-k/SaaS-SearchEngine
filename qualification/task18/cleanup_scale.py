"""Remove only a verified Task18 corpus namespace after its evidence is saved."""

import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text
from test_acceptance import cleanup_tenants
from test_indexing import cleanup_indexes, delete_fixture_indexes
from test_profile_search import cleanup_second_profile

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name
from search_platform.infrastructure.opensearch import OpenSearch


def main():
    manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
    run = manifest["run"]
    if len(run) != 12 or any(c not in "0123456789abcdef" for c in run):
        raise ValueError("Owned corpus identity invalid")
    prefix = "task18-load-" + run + "-"
    declared = [row["tenant"] for row in manifest["tenants"]] + [prefix + "unauthorized"]
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    adapter = OpenSearch(Settings())
    try:
        with admin.connect() as connection:
            actual = (
                connection.execute(
                    text(
                        "SELECT tenant_id FROM platform.tenant WHERE starts_with(tenant_id,:prefix) ORDER BY tenant_id"
                    ),
                    {"prefix": prefix},
                )
                .scalars()
                .all()
            )
            before = (
                connection.execute(text("SELECT tenant_id FROM platform.tenant ORDER BY tenant_id"))
                .scalars()
                .all()
            )
        if set(actual) != set(declared):
            raise ValueError(
                "Owned corpus manifest and registered tenants differ; inspect before cleanup"
            )
        response = adapter.request(
            "GET", "/_cat/indices", params={"format": "json", "h": "index,uuid"}
        )
        assert response.status_code == 200
        indexes_before = {row["index"]: row["uuid"] for row in response.json()}
        owned_names = set()
        for tenant in actual:
            f = {"admin": admin, "adapter": adapter, "tenants": [tenant, tenant]}
            with admin.connect() as connection:
                generations = (
                    connection.execute(
                        text(
                            "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:t"
                        ),
                        {"t": tenant},
                    )
                    .scalars()
                    .all()
                )
            owned_names.update(index_name(value) for value in generations)
            # The controlled rebuild added a second plan whose baseline points
            # back to the original managed generation. Remove that owned FK
            # dependency before the foundational fixture cleanup order.
            cleanup_second_profile(f)
            cleanup_indexes(f, adapter)
            delete_fixture_indexes(adapter, generations)
            with admin.begin() as connection:
                connection.execute(
                    text("DELETE FROM platform.projection_transition WHERE tenant_id=:t"),
                    {"t": tenant},
                )
                connection.execute(
                    text("DELETE FROM platform.item_materialization WHERE tenant_id=:t"),
                    {"t": tenant},
                )
            cleanup_tenants(admin, [tenant, tenant])
        with admin.connect() as connection:
            after = (
                connection.execute(text("SELECT tenant_id FROM platform.tenant ORDER BY tenant_id"))
                .scalars()
                .all()
            )
        assert set(after) == set(before) - set(actual), "Unrelated tenant inventory changed"
        response = adapter.request(
            "GET", "/_cat/indices", params={"format": "json", "h": "index,uuid"}
        )
        assert response.status_code == 200
        indexes_after = {row["index"]: row["uuid"] for row in response.json()}
        assert indexes_after == {
            key: value for key, value in indexes_before.items() if key not in owned_names
        }, "Unrelated physical index identity changed"
        result = {
            "owned_prefix": prefix,
            "removed_tenants": len(actual),
            "unrelated_tenants_preserved": True,
            "unrelated_physical_index_names_and_uuids_preserved": True,
            "manifest_preserved": True,
        }
        Path("/evidence/finish-scale-cleanup.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
    finally:
        adapter.close()
        admin.dispose()


if __name__ == "__main__":
    main()
