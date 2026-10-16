from concurrent.futures import ThreadPoolExecutor

import pytest
from generation_test_support import withdraw_and_retire_legacy_fixture
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import indexing as indexing_fixture
from test_projection import finish
from test_projection import projection as projection_fixture
from test_search import searchable_generation

from search_platform.indexing.document import identity, index_name
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.projection.store import claim_work
from search_platform.reconciliation.store import (
    claim,
    discover_batch,
    evaluate,
    request_items,
    retry,
)
from search_platform.reconciliation.store import (
    finish as finish_reconciliation,
)

setup = setup_fixture
projection = projection_fixture
indexing = indexing_fixture


@pytest.fixture
def reconciliation(indexing):
    yield indexing
    cleanup_reconciliation(indexing)


def cleanup_reconciliation(indexing):
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "DELETE FROM platform.outbox WHERE reconciliation_id IS NOT NULL "
                "AND tenant_id IN (:a,:b)"
            ),
            {"a": indexing["tenants"][0], "b": indexing["tenants"][1]},
        )
        connection.execute(
            text("DELETE FROM platform.reconciliation_work WHERE tenant_id IN (:a,:b)"),
            {"a": indexing["tenants"][0], "b": indexing["tenants"][1]},
        )
        connection.execute(
            text("DELETE FROM platform.reconciliation_cursor WHERE tenant_id IN (:a,:b)"),
            {"a": indexing["tenants"][0], "b": indexing["tenants"][1]},
        )


def claimed(fixture, worker="reconciler", lease=30):
    work = claim(fixture["worker"], fixture["tenants"][0], worker, lease)
    assert work is not None
    return work


def state(fixture):
    with fixture["admin"].connect() as connection:
        return (
            connection.execute(
                text("""SELECT * FROM platform.reconciliation_work
            WHERE tenant_id=:tenant ORDER BY created_at DESC LIMIT 1"""),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .one()
        )


def test_missing_materialization_reopens_normal_projection_work(reconciliation):
    fixture = reconciliation
    assert post(fixture).status_code == 202
    projection = claim_work(fixture["worker"], fixture["tenants"][0], "projection")
    assert projection is not None
    finish(fixture, projection)
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("DELETE FROM platform.item_materialization WHERE tenant_id=:tenant"),
            {"tenant": fixture["tenants"][0]},
        )
    assert request_items(fixture["worker"], fixture["tenants"][0], "source", ["same-item"]) == 1
    assert evaluate(fixture["worker"], fixture["adapter"], claimed(fixture))
    result = state(fixture)
    assert result["state"] == "repair_enqueued"
    assert result["repair_action"] == {"enqueued": ["projection_work"]}
    with fixture["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.outbox WHERE tenant_id=:tenant
            AND item_id='same-item'"""),
                {"tenant": fixture["tenants"][0]},
            ).scalar_one()
            == "pending"
        )


def test_missing_engine_document_reopens_index_work(reconciliation):
    fixture = reconciliation
    generation = searchable_generation(fixture, 0, [("same-item", "Repair catalog")])
    tenant = fixture["tenants"][0]
    fixture["adapter"].request(
        "DELETE",
        f"/{index_name(generation)}/_doc/{identity(tenant, 'same-item')}",
        params={"refresh": "true"},
    ).raise_for_status()
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
    assert evaluate(fixture["worker"], fixture["adapter"], claimed(fixture))
    result = state(fixture)
    assert result["state"] == "repair_enqueued"
    assert "index_work" in result["repair_action"]["enqueued"]
    with fixture["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.index_work WHERE tenant_id=:tenant
            AND generation_id=:generation AND item_id='same-item' ORDER BY projection_revision DESC LIMIT 1"""),
                {"tenant": tenant, "generation": generation},
            ).scalar_one()
            == "pending"
        )


def test_missing_visibility_reopens_visibility_work(reconciliation):
    fixture = reconciliation
    generation = searchable_generation(fixture, 0, [("same-item", "Visible catalog")])
    tenant = fixture["tenants"][0]
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""DELETE FROM platform.visibility_progress WHERE tenant_id=:tenant
            AND generation_id=:generation AND item_id='same-item'"""),
            {"tenant": tenant, "generation": generation},
        )
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
    assert evaluate(fixture["worker"], fixture["adapter"], claimed(fixture))
    assert state(fixture)["repair_action"] == {"enqueued": ["visibility_work"]}
    with fixture["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.visibility_work WHERE tenant_id=:tenant
            AND generation_id=:generation AND item_id='same-item'"""),
                {"tenant": tenant, "generation": generation},
            ).scalar_one()
            == "pending"
        )


