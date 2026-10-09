"""Bounded synthetic physical-corpus builder, separate from ingestion measurement.

Every measured rich anchor uses normal canonical/publication/generation APIs.
Administrative COPY populates plain load roots and exact materialization/index/
visibility proofs only to build a large deterministic physical corpus quickly.
This is deliberately not evidence of canonical ingestion throughput or rebuild.
"""

import hashlib
import json
import logging
import os
import time
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from sqlalchemy import create_engine, text
from test_rich_profile_search import rich

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import canonical_json, convert, identity
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.main import app


def seed_plain(f, generation, count):
    tenant = f["tenants"][0]
    now = datetime.now(timezone.utc)
    for start in range(0, count, 1000):
        records = []
        actions = []
        for number in range(start, min(start + 1000, count)):
            item = f"load-{number:05d}"
            title = f"loadbucket{number // 100:04d} synthetic plain root"
            incarnation = uuid5(NAMESPACE_URL, tenant + ":" + item)
            material = {
                "schema_version": "item-title-v1",
                "tenant_id": tenant,
                "item_id": item,
                "incarnation": str(incarnation),
                "lifecycle": "active",
                "metadata": {"title": title},
            }
            digest = "sha256:" + hashlib.sha256(canonical_json(material).encode()).hexdigest()
            document = convert(
                material,
                tenant,
                item,
                incarnation,
                1,
                1,
                digest,
                include_catalog=True,
                source_id="source",
            )
            document_hash = (
                "sha256:" + hashlib.sha256(canonical_json(document).encode()).hexdigest()
            )
            records.append((item, title, incarnation, material, digest, document_hash))
            actions.extend(
                [
                    {
                        "index": {
                            "_index": generation["physical_index"],
                            "_id": identity(tenant, item),
                            "version": 1,
                            "version_type": "external",
                        }
                    },
                    document,
                ]
            )
        with closing(f["admin"].raw_connection()) as connection:
            with connection.cursor() as cursor:
                with cursor.copy("""COPY platform.canonical_item
                  (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,
                   domain_revision,lifecycle,metadata,scope_id,authority_generation,scope_epoch,created_at,
                   projection_revision)
                  FROM STDIN""") as writer:
                    for item, title, incarnation, material, digest, document_hash in records:
                        writer.write_row(
                            (
                                0,
                                tenant,
                                "source",
                                item,
                                incarnation,
                                1,
                                1,
                                "active",
                                Jsonb({"title": title}),
                                "items",
                                1,
                                1,
                                now,
                                1,
                            )
                        )
                with (
                    cursor.copy("""COPY platform.item_materialization
                  (placement_bucket,tenant_id,item_id,incarnation,source_head_revision,
                   source_domain_revision,projection_revision,schema_version,placement_epoch,
                   document,content_hash,dependencies,state,indexing_state,materialized_at) FROM STDIN""") as writer
                ):
                    for item, title, incarnation, material, digest, document_hash in records:
                        writer.write_row(
                            (
                                0,
                                tenant,
                                item,
                                incarnation,
                                1,
                                1,
                                1,
                                "item-title-v1",
                                1,
                                Jsonb(material),
                                digest,
                                Jsonb([]),
                                "complete",
                                "indexed",
                                now,
                            )
                        )
            connection.commit()
        response = f["adapter"].request(
            "POST",
            "/_bulk",
            content="".join(canonical_json(row) + "\n" for row in actions),
            headers={"Content-Type": "application/x-ndjson"},
        )
        assert response.status_code == 200 and not response.json()["errors"], response.text[:1000]
        with closing(f["admin"].raw_connection()) as connection:
            with connection.cursor() as cursor:
                with (
                    cursor.copy("""COPY platform.index_progress
                  (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
                   canonical_revision,incarnation,materialization_hash,indexed_at) FROM STDIN""") as writer
                ):
                    for item, title, incarnation, material, digest, document_hash in records:
                        writer.write_row(
                            (
                                0,
                                tenant,
                                UUID(generation["generation_id"]),
                                item,
                                1,
                                1,
                                incarnation,
                                digest,
                                now,
                            )
                        )
                with (
                    cursor.copy("""COPY platform.visibility_progress
                  (placement_bucket,tenant_id,generation_id,item_id,projection_revision,
                   canonical_revision,incarnation,materialization_hash,document_hash,visible_at) FROM STDIN""") as writer
                ):
                    for item, title, incarnation, material, digest, document_hash in records:
                        writer.write_row(
                            (
                                0,
                                tenant,
                                UUID(generation["generation_id"]),
                                item,
                                1,
                                1,
                                incarnation,
                                digest,
                                document_hash,
                                now,
                            )
                        )
            connection.commit()
    f["adapter"].refresh(generation["physical_index"])


