"""Generation embedding lifecycle against real isolated PostgreSQL, plus pure guards.

HYBRID_TEST_ADMIN_URL opts into a scratch database created and dropped by this module.
No OpenSearch, customer data or real model is used.
"""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError

from search_platform.configuration.hybrid import HybridSettings
from search_platform.contracts.errors import AcceptanceError
from search_platform.hybrid import store
from search_platform.hybrid.contracts import EmbeddingManifest
from search_platform.hybrid.encoder import HTTPEncoder
from search_platform.hybrid.materialized import embedding_input
from search_platform.hybrid.worker import run_once
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.local_provision import provision
from search_platform.projection.store import LeaseLost, worker_transaction


def manifest(**overrides):
    return EmbeddingManifest.model_validate(
        {
            "model_id": "synthetic-job-encoder",
            "artifact_sha256": "sha256:" + "a" * 64,
            "dimensions": 2,
            "pooling": "mean",
            "max_tokens": 512,
            "recipe_version": "materialized-text-1",
            **overrides,
        }
    )


def settings(**overrides):
    return HybridSettings(
        **{
            "search_hybrid_enabled": True,
            "search_hybrid_worker_enabled": True,
            "search_hybrid_embedding_url": "http://encoder/v1/embeddings",
            **overrides,
        }
    )


def test_worker_default_disabled_has_no_database_or_encoder_side_effects():
    engine, encoder = Mock(), Mock()
    assert not run_once(
        engine, HybridSettings(), "unused", uuid4(), "worker", encoder_factory=encoder
    )
    engine.assert_not_called()
    assert not engine.method_calls
    encoder.assert_not_called()
    assert not run_once(
        engine, settings(search_hybrid_worker_enabled=False), "unused", uuid4(), "worker"
    )
    assert not engine.method_calls


def test_worker_requires_both_flags_and_bounded_settings():
    with pytest.raises(ValidationError):
        HybridSettings(search_hybrid_worker_enabled=True)
    for field, value in [
        ("search_hybrid_worker_batch_size", 65),
        ("search_hybrid_worker_lease_seconds", 0),
        ("search_hybrid_worker_retry_limit", 21),
        ("search_hybrid_worker_poll_seconds", 0),
    ]:
        with pytest.raises(ValidationError):
            settings(**{field: value})


@pytest.fixture(scope="module")
def pg():
    if "HYBRID_TEST_ADMIN_URL" not in os.environ:
        pytest.skip("isolated PostgreSQL admin URL required")
    root = create_engine(os.environ["HYBRID_TEST_ADMIN_URL"])
    name = "hybrid_jobs_" + uuid4().hex
    admin = create_engine(root.url.set(database=name))
    worker = create_engine(admin.url)

    @event.listens_for(worker, "begin")
    def role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE search_worker")

    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    # Roles are cluster-scoped; migrations retain an existing worker password.
    worker_password = os.environ.get("WORKER_DB_PASSWORD", "hybrid-jobs-synthetic-worker-password")
    signing_key = "hybrid-jobs-synthetic-test-signing-key"
    try:
        with root.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'CREATE DATABASE "{name}"'))
            # Same bootstrap role required by the ordinary migration suite.
            c.execute(
                text("""DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='search_app')
              THEN CREATE ROLE search_app LOGIN NOBYPASSRLS; END IF; END $$""")
            )
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv("DATABASE_URL", admin.url.render_as_string(hide_password=False))
            monkeypatch.setenv("AUTH_SIGNING_KEY", signing_key)
            monkeypatch.setenv("WORKER_DB_PASSWORD", worker_password)
            command.upgrade(config, "head")
            yield {
                "admin": admin,
                "worker": worker,
                "config": config,
                "worker_url": admin.url.set(username="search_worker", password=worker_password),
                "signing_key": signing_key,
            }
    finally:
        worker.dispose()
        admin.dispose()
        with root.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        root.dispose()


