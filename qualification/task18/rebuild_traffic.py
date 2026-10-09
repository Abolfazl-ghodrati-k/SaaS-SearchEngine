"""Normal configuration rebuild/activation/retained rollback on one 20k-root tenant.

Interactive barriers let the host collect concurrent open-loop traffic. The
corpus remains owned by cleanup_scale; this controller never cleans other data.
"""

import json
import logging
import os
import time
from contextlib import ExitStack
from pathlib import Path

import pytest
import test_profile_search as profiles
from fastapi.testclient import TestClient
from persistent_workers import Workers
from sqlalchemy import create_engine, text
from test_generation_rollback import finish_rollback, request_rollback
from test_plan_generation_activation import take_activation
from test_rich_profile_search import rich_fields, traversal

from search_platform.configuration.settings import Settings
from search_platform.indexing import plan_activation
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.main import app


def main():
    logging.getLogger().setLevel(logging.WARNING)
    manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
    tenant = manifest["tenants"][1]
    with ExitStack() as resources:
        settings = Settings()
        admin = create_engine(os.environ["TEST_ADMIN_URL"])
        resources.callback(admin.dispose)
        runtime = build_engine(settings)
        resources.callback(runtime.dispose)
        worker_settings = Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
        worker = build_engine(worker_settings)
        resources.callback(worker.dispose)
        adapter = OpenSearch(settings)
        resources.callback(adapter.close)

        class RenewingClient(TestClient):
            def request(self, method, url, **kwargs):
                # Long rebuilds renew the trusted fixture credential; every API
                # transaction still checks current canonical registration.
                if str(url).startswith("/v1/"):
                    fresh = issue_token(
                        settings,
                        tenant["tenant"],
                        tenant["source"],
                        tenant["principal"],
                        tenant["credential_version"],
                    )
                    kwargs["headers"] = {
                        **(kwargs.get("headers") or {}),
                        "Authorization": "Bearer " + fresh,
                    }
                return super().request(method, url, **kwargs)

        client = resources.enter_context(RenewingClient(app))
        token = issue_token(
            settings,
            tenant["tenant"],
            tenant["source"],
            tenant["principal"],
            tenant["credential_version"],
        )
        f = dict(
            settings=settings,
            admin=admin,
            runtime=runtime,
            worker=worker,
            worker_settings=worker_settings,
            adapter=adapter,
            client=client,
            tenants=[tenant["tenant"], tenant["tenant"]],
            tokens=[token, token],
        )
        patch = pytest.MonkeyPatch()
        resources.callback(patch.undo)
        patch.setattr(profiles, "profile_fields_original", profiles.profile_fields, raising=False)
        patch.setattr(profiles, "profile_fields", rich_fields)
        queries = [
            dict(q="shared", size=4, facets=["brand", "group", "source"]),
            dict(q="shared", size=4, grouping="canonical_group", facets=["brand"]),
            dict(
                q="shared",
                size=4,
                currency="USD",
                amount_scale=2,
                filters=[dict(field="stock", operator="equals", value="in_stock")],
                sort=dict(field="price", direction="asc"),
                facets=["seller", "price"],
            ),
            dict(q="loadbucket0000", size=4),
        ]

        def results():
            values = []
            for query in queries:
                response = profiles.search(f, query)
                assert response.status_code == 200, response.text
                value = response.json()
                values.append(
                    {
                        key: value[key]
                        for key in (
                            "items",
                            "item_total",
                            "group_total",
                            "facets",
                            "selected_offers",
                        )
                    }
                )
            return values

        before = results()
        cursor_query = dict(
            q="shared",
            size=1,
            grouping="canonical_group",
            sort=dict(field="identifier", direction="desc"),
        )
        pages = traversal(f, cursor_query)
        previous = tenant["generation"]
        if os.environ.get("TASK18_FINISH_VISIBILITY") == "true":
            with Workers(f, 4, stages=3, stage_wait_seconds=2400) as visibility_consumers:
                stages = visibility_consumers.converge(f)
            after = results()
            after_pages = traversal(f, cursor_query)
            with admin.connect() as c:
                pending = c.execute(
                    text(
                        "SELECT count(*) FROM platform.visibility_work WHERE tenant_id=:t AND state NOT IN ('completed','cancelled','quarantined')"
                    ),
                    dict(t=tenant["tenant"]),
                ).scalar_one()
                rollback = (
                    c.execute(
                        text(
                            "SELECT status,processed_count FROM platform.generation_rollback WHERE rollback_id='f966e87f-debb-4c3d-90ab-17421d4ebf7a'"
                        )
                    )
                    .mappings()
                    .one()
                )
            assert (
                pending == 0
                and rollback["status"] == "rolled_back"
                and rollback["processed_count"] == 20000
            )
            evidence = dict(
                scope="Final normal visibility convergence after committed owned 20k-root rollback; expiry remains canonical",
                aggregate_stage_wait_seconds=2400,
                stages=stages,
                serving_queries=queries,
                serving_results=after,
                pages=after_pages,
                pending_visibility=pending,
                rollback=dict(rollback),
                consumer_error_log_tails=visibility_consumers.log_tails,
            )
            output = Path("/evidence/finish-rebuild-rollback-final-convergence.json")
            assert not output.exists()
            output.write_text(json.dumps(evidence, indent=2, default=str))
            print("FINAL_VISIBILITY_CONVERGED", flush=True)
            return
        if os.environ.get("TASK18_REBUILD_DIAGNOSE") == "true":
            existing = os.environ.get("TASK18_DIAGNOSTIC_ROLLBACK_ID")
            response, identifier = request_rollback(f, previous["generation_id"], existing)
            assert response.status_code == 202 or (existing and response.status_code == 200), (
                response.text
            )
            with Workers(f, 4, stages=1536) as rollback_consumers:
                rolled_back = finish_rollback(
                    f, identifier, limit=512, converge=rollback_consumers.converge
                )
            assert rolled_back["status"] == "rolled_back", rolled_back
            after = results()
            after_pages = traversal(f, cursor_query)
            evidence = dict(
                queries=queries,
                rebuilt=before,
                retained=after,
                rebuilt_pages=pages,
                retained_pages=after_pages,
                rollback=rolled_back,
                equal=before == after and pages == after_pages,
            )
            output = Path("/evidence/finish-rebuild-parity-diagnostic.json")
            assert not output.exists()
            output.write_text(json.dumps(evidence, indent=2, default=str))
            print(json.dumps(evidence, default=str), flush=True)
            return
        print("REBUILD_TRAFFIC_READY", flush=True)
        input()
        started = time.perf_counter()
        consumers = resources.enter_context(Workers(f, 4, stages=1536))
        target, activate = profiles.replacement_profile(
            f,
            previous,
            9,
            rebuild_batches=512,
            catchup_batches=512,
            validation_batches=512,
            converge=lambda fixture, generation: consumers.converge(fixture),
            on_rebuilt=lambda: consumers.__exit__(None, None, None),
            baseline_retry=True,
            resume_constructed=os.environ.get("TASK18_REBUILD_RESUME") == "true",
        )
        assert results() == before and traversal(f, cursor_query) == pages
        prepared = time.perf_counter() - started
        activate()
        assert plan_activation.process(worker, adapter, take_activation(f)) == "active"
        assert results() == before and traversal(f, cursor_query) == pages
        print("REBUILD_ACTIVE_ROLLBACK_READY", flush=True)
        input()
        rollback_start = time.perf_counter()
        response, identifier = request_rollback(f, previous["generation_id"])
        assert response.status_code == 202, response.text
        assert finish_rollback(f, identifier, limit=512)["status"] == "rolled_back"
        assert results() == before and traversal(f, cursor_query) == pages
        with admin.connect() as c:
            roots = c.execute(
                text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t"),
                dict(t=tenant["tenant"]),
            ).scalar_one()
        assert roots == 20000
        result = dict(
            scope="single workstation; actual normal managed configuration/rebuild/activation/retained rollback under separately recorded traffic",
            tenant=tenant["tenant"],
            roots=roots,
            previous=previous,
            target=target,
            rebuild_catchup_validation_seconds=prepared,
            consumer_processes=4,
            consumer_initialization_seconds=consumers.startup_seconds,
            consumer_stage_records=consumers.records,
            consumer_failed_attempts=sum(row["failed_attempts"] for row in consumers.records),
            consumer_error_log_tails=consumers.log_tails,
            rollback_seconds=time.perf_counter() - rollback_start,
            configuration_before_registry_revision=1,
            configuration_after_registry_revision=2,
            identifier_weight_before=10,
            identifier_weight_after=9,
            canonical_eligible_results_and_full_grouped_traversal_equal=True,
        )
        name = os.environ.get("TASK18_REBUILD_RUN", "finish-rebuild-under-traffic")
        assert name.startswith("finish-") and "/" not in name
        Path("/evidence/" + name + ".json").write_text(json.dumps(result, indent=2, default=str))
        print("REBUILD_ROLLBACK_FINISHED", json.dumps(result, default=str), flush=True)


if __name__ == "__main__":
    main()
