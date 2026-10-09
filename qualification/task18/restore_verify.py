"""Verify an isolated pg_restore, resume imports, reconstruct search, and recheck parity."""

import json
import os
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from restore_fixture import inventory
from sqlalchemy import create_engine, text
from test_plan_generation_activation import take_activation
from test_profile_search import cleanup_second_profile, profile_fields, replacement_profile, search
from test_rich_profile_search import rich_fields

from search_platform.configuration.settings import Settings
from search_platform.indexing import plan_activation
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.ingestion import bulk, objects
from search_platform.main import app
from search_platform.tenancy.authentication import verify_bearer


def main():
    manifest = json.loads(Path("/task18/fixture.json").read_text())
    tenant = manifest["tenant"]
    with ExitStack() as resources:
        admin = create_engine(os.environ["TEST_ADMIN_URL"])
        resources.callback(admin.dispose)
        settings = Settings()
        runtime = build_engine(settings)
        resources.callback(runtime.dispose)
        worker = create_engine(os.environ["TEST_WORKER_URL"])
        resources.callback(worker.dispose)
        adapter = OpenSearch(settings)
        resources.callback(adapter.close)
        with admin.connect() as c:
            assert inventory(c, tenant) == manifest["inventory"], (
                "Restored canonical/configuration/ingestion/generation/recovery inventory differs"
            )
            source = c.execute(
                text(
                    "SELECT principal_id,credential_version FROM platform.source_registration WHERE tenant_id=:t AND source_id='source'"
                ),
                {"t": tenant},
            ).one()
        token = issue_token(settings, tenant, "source", source[0], source[1])
        claims = verify_bearer("Bearer " + token, settings)
        store = objects.ObjectStore(settings.object_storage_directory)
        client = resources.enter_context(TestClient(app))
        f = {
            "admin": admin,
            "runtime": runtime,
            "worker": worker,
            "worker_settings": Settings(database_url=os.environ["TEST_WORKER_URL"]),
            "adapter": adapter,
            "client": client,
            "settings": settings,
            "tenants": [tenant, "unused"],
            "tokens": [token, token],
        }
        old = manifest["generation"]
        response = search(f, {"q": "shared", "size": 4})
        assert response.status_code == 503, response.text
        from search_platform.infrastructure.restore_search import reconstruct

        reconstruction = reconstruct(admin, adapter, tenant)
        assert reconstruction["admission"] == "closed"
        assert search(f, {"q": "shared", "size": 4}).status_code == 403
        import test_profile_search as profiles

        profiles.profile_fields_original = profile_fields
        profiles.profile_fields = rich_fields
        if os.environ.get("QUALIFY_REPLICAS"):
            publication = profiles.registry_publication

            def redundant(*args, **kwargs):
                value = publication(*args, **kwargs)
                value["candidate"]["replicas"] = 2
                return value

            profiles.registry_publication = redundant
        # Old engine files are gone. Keep restored provenance, then construct and
        # validate an independent target through the normal managed lifecycle.
        # The captured fixed GET baseline does not need old engine state.
        target, activate = replacement_profile(f, old, 10)
        activate()
        assert plan_activation.process(worker, adapter, take_activation(f)) == "active"
        with admin.begin() as c:
            c.execute(
                text(
                    "UPDATE platform.source_search_policy SET admitted=true,reason='restore target validated',updated_at=clock_timestamp() WHERE tenant_id=:t"
                ),
                {"t": tenant},
            )
        work = bulk.claim(runtime, claims)
        assert work is not None and bulk.process(runtime, claims, store, work) == "completed"
        from test_capability_parity import converge_item

        converge_item(f, UUID(target["generation_id"]))
        response = search(
            f,
            {
                "q": "shared",
                "size": 4,
                "currency": "USD",
                "amount_scale": 2,
                "filters": [
                    {"field": "stock", "operator": "equals", "value": "in_stock"},
                    {"field": "price", "operator": "range", "value": {"lte": 1300}},
                ],
                "facets": ["seller", "price"],
                "sort": {"field": "price", "direction": "asc"},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert [i["item_id"] for i in result["items"]] == ["a"] and result["selected_offers"] == {
            "a": "blue"
        }
        assert result["facets"]["price"] == [{"value": "1200", "count": 1}]
        assert (
            client.get(
                "/v1/canonical/entities/item/restore-import",
                headers={"Authorization": "Bearer " + token},
            ).status_code
            == 200
        )
        with admin.connect() as c:
            retained = c.execute(
                text(
                    "SELECT count(*) FROM platform.search_generation WHERE tenant_id=:t AND state='retained'"
                ),
                {"t": tenant},
            ).scalar_one()
            assert retained >= 1
        print(
            json.dumps(
                {
                    "canonical_inventory_exact": True,
                    "object_import_resumed": True,
                    "engine_reconstructed_from_canonical": True,
                    "rich_search_parity": True,
                    "retained_evidence_preserved": True,
                    "new_generation": target["generation_id"],
                },
                sort_keys=True,
            ),
            flush=True,
        )
        if os.environ.get("KEEP_RESTORED_FIXTURE"):
            Path("/task18/restored.json").write_text(
                json.dumps({"tenant": tenant, "generation": target}, indent=2)
            )
            print("RESTORED_FIXTURE_RETAINED_FOR_HA", flush=True)
            return
        cleanup_second_profile(f)
        from test_indexing import delete_fixture_indexes

        delete_fixture_indexes(adapter, [UUID(target["generation_id"])])


if __name__ == "__main__":
    main()