@pytest.fixture
def env(pg):
    tenant = "hybrid-" + uuid4().hex
    provision(pg["admin"], tenant, "source")
    identity = uuid4()
    result = {**pg, "tenant": tenant, "generation": identity}
    with pg["admin"].begin() as c:
        c.execute(
            text("""INSERT INTO platform.search_generation
          (placement_bucket,tenant_id,generation_id,physical_index,state)
          VALUES(0,:tenant,:generation,:index,'building')"""),
            {"tenant": tenant, "generation": identity, "index": "sp-title-v1-" + identity.hex},
        )
    materialize(result)
    try:
        yield result
    finally:
        with pg["admin"].begin() as c:
            for table in (
                "hybrid_embedding_work",
                "hybrid_embedding_cache",
                "hybrid_generation",
                "search_generation",
                "item_materialization",
                "canonical_item",
                "ownership_scope",
                "source_registration",
                "tenant",
            ):
                c.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                )


def materialize(
    env,
    revision=1,
    title="خودکار قرمز",
    lifecycle="active",
    item="item-a",
    catalog=None,
    incarnation=None,
):
    import hashlib

    with env["admin"].begin() as c:
        existing = c.execute(
            text(
                "SELECT incarnation FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id=:item"
            ),
            {"tenant": env["tenant"], "item": item},
        ).scalar_one_or_none()
        incarnation = incarnation or existing or uuid4()
        # Privileged synthetic materializations exercise derived work without engine services.
        c.execute(
            text("""INSERT INTO platform.canonical_item
          (placement_bucket,tenant_id,source_id,item_id,incarnation,head_revision,domain_revision,
           metadata,scope_id,authority_generation,scope_epoch,created_at)
          VALUES(0,:tenant,'source',:item,:incarnation,1,1,'{}','items',1,1,clock_timestamp())
          ON CONFLICT DO NOTHING"""),
            {"tenant": env["tenant"], "item": item, "incarnation": incarnation},
        )
        document = {
            "schema_version": "item-title-v1",
            "tenant_id": env["tenant"],
            "item_id": item,
            "incarnation": str(incarnation),
            "lifecycle": lifecycle,
            "metadata": {} if lifecycle == "tombstoned" else {"title": title},
        }
        if catalog is not None:
            document["catalog"] = catalog
        encoded = canonical_json(document)
        c.execute(
            text("""INSERT INTO platform.item_materialization
          (placement_bucket,tenant_id,item_id,incarnation,source_head_revision,source_domain_revision,
           projection_revision,schema_version,placement_epoch,document,content_hash,dependencies,materialized_at)
          VALUES(0,:tenant,:item,:incarnation,:revision,1,:revision,'item-title-v1',1,
            CAST(:document AS jsonb),:hash,'{}',clock_timestamp())
          ON CONFLICT(placement_bucket,tenant_id,item_id) DO UPDATE SET
            incarnation=excluded.incarnation,source_head_revision=excluded.source_head_revision,
            projection_revision=excluded.projection_revision,document=excluded.document,
            content_hash=excluded.content_hash,materialized_at=excluded.materialized_at"""),
            {
                "tenant": env["tenant"],
                "item": item,
                "incarnation": incarnation,
                "revision": revision,
                "document": encoded,
                "hash": "sha256:" + hashlib.sha256(encoded.encode()).hexdigest(),
            },
        )


def bind(env, **options):
    store.bind(
        env["worker"],
        env["tenant"],
        env["generation"],
        manifest(),
        enabled=options.get("enabled", True),
    )


def claimed(env, **options):
    store.sync_current(env["worker"], env["tenant"], env["generation"])
    return store.claim(env["worker"], env["tenant"], env["generation"], "worker", **options)


