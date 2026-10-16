"""Test-only bootstrap helpers that are not importable from production packages."""

import logging
import time
from uuid import UUID

from sqlalchemy import Engine, text

from search_platform.indexing.document import index_name
from search_platform.indexing.generations import audit, prepare, retire_in_transaction
from search_platform.indexing.store import lock_tenant, refresh_progress
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.projection.store import worker_transaction


def prove_fixture_primary_reads(adapter: OpenSearch, name: str) -> None:
    """Metadata presence is insufficient while a concrete primary recovers."""
    # Wait for this index's primary, using the adapter's existing two-second
    # server readiness budget. Global health queried before metadata appeared
    # does not establish readiness of the subsequently observed concrete index.
    started = time.monotonic()
    health = adapter.request(
        "GET",
        f"/_cluster/health/{name}",
        params={"wait_for_status": "yellow", "wait_for_active_shards": "1", "timeout": "2s"},
    )
    logging.getLogger(__name__).info(
        "fixture_primary_health index=%s http_status=%s elapsed_seconds=%.3f",
        name,
        health.status_code,
        time.monotonic() - started,
    )
    if health.status_code in (404, 408) or health.status_code >= 500:
        raise EngineFailure("ENGINE_UNAVAILABLE")
    if health.status_code != 200:
        raise EngineFailure("GENERATION_INDEX_READINESS_FAILED", True)
    status = health.json()
    logging.getLogger(__name__).info(
        "fixture_primary_health_state index=%s status=%s timed_out=%s active_primary_shards=%s initializing_shards=%s unassigned_shards=%s",
        name,
        status.get("status"),
        status.get("timed_out"),
        status.get("active_primary_shards"),
        status.get("initializing_shards"),
        status.get("unassigned_shards"),
    )
    if (
        status.get("timed_out") is not False
        or status.get("status") not in ("yellow", "green")
        or type(status.get("active_primary_shards")) is not int
        or status["active_primary_shards"] < 1
    ):
        raise EngineFailure("ENGINE_UNAVAILABLE")
    started = time.monotonic()
    response = adapter.request("GET", f"/{name}/_count")
    try:
        diagnostic = response.json()
    except ValueError:
        diagnostic = {}
    error = diagnostic.get("error", {}) if isinstance(diagnostic, dict) else {}
    causes = error.get("root_cause", []) if isinstance(error, dict) else []
    nodes = [error] + (causes[:4] if isinstance(causes, list) else [])
    failure_types = sorted(
        {
            node["type"][:64]
            for node in nodes
            if isinstance(node, dict) and isinstance(node.get("type"), str)
        }
    )
    logging.getLogger(__name__).info(
        "fixture_primary_count index=%s http_status=%s failure_types=%s elapsed_seconds=%.3f",
        name,
        response.status_code,
        failure_types,
        time.monotonic() - started,
    )
    if response.status_code in (404, 408) or response.status_code >= 500:
        raise EngineFailure("ENGINE_UNAVAILABLE")
    if response.status_code != 200:
        raise EngineFailure("GENERATION_INDEX_READINESS_FAILED", True)
    payload = response.json()
    shards = payload.get("_shards", {})
    if (
        type(payload.get("count")) is not int
        or payload["count"] < 0
        or type(shards.get("total")) is not int
        or shards["total"] < 1
        or type(shards.get("successful")) is not int
        or type(shards.get("failed")) is not int
        or shards.get("successful") != shards["total"]
        or shards.get("failed") != 0
    ):
        raise EngineFailure("ENGINE_UNAVAILABLE")


def observe_fixture_primary_reads(adapter: OpenSearch, name: str) -> None:
    """Read readiness has its own bounded phase after exact metadata proof."""
    logger = logging.getLogger(__name__)
    for attempt in range(3):
        started = time.monotonic()
        try:
            prove_fixture_primary_reads(adapter, name)
        except EngineFailure as failure:
            logger.warning(
                "fixture_primary_readiness index=%s attempt=%s code=%s terminal=%s elapsed_seconds=%.3f",
                name,
                attempt + 1,
                failure.code,
                failure.terminal,
                time.monotonic() - started,
            )
            if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal or attempt == 2:
                raise
            time.sleep(2**attempt)
        else:
            logger.info(
                "fixture_primary_readiness index=%s attempt=%s code=ready elapsed_seconds=%.3f",
                name,
                attempt + 1,
                time.monotonic() - started,
            )
            return