def test_repeated_request_is_idempotent_and_mutation_supersedes_claim(reconciliation):
    fixture = reconciliation
    accepted = post(fixture).json()
    tenant = fixture["tenants"][0]
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 0
    old = claimed(fixture)
    replace = body(
        event_id="replace-after-reconcile",
        operation="replace",
        incarnation=accepted["entity"]["incarnation"],
        ordering={
            "mode": "platform_cas",
            "expected_head_revision": 1,
            "expected_domain_revision": 1,
        },
        payload={"title": "Changed"},
    )
    assert post(fixture, replace).status_code == 202
    assert evaluate(fixture["worker"], fixture["adapter"], old)
    assert state(fixture)["state"] == "superseded"


def test_expired_claim_is_recovered_and_attempt_increments(reconciliation):
    fixture = reconciliation
    post(fixture)
    request_items(fixture["worker"], fixture["tenants"][0], "source", ["same-item"])
    first = claimed(fixture, "crashed", 1)
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.reconciliation_work SET lease_until=clock_timestamp()-interval '1 second'
            WHERE work_id=:work"""),
            {"work": first["work_id"]},
        )
    second = claimed(fixture, "recovery")
    assert second["attempts"] == 2
    assert second["lease_token"] != first["lease_token"]


def test_bounded_discovery_and_cross_tenant_request_isolation(reconciliation):
    fixture = reconciliation
    post(fixture, body(event_id="one", entity={"type": "item", "id": "a"}))
    post(fixture, body(event_id="two", entity={"type": "item", "id": "b"}))
    tenant = fixture["tenants"][0]
    assert discover_batch(fixture["worker"], tenant, "source", 1) == 1
    assert discover_batch(fixture["worker"], tenant, "source", 1) == 1
    assert discover_batch(fixture["worker"], tenant, "source", 1) == 0
    assert request_items(fixture["worker"], fixture["tenants"][1], "source", ["a", "b"]) == 0
    with fixture["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.reconciliation_work WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == 2
        )


def test_discovery_cadence_preserves_cursor_and_on_demand_requests(reconciliation):
    fixture = reconciliation
    post(fixture, body(event_id="one", entity={"type": "item", "id": "a"}))
    post(fixture, body(event_id="two", entity={"type": "item", "id": "b"}))
    tenant = fixture["tenants"][0]
    assert discover_batch(fixture["worker"], tenant, "source", 1, minimum_interval=30) == 1
    assert discover_batch(fixture["worker"], tenant, "source", 1, minimum_interval=30) == 0
    with fixture["admin"].begin() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT last_item_id FROM platform.reconciliation_cursor WHERE tenant_id=:tenant"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == "a"
        )
        connection.execute(
            text("""UPDATE platform.reconciliation_cursor
            SET updated_at=clock_timestamp()-interval '31 seconds' WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    assert request_items(fixture["worker"], tenant, "source", ["b"]) == 1
    assert discover_batch(fixture["worker"], tenant, "source", 1, minimum_interval=30) == 0
    with fixture["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT last_item_id FROM platform.reconciliation_cursor WHERE tenant_id=:tenant"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == "b"
        )


def test_concurrent_reconcilers_claim_one_logical_attempt(reconciliation):
    fixture = reconciliation
    post(fixture)
    tenant = fixture["tenants"][0]
    request_items(fixture["worker"], tenant, "source", ["same-item"])
    with ThreadPoolExecutor(max_workers=4) as executor:
        claims = list(
            executor.map(
                lambda number: claim(fixture["worker"], tenant, f"worker-{number}"), range(4)
            )
        )
    assert sum(work is not None for work in claims) == 1