def rows(env, table="hybrid_embedding_work"):
    with env["admin"].connect() as c:
        return [
            dict(row)
            for row in c.execute(
                text(f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant"),
                {"tenant": env["tenant"]},
            ).mappings()
        ]


def encoder_factory(env, calls, *, status=200, callback=None):
    def factory(config, profile):
        def handler(request):
            assert env["worker"].pool.checkedout() == 0
            calls.append(json.loads(request.content))
            if callback:
                callback()
            return httpx.Response(
                status,
                json={"model": profile.model_id, "data": [{"index": 0, "embedding": [3, 4]}]},
            )

        return HTTPEncoder(config, profile, transport=httpx.MockTransport(handler))

    return factory


def test_migration_round_trip_preserves_lexical_schema_and_checks_head(pg):
    with pg["admin"].connect() as c:
        assert (
            c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == SCHEMA_REVISION
        )
        assert c.execute(text("SELECT count(*) FROM platform.search_generation")).scalar_one() == 0
    command.downgrade(pg["config"], "0104")
    command.upgrade(pg["config"], "head")


def test_binding_defaults_off_is_idempotent_and_model_is_immutable(env):
    bind(env, enabled=False)
    assert claimed(env) is None
    assert not rows(env)
    bind(env)
    assert not store.status(env["worker"], env["tenant"], env["generation"])["enabled"]
    with pytest.raises(AcceptanceError):
        store.bind(
            env["worker"],
            env["tenant"],
            env["generation"],
            manifest(artifact_sha256="sha256:" + "b" * 64),
        )
    with pytest.raises(DBAPIError):
        with env["admin"].begin() as c:
            c.execute(
                text("UPDATE platform.hybrid_generation SET manifest='{}' WHERE tenant_id=:tenant"),
                {"tenant": env["tenant"]},
            )
    with pytest.raises(DBAPIError, match="Preserve embedding"):
        command.downgrade(env["config"], "0104")


def test_enabled_worker_backfills_and_reuses_vector_after_commercial_change(env):
    bind(env)
    calls = []
    factory = encoder_factory(env, calls)
    assert run_once(
        env["worker"],
        settings(),
        env["tenant"],
        env["generation"],
        "worker",
        encoder_factory=factory,
    )
    assert rows(env)[0]["state"] == "completed" and len(calls) == 1
    materialize(
        env, revision=2, catalog={"offers": [{"price_amount": 1234, "stock_state": "in_stock"}]}
    )
    run_once(
        env["worker"],
        settings(),
        env["tenant"],
        env["generation"],
        "worker",
        encoder_factory=factory,
    )
    assert rows(env)[0]["projection_revision"] == 2 and rows(env)[0]["state"] == "completed"
    assert len(calls) == len(rows(env, "hybrid_embedding_cache")) == 1
    assert not run_once(
        env["worker"],
        settings(),
        env["tenant"],
        env["generation"],
        "worker",
        encoder_factory=factory,
    )


def test_content_change_reencodes_and_same_content_across_generations_reuses_cache(env):
    bind(env)
    calls = []
    factory = encoder_factory(env, calls)
    run_once(
        env["worker"], settings(), env["tenant"], env["generation"], "w", encoder_factory=factory
    )
    materialize(env, revision=2, title="خودکار آبی")
    run_once(
        env["worker"], settings(), env["tenant"], env["generation"], "w", encoder_factory=factory
    )
    assert len(calls) == 2
    second = uuid4()
    with env["admin"].begin() as c:
        c.execute(
            text("""INSERT INTO platform.search_generation(placement_bucket,tenant_id,generation_id,physical_index,state)
          VALUES(0,:tenant,:generation,:index,'building')"""),
            {"tenant": env["tenant"], "generation": second, "index": "sp-title-v1-" + second.hex},
        )
    store.bind(env["worker"], env["tenant"], second, manifest(), enabled=True)
    run_once(env["worker"], settings(), env["tenant"], second, "w", encoder_factory=factory)
    assert len(calls) == 2 and all(r["state"] == "completed" for r in rows(env))


@pytest.mark.parametrize("lifecycle", ["tombstoned", "unpublished"])
def test_nonsearchable_items_clear_result_and_never_request_inference(env, lifecycle):
    bind(env)
    first = claimed(env)
    store.finish(env["worker"], first, [0.6, 0.8])
    materialize(env, revision=2, lifecycle=lifecycle)
    assert claimed(env) is None
    assert rows(env)[0]["state"] == "skipped" and rows(env)[0]["result_input_sha256"] is None


@pytest.mark.parametrize(
    "change", ["revision", "incarnation", "retire", "retained", "reactivated", "pause", "resume"]
)
def test_stale_attempt_cannot_publish_after_authority_changes(env, change):
    bind(env)
    job = claimed(env)
    if change == "revision":
        materialize(env, revision=2, title="new title")
    elif change == "incarnation":
        materialize(env, revision=2, incarnation=uuid4())
    elif change == "retire":
        with env["admin"].begin() as c:
            c.execute(
                text("""UPDATE platform.search_generation SET epoch=epoch+1,version=version+1,
              state='retired' WHERE tenant_id=:tenant"""),
                {"tenant": env["tenant"]},
            )
    elif change in ("retained", "reactivated"):
        with env["admin"].begin() as c:
            states = (
                ("active", "retained", "active")
                if change == "reactivated"
                else ("active", "retained")
            )
            for state in states:
                c.execute(
                    text(
                        "UPDATE platform.search_generation SET state=:state,version=version+1 WHERE tenant_id=:tenant"
                    ),
                    {"tenant": env["tenant"], "state": state},
                )
    else:
        store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
        if change == "resume":
            store.set_enabled(env["worker"], env["tenant"], env["generation"], True)
    with pytest.raises(LeaseLost):
        store.finish(env["worker"], job, [0.6, 0.8])
    assert not rows(env, "hybrid_embedding_cache")


def test_pause_resume_reconciles_missed_updates_and_fences_old_token(env):
    bind(env)
    old = claimed(env)
    store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
    materialize(env, revision=2, title="new while paused")
    assert store.sync_current(env["worker"], env["tenant"], env["generation"]) == 0
    assert store.claim(env["worker"], env["tenant"], env["generation"], "w") is None
    store.set_enabled(env["worker"], env["tenant"], env["generation"], True)
    current = claimed(env)
    assert current["projection_revision"] == 2 and current["lease_token"] != old["lease_token"]
    store.finish(env["worker"], current, [0.6, 0.8])


def test_expired_lease_is_reclaimed_and_old_worker_cannot_finish(env):
    bind(env)
    old = claimed(env)
    with env["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.hybrid_embedding_work SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"]},
        )
    new = claimed(env)
    assert new["attempts"] == 2 and new["lease_token"] != old["lease_token"]
    with pytest.raises(LeaseLost):
        store.finish(env["worker"], old, [0.6, 0.8])
    store.finish(env["worker"], new, [0.6, 0.8])