def main():
    logging.getLogger().setLevel(logging.WARNING)
    manifest_path = Path("/evidence/finish-scale-manifest.json")
    resume = os.environ.get("TASK18_SCALE_RESUME") == "1"
    run = json.loads(manifest_path.read_text())["run"] if resume else uuid4().hex[:12]
    manifest = {
        "run": run,
        "scope": "local synthetic corpus; not regional qualification",
        "seed_method": "normal managed rich anchors, administrative COPY plain load roots; not ingestion throughput",
        "tenants": [],
        "root_count": 0,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    if resume:
        manifest = json.loads(manifest_path.read_text())
    previous_elapsed = manifest.get("elapsed_seconds", 0)
    started = time.perf_counter()
    with ExitStack() as resources:
        settings = Settings()
        admin = create_engine(os.environ["TEST_ADMIN_URL"])
        resources.callback(admin.dispose)
        runtime = build_engine(settings)
        resources.callback(runtime.dispose)
        worker_settings = Settings(database_url=os.environ["TEST_WORKER_URL"])
        worker = build_engine(worker_settings)
        resources.callback(worker.dispose)
        adapter = OpenSearch(settings)
        resources.callback(adapter.close)
        client = resources.enter_context(TestClient(app))
        other = f"task18-load-{run}-unauthorized"
        principal, version = provision(admin, other, "source")
        other_token = issue_token(settings, other, "source", principal, version)
        for number in range(len(manifest["tenants"]), 100):
            tenant = f"task18-load-{run}-{number:03d}"
            principal, version = provision(admin, tenant, "source")
            f = {
                "admin": admin,
                "runtime": runtime,
                "worker": worker,
                "worker_settings": worker_settings,
                "adapter": adapter,
                "client": client,
                "settings": settings,
                "tenants": [tenant, other],
                "tokens": [
                    issue_token(settings, tenant, "source", principal, version),
                    other_token,
                ],
            }
            with admin.connect() as connection:
                existing = connection.execute(
                    text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t"),
                    {"t": tenant},
                ).scalar_one()
                active = (
                    connection.execute(
                        text(
                            "SELECT generation_id,physical_index FROM platform.search_generation WHERE tenant_id=:t AND state='active' AND generation_plan_id IS NOT NULL"
                        ),
                        {"t": tenant},
                    )
                    .mappings()
                    .one_or_none()
                )
            if existing:
                if existing != 20000 or active is None:
                    raise RuntimeError(
                        "Partial owned tenant requires explicit verified cleanup before resume"
                    )
                generation = {
                    "generation_id": str(active["generation_id"]),
                    "physical_index": active["physical_index"],
                }
            else:
                monkeypatch = pytest.MonkeyPatch()
                try:
                    generation, _ = rich(f, monkeypatch, valid_until="2099-01-01T00:00:00Z")
                finally:
                    monkeypatch.undo()
                seed_plain(f, generation, 19997)
            count_response = adapter.request("GET", "/" + generation["physical_index"] + "/_count")
            assert count_response.status_code == 200 and count_response.json()["count"] == 20000
            # Credentials are deliberately short lived; seeding/pauses must not
            # turn an expired fixture token into a false corpus failure.
            f["tokens"][0] = issue_token(settings, tenant, "source", principal, version)
            with admin.connect() as c:
                actual = c.execute(
                    text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t"),
                    {"t": tenant},
                ).scalar_one()
            assert actual == 20000, actual
            response = client.post(
                "/v1/search",
                json={"q": "loadbucket0000", "size": 4},
                headers={"Authorization": "Bearer " + f["tokens"][0]},
            )
            assert response.status_code == 200 and response.json()["item_total"] == 100, (
                response.text
            )
            manifest["tenants"].append(
                {
                    "tenant": tenant,
                    "source": "source",
                    "principal": principal,
                    "credential_version": version,
                    "roots": actual,
                    "generation": generation,
                }
            )
            manifest["root_count"] += actual
            manifest["elapsed_seconds"] = previous_elapsed + time.perf_counter() - started
            Path("/evidence/finish-scale-manifest.json").write_text(json.dumps(manifest, indent=2))
            print(
                json.dumps(
                    {
                        "tenants": number + 1,
                        "roots": manifest["root_count"],
                        "elapsed_seconds": manifest["elapsed_seconds"],
                    }
                ),
                flush=True,
            )
        assert manifest["root_count"] == 2000000
        manifest["completed_at"] = datetime.now(timezone.utc).isoformat()
        manifest["schema_revision"] = "0057"
        manifest_path.write_text(json.dumps(manifest, indent=2))
        print("SCALE_FIXTURE_READY", flush=True)


if __name__ == "__main__":
    main()