def test_opensearch_outage_retries_then_quarantines(reconciliation, monkeypatch):
    fixture = reconciliation
    searchable_generation(fixture, 0, [("same-item", "Outage catalog")])
    tenant = fixture["tenants"][0]
    request_items(fixture["worker"], tenant, "source", ["same-item"])

    def unavailable(*_args, **_kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE")

    monkeypatch.setattr(fixture["adapter"], "get", unavailable)
    for attempt in range(1, 9):
        work = claimed(fixture)
        assert work["attempts"] == attempt
        assert evaluate(fixture["worker"], fixture["adapter"], work)
        result = state(fixture)
        assert result["consecutive_failures"] == attempt
        assert result["state"] == ("retry_wait" if attempt < 8 else "quarantined")
        assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 0
        if attempt < 8:
            with fixture["admin"].begin() as connection:
                connection.execute(
                    text(
                        "UPDATE platform.reconciliation_work SET next_attempt_at=clock_timestamp() WHERE work_id=:work"
                    ),
                    {"work": work["work_id"]},
                )
    quarantined = state(fixture)
    assert quarantined["state"] == "quarantined"
    assert quarantined["last_error_code"] == "ENGINE_UNAVAILABLE"
    assert quarantined["first_failure_at"] is not None
    assert quarantined["last_failure_at"] is not None
    assert quarantined["consecutive_failures"] == 8


@pytest.mark.parametrize("success", ["healthy", "repair_enqueued"])
def test_successful_rediscovery_does_not_exhaust_failure_budget(reconciliation, success):
    fixture = reconciliation
    post(fixture)
    tenant = fixture["tenants"][0]
    for _ in range(10):
        assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
        work = claimed(fixture)
        assert finish_reconciliation(fixture["worker"], work, success, {}, {})
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
    work = claimed(fixture)
    # Retry must use the live durable counter, not this caller's lifetime count
    # or a stale/synthetic failure-counter value.
    assert work["attempts"] == 11
    assert retry(fixture["worker"], {**work, "consecutive_failures": 99}, "ENGINE_UNAVAILABLE")
    failed = state(fixture)
    assert failed["state"] == "retry_wait"
    assert failed["consecutive_failures"] == 1
    assert failed["attempts"] == 11
    assert 1.9 <= (failed["next_attempt_at"] - failed["last_failure_at"]).total_seconds() <= 2.1
    first_failure = failed["first_failure_at"]
    last_failure = failed["last_failure_at"]
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.reconciliation_work SET next_attempt_at=clock_timestamp() WHERE work_id=:work"
            ),
            {"work": work["work_id"]},
        )
    recovered = claimed(fixture)
    assert finish_reconciliation(fixture["worker"], recovered, success, {}, {})
    completed = state(fixture)
    assert completed["consecutive_failures"] == 0
    assert completed["attempts"] == 12
    assert completed["first_failure_at"] == first_failure
    assert completed["last_failure_at"] == last_failure
    assert completed["last_error_code"] == "ENGINE_UNAVAILABLE"
    assert request_items(fixture["worker"], tenant, "source", ["same-item"]) == 1
    assert retry(fixture["worker"], claimed(fixture), "ENGINE_UNAVAILABLE")
    assert state(fixture)["consecutive_failures"] == 1
    assert state(fixture)["state"] == "retry_wait"


def test_expired_reconciliation_lease_cannot_charge_failure_budget(reconciliation):
    fixture = reconciliation
    post(fixture)
    request_items(fixture["worker"], fixture["tenants"][0], "source", ["same-item"])
    old = claimed(fixture, "old")
    with fixture["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.reconciliation_work SET lease_until=clock_timestamp()-interval '1 second' WHERE work_id=:work"
            ),
            {"work": old["work_id"]},
        )
    current = claimed(fixture, "current")
    assert not retry(fixture["worker"], old, "ENGINE_UNAVAILABLE")
    assert state(fixture)["consecutive_failures"] == 0
    assert retry(fixture["worker"], current, "ENGINE_UNAVAILABLE")
    assert not retry(fixture["worker"], current, "ENGINE_UNAVAILABLE")
    assert state(fixture)["consecutive_failures"] == 1


def test_retired_generation_work_is_superseded(reconciliation):
    fixture = reconciliation
    generation = searchable_generation(fixture, 0, [("same-item", "Retired catalog")])
    tenant = fixture["tenants"][0]
    request_items(fixture["worker"], tenant, "source", ["same-item"])
    work = claimed(fixture)
    withdraw_and_retire_legacy_fixture(fixture["admin"], tenant, generation)
    assert evaluate(fixture["worker"], fixture["adapter"], work)
    assert state(fixture)["state"] == "superseded"