def test_retry_limit_and_expired_last_attempt_quarantine_without_blocking_lexical_state(env):
    bind(env)
    job = claimed(env)
    store.retry(env["worker"], job, retries=1)
    assert rows(env)[0]["state"] == "quarantined"
    store.set_enabled(env["worker"], env["tenant"], env["generation"], False)
    store.set_enabled(env["worker"], env["tenant"], env["generation"], True)
    claimed(env, retries=1)
    with env["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.hybrid_embedding_work SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"]},
        )
    assert claimed(env, retries=1) is None
    assert rows(env)[0]["state"] == "quarantined"
    with env["admin"].connect() as c:
        for table in ("index_work", "visibility_work", "outbox"):
            assert (
                c.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": env["tenant"]},
                ).scalar_one()
                == 0
            )


def test_encoder_outage_is_durable_redacted_retry_not_success(env):
    bind(env)
    calls = []
    run_once(
        env["worker"],
        settings(),
        env["tenant"],
        env["generation"],
        "w",
        encoder_factory=encoder_factory(env, calls, status=503),
    )
    job = rows(env)[0]
    assert job["state"] == "retry_wait" and job["last_error_code"] == "EMBEDDING_UNAVAILABLE"
    assert job["result_input_sha256"] is None and not rows(env, "hybrid_embedding_cache")