def prepare_legacy_fixture(
    engine: Engine, adapter: OpenSearch, tenant: str, generation: UUID
) -> None:
    """Retry only transient idempotent preparation of this owned legacy identity."""
    for attempt in range(3):
        try:
            prepare(engine, adapter, tenant, generation)
            break
        except EngineFailure as failure:
            print(
                "Legacy fixture preparation retry",
                generation,
                attempt + 1,
                failure.code,
                flush=True,
            )
            if failure.code != "ENGINE_UNAVAILABLE" or failure.terminal or attempt == 2:
                raise
            time.sleep(2**attempt)
    # Keep asynchronous construction retries separate from primary-read proof.
    # This phase submits no additional create or document write, and completes
    # before a fixture claims work whose lease assertions require readiness.
    observe_fixture_primary_reads(adapter, index_name(generation))


def activate_legacy_fixture(engine: Engine, tenant: str, generation: UUID) -> None:
    """Activate an unmanaged legacy fixture; managed P1 generations are rejected."""
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        params = {"tenant": tenant, "generation": generation}
        managed = connection.execute(
            text("""SELECT 1 FROM platform.generation_rebuild
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        ).scalar_one_or_none()
        if managed is not None:
            raise ValueError("Managed generations require the safe activation API")
        ready = connection.execute(
            text("""SELECT 1 FROM platform.search_generation g
              WHERE g.tenant_id=:tenant AND g.generation_id=:generation
                AND g.state='building' AND g.seeding_complete
              AND NOT EXISTS (SELECT FROM platform.canonical_item c
                LEFT JOIN platform.item_materialization m
                  USING (placement_bucket,tenant_id,item_id)
                LEFT JOIN platform.index_progress p
                  ON p.placement_bucket=c.placement_bucket AND p.tenant_id=c.tenant_id
                  AND p.item_id=c.item_id AND p.generation_id=g.generation_id
                WHERE c.tenant_id=g.tenant_id AND (m.item_id IS NULL
                  OR m.source_head_revision<c.head_revision OR p.item_id IS NULL
                  OR p.projection_revision<m.projection_revision
                  OR p.incarnation<>c.incarnation))"""),
            params,
        ).scalar_one_or_none()
        if ready is None:
            raise ValueError("Legacy fixture generation is not caught up")
        old = list(
            connection.execute(
                text("""SELECT generation_id FROM platform.search_generation
                  WHERE tenant_id=:tenant AND state='active'"""),
                params,
            ).scalars()
        )
        for previous in old:
            connection.execute(
                text("""UPDATE platform.search_generation SET state='retained',
                  version=version+1,retained_at=clock_timestamp()
                  WHERE tenant_id=:tenant AND generation_id=:previous AND state='active'"""),
                {"tenant": tenant, "previous": previous},
            )
            audit(connection, tenant, previous, "test-fixture")
            retire_in_transaction(connection, tenant, previous)
        connection.execute(
            text("""UPDATE platform.search_generation
              SET state='active',version=version+1,activated_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            params,
        )
        audit(connection, tenant, generation, "test-fixture")
        refresh_progress(connection, tenant)


def withdraw_and_retire_legacy_fixture(engine: Engine, tenant: str, generation: UUID) -> None:
    """Test-only empty-serving ABA setup, never a supported production transition.

    Keep bootstrap-history qualification even though active retirement is now
    forbidden: explicitly withdraw the fixture to retained before retiring it.
    """
    with worker_transaction(engine, tenant) as connection:
        lock_tenant(connection, tenant)
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',
              version=version+1,retained_at=clock_timestamp()
              WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"""),
            {"tenant": tenant, "generation": generation},
        )
        audit(connection, tenant, generation, "test-only-withdrawal")
        retire_in_transaction(connection, tenant, generation)
        refresh_progress(connection, tenant)
