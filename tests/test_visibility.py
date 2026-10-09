import multiprocessing
import os
import time
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import generation, take
from test_indexing import indexing as indexing_fixture
from test_projection import claim as projection_claim
from test_projection import finish, started_processes
from test_projection import projection as projection_fixture

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim, complete, expected_document, process
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import LeaseLost, worker_transaction

indexing = indexing_fixture
projection = projection_fixture
setup = setup_fixture


def rows(fixture, table):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text(f"SELECT * FROM platform.{table} WHERE tenant_id=:tenant ORDER BY item_id"),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .all()
        )


def index_without_refresh(fixture):
    generation_id = generation(fixture)
    fixture["adapter"].request(
        "PUT", f"/{index_name(generation_id)}/_settings", json={"index.refresh_interval": "-1"}
    ).raise_for_status()
    created = post(fixture).json()
    activated = post(
        fixture,
        body(
            event_id="visibility-active",
            domain="lifecycle",
            operation="set_visibility",
            incarnation=created["entity"]["incarnation"],
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": created["result"]["head_revision"],
                "expected_domain_revision": created["result"]["domain_revision"],
            },
            payload={"active": True},
        ),
    )
    assert activated.status_code == 202, activated.text
    while work := projection_claim(fixture):
        finish(fixture, work)
    assert process_index(fixture["worker"], fixture["adapter"], take(fixture))
    return generation_id, activated.json()


def visibility_claim(fixture, lease=30):
    work = claim(fixture["worker"], fixture["tenants"][0], "visibility-test", lease)
    assert work is not None
    return work


def due_now(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.visibility_work SET next_attempt_at=clock_timestamp() WHERE tenant_id=:tenant"
            ),
            {"tenant": fixture["tenants"][0]},
        )


def receipt(fixture, accepted):
    return (
        fixture["client"]
        .get(
            accepted["progress_url"],
            headers={"Authorization": f"Bearer {fixture['tokens'][0]}"},
        )
        .json()
    )


def test_indexed_is_not_visible_until_search_refresh(indexing):
    generation_id, accepted = index_without_refresh(indexing)
    assert receipt(indexing, accepted)["indexing"]["status"] == "indexed"
    work = visibility_claim(indexing)
    assert not process(indexing["worker"], indexing["adapter"], work)
    assert rows(indexing, "visibility_progress") == []
    pending = rows(indexing, "visibility_work")[0]
    assert pending["state"] == "retry_wait"
    assert pending["last_error_code"] == "SEARCH_VISIBILITY_PENDING"

    indexing["adapter"].request("POST", f"/{index_name(generation_id)}/_refresh").raise_for_status()
    due_now(indexing)
    assert process(indexing["worker"], indexing["adapter"], visibility_claim(indexing))
    result = receipt(indexing, accepted)["indexing"]
    assert result["status"] == "visible"
    assert result["visible_at"] is not None


def test_wrong_generation_revision_and_incarnation_cannot_acknowledge(indexing):
    generation_id, _ = index_without_refresh(indexing)
    indexing["adapter"].request("POST", f"/{index_name(generation_id)}/_refresh").raise_for_status()
    work = visibility_claim(indexing)
    wrong_generation = generation(indexing)
    assert not indexing["adapter"].search_visible(
        wrong_generation, expected_document(indexing["worker"], work)
    )
    for changed in (
        {"generation_id": uuid4()},
        {"projection_revision": work["projection_revision"] + 1},
        {"incarnation": uuid4()},
    ):
        with pytest.raises(LeaseLost):
            complete(indexing["worker"], {**work, **changed})
    assert rows(indexing, "visibility_progress") == []
    assert process(indexing["worker"], indexing["adapter"], work)


def test_duplicate_visibility_is_idempotent_and_stale_cannot_regress(indexing):
    generation_id, _ = index_without_refresh(indexing)
    indexing["adapter"].request("POST", f"/{index_name(generation_id)}/_refresh").raise_for_status()
    work = visibility_claim(indexing)
    assert process(indexing["worker"], indexing["adapter"], work)
    first = rows(indexing, "visibility_progress")[0]
    assert claim(indexing["worker"], indexing["tenants"][0], "duplicate", 30) is None
    with pytest.raises(LeaseLost):
        complete(indexing["worker"], work)
    assert (
        rows(indexing, "visibility_progress")[0]["projection_revision"]
        == first["projection_revision"]
    )


def crash_after_search(database_url, tenant):
    engine = build_engine(Settings(database_url=SecretStr(database_url)))
    adapter = OpenSearch(Settings())
    work = claim(engine, tenant, "visibility-crash", 1)
    assert work is not None
    process(engine, adapter, work, after_search=lambda: os._exit(29))
    raise SystemExit(2)


def test_worker_crash_after_search_recovers(indexing):
    generation_id, _ = index_without_refresh(indexing)
    indexing["adapter"].request("POST", f"/{index_name(generation_id)}/_refresh").raise_for_status()
    child = multiprocessing.get_context("spawn").Process(
        target=crash_after_search,
        args=(os.environ["TEST_WORKER_URL"], indexing["tenants"][0]),
    )
    with started_processes([child]):
        child.join(30)
        assert child.exitcode == 29
    assert rows(indexing, "visibility_progress") == []
    time.sleep(1.1)
    recovered = visibility_claim(indexing)
    assert recovered["attempts"] == 2
    assert process(indexing["worker"], indexing["adapter"], recovered)


def test_engine_outage_retries_without_false_visibility(indexing):
    _, accepted = index_without_refresh(indexing)
    unavailable = Settings(
        opensearch_url="https://127.0.0.1:1",
        opensearch_password=Settings().opensearch_password,
        opensearch_verify_certs=False,
    )
    adapter = OpenSearch(unavailable)
    try:
        assert not process(indexing["worker"], adapter, visibility_claim(indexing))
    finally:
        adapter.close()
    state = rows(indexing, "visibility_work")[0]
    assert state["state"] == "retry_wait" and state["last_error_code"] == "ENGINE_UNAVAILABLE"
    assert receipt(indexing, accepted)["indexing"]["status"] == "indexed"


def test_visibility_rls_and_snapshot_permissions(indexing):
    index_without_refresh(indexing)
    with worker_transaction(indexing["worker"], indexing["tenants"][0]) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.visibility_work WHERE tenant_id=:other"),
                {"other": indexing["tenants"][1]},
            ).scalar_one()
            == 0
        )
    with pytest.raises(DBAPIError):
        with indexing["runtime"].begin() as connection:
            connection.execute(text("DELETE FROM platform.visibility_work"))
    with pytest.raises(DBAPIError):
        with worker_transaction(indexing["worker"], indexing["tenants"][0]) as connection:
            connection.execute(text("UPDATE platform.visibility_work SET document_hash='corrupt'"))