def test_reducing_retry_limit_quarantines_existing_waiting_work(env):
    bind(env)
    store.retry(env["worker"], claimed(env), retries=5)
    assert (
        store.claim(env["worker"], env["tenant"], env["generation"], "new-worker", retries=1)
        is None
    )
    assert rows(env)[0]["state"] == "quarantined"


def test_disabling_worker_during_inference_prevents_publication(env):
    bind(env)
    config = settings()

    def disable():
        config.search_hybrid_worker_enabled = False

    run_once(
        env["worker"],
        config,
        env["tenant"],
        env["generation"],
        "w",
        encoder_factory=encoder_factory(env, [], callback=disable),
    )
    assert not rows(env, "hybrid_embedding_cache")
    assert rows(env)[0]["state"] == "processing"


def test_encoding_race_keeps_stale_result_outside_cache(env):
    bind(env)
    run_once(
        env["worker"],
        settings(),
        env["tenant"],
        env["generation"],
        "w",
        encoder_factory=encoder_factory(
            env, [], callback=lambda: materialize(env, revision=2, title="changed")
        ),
    )
    assert not rows(env, "hybrid_embedding_cache")


def test_concurrent_claims_do_not_duplicate_jobs(env):
    bind(env)
    for index in range(5):
        materialize(env, item=f"item-{index}")
    store.sync_current(env["worker"], env["tenant"], env["generation"], 2)
    assert len(rows(env)) == 2
    store.sync_current(env["worker"], env["tenant"], env["generation"], 64)
    with ThreadPoolExecutor(max_workers=4) as executor:
        jobs = list(
            executor.map(
                lambda i: store.claim(env["worker"], env["tenant"], env["generation"], f"w-{i}"),
                range(8),
            )
        )
    claimed_jobs = [job for job in jobs if job]
    assert len(claimed_jobs) == len({job["item_id"] for job in claimed_jobs}) == 6


def test_forced_rls_app_denial_foreign_read_and_insert(env):
    bind(env)
    claimed(env)
    foreign = "foreign-" + uuid4().hex
    with worker_transaction(env["worker"], foreign) as c:
        assert (
            c.execute(text("SELECT count(*) FROM platform.hybrid_embedding_work")).scalar_one() == 0
        )
    with pytest.raises(AcceptanceError) as error:
        store.status(env["worker"], foreign, env["generation"])
    assert error.value.status == 404
    with pytest.raises(DBAPIError):
        with worker_transaction(env["worker"], foreign) as c:
            c.execute(
                text("""INSERT INTO platform.hybrid_generation
              (placement_bucket,tenant_id,generation_id,space_id,manifest)
              VALUES(0,:tenant,:generation,:space,CAST(:manifest AS jsonb))"""),
                {
                    "tenant": env["tenant"],
                    "generation": uuid4(),
                    "space": manifest().space_id,
                    "manifest": manifest().model_dump_json(),
                },
            )
    with pytest.raises(DBAPIError):
        with env["admin"].begin() as c:
            c.execute(text("SET LOCAL ROLE search_app"))
            c.execute(text("SELECT * FROM platform.hybrid_embedding_cache"))
    with env["admin"].connect() as c:
        assert c.execute(
            text(
                "SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM pg_class WHERE relname IN ('hybrid_generation','hybrid_embedding_work','hybrid_embedding_cache')"
            )
        ).scalar_one()


@pytest.mark.parametrize("vector", [[0, 0], [1], [1, "bad"], [3, 4]])
def test_database_rejects_invalid_cached_vectors(env, vector):
    with pytest.raises(DBAPIError):
        with worker_transaction(env["worker"], env["tenant"]) as c:
            c.execute(
                text("""INSERT INTO platform.hybrid_embedding_cache
              (placement_bucket,tenant_id,source_id,space_id,input_sha256,dimensions,vector)
              VALUES(0,:tenant,'source',:space,:hash,2,CAST(:vector AS jsonb))"""),
                {
                    "tenant": env["tenant"],
                    "space": manifest().space_id,
                    "hash": "sha256:" + "0" * 64,
                    "vector": json.dumps(vector),
                },
            )


def test_cache_race_with_incompatible_dimensions_cannot_complete_work(env):
    bind(env)
    job = claimed(env)
    with env["admin"].begin() as c:
        c.execute(
            text("""INSERT INTO platform.hybrid_embedding_cache
          (placement_bucket,tenant_id,source_id,space_id,input_sha256,dimensions,vector)
          VALUES(0,:tenant_id,:source_id,:space_id,:input_sha256,3,'[1,0,0]')"""),
            job,
        )
    with pytest.raises(ValueError, match="dimensions"):
        store.finish(env["worker"], job, [0.6, 0.8])
    assert rows(env)[0]["state"] == "processing"


def test_cached_vectors_cannot_be_updated_by_worker_or_admin(env):
    bind(env)
    store.finish(env["worker"], claimed(env), [0.6, 0.8])
    for engine in (env["worker"], env["admin"]):
        with pytest.raises(DBAPIError):
            with worker_transaction(engine, env["tenant"]) as c:
                c.execute(
                    text(
                        "UPDATE platform.hybrid_embedding_cache SET vector='[1,0]' WHERE tenant_id=:tenant"
                    ),
                    {"tenant": env["tenant"]},
                )


def test_recipe_uses_stable_content_and_quarantines_corrupt_materialization(env):
    catalog = {
        "brand_name": "برند",
        "model_name": "A15-128",
        "identifiers": ["SKU-1"],
        "description": "توضیح",
        "attributes": [{"key": "color", "kind": "categorical", "labels": ["قرمز"]}],
        "offers": [{"price_amount": 123}],
        "sales": 99,
    }
    materialize(env, revision=2, catalog=catalog)
    with env["admin"].connect() as c:
        row = dict(
            c.execute(
                text(
                    "SELECT m.*,i.source_id FROM platform.item_materialization m JOIN platform.canonical_item i USING(placement_bucket,tenant_id,item_id) WHERE m.tenant_id=:tenant"
                ),
                {"tenant": env["tenant"]},
            )
            .mappings()
            .one()
        )
    content, fingerprint = embedding_input(row, manifest())
    assert all(value in content for value in ("برند", "A15-128", "SKU-1", "قرمز", "توضیح"))
    assert "123" not in content and "99" not in content
    bind(env)
    with env["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.item_materialization SET content_hash=:hash WHERE tenant_id=:tenant"
            ),
            {"tenant": env["tenant"], "hash": "sha256:" + "0" * 64},
        )
    assert claimed(env) is None
    assert rows(env)[0]["state"] == "quarantined"


def test_separate_cli_process_recovers_binding_and_completion(env):
    bind(env)
    store.finish(env["worker"], claimed(env), [0.6, 0.8])
    environment = {
        **os.environ,
        "PYTHONPATH": "src",
        "DATABASE_URL": env["worker_url"].render_as_string(hide_password=False),
        "AUTH_SIGNING_KEY": env["signing_key"],
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "search_platform.hybrid.jobs",
            "status",
            "--tenant",
            env["tenant"],
            "--generation",
            str(env["generation"]),
        ],
        capture_output=True,
        text=True,
        env=environment,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    recovered = json.loads(result.stdout)
    assert recovered["space_id"] == manifest().space_id and recovered["states"] == {"completed": 1}
