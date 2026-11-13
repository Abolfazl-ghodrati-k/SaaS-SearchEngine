"""Real lifecycle checks for automatic first-index setup and incremental changes."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_mutation_lifecycle import mutation
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import compile_registry
from search_platform.indexing import automatic, catchup, plan_activation, rebuild, validation
from search_platform.indexing.automatic_worker import tick
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.ingestion import bulk, objects
from search_platform.projection.store import LeaseLost, claim_work
from search_platform.projection.worker import process_claim
from search_platform.tenancy.authentication import verify_bearer


def test_default_configuration_compiles_to_bounded_title_search():
    artifact = compile_registry(normalize(automatic.default_configuration()), "1.1")
    assert [field.name for field in artifact.search_contract.fields] == ["title"]
    assert artifact.pagination_contract.maximum_size == 100


def due(fixture):
    with fixture["admin"].begin() as connection:
        for table in (
            "automatic_index_setup",
            "generation_rebuild",
            "generation_catchup",
            "generation_validation",
            "plan_generation_activation",
            "index_work",
            "visibility_work",
        ):
            state_column = (
                "phase"
                if table == "automatic_index_setup"
                else ("state" if table in ("index_work", "visibility_work") else "status")
            )
            connection.execute(
                text(
                    f"UPDATE platform.{table} SET next_attempt_at=clock_timestamp() "
                    f"WHERE tenant_id=:tenant AND {state_column} IN ('pending','retry_wait',"
                    "'configuration','compilation','planning','construction','index','rebuild',"
                    "'catchup','validation','activation')"
                ),
                {"tenant": fixture["tenants"][0]},
            )


def pump(fixture, *, setup_index=True):
    tenant, worker, adapter = fixture["tenants"][0], fixture["worker"], fixture["adapter"]
    due(fixture)
    while work := claim_work(worker, tenant, "automatic-test"):
        process_claim(worker, work, fixture["worker_settings"])
    if setup_index:
        tick(worker, fixture["runtime"], fixture["settings"], tenant)
    for module in (compiled_index_construction, rebuild, catchup, validation, plan_activation):
        work = module.claim(worker, tenant, "automatic-test")
        if work is not None:
            if module in (rebuild, catchup):
                module.process(worker, work, adapter=adapter)
            else:
                module.process(worker, adapter, work)
    while work := claim_index(worker, tenant, "automatic-test"):
        assert process_index(worker, adapter, work)
    with fixture["admin"].connect() as connection:
        names = (
            connection.execute(
                text(
                    "SELECT physical_index FROM platform.search_generation "
                    "WHERE tenant_id=:tenant AND state IN ('building','active')"
                ),
                {"tenant": tenant},
            )
            .scalars()
            .all()
        )
    for name in names:
        adapter.request("POST", f"/{name}/_refresh").raise_for_status()
    while work := claim_visibility(worker, tenant, "automatic-test"):
        process_visibility(worker, adapter, work)


def state(fixture):
    with fixture["admin"].connect() as connection:
        return dict(
            connection.execute(
                text("SELECT * FROM platform.automatic_index_setup WHERE tenant_id=:tenant"),
                {"tenant": fixture["tenants"][0]},
            )
            .mappings()
            .one()
        )


def complete(fixture):
    for _ in range(70):
        pump(fixture)
        current = state(fixture)
        assert current["phase"] != "needs_attention", current["last_error_code"]
        if current["phase"] == "ready":
            return current
    raise AssertionError(f"Automatic setup did not complete: {state(fixture)}")


def headers(fixture, index=0):
    return {"Authorization": "Bearer " + fixture["tokens"][index]}


def test_import_without_config_builds_once_updates_and_deletes(indexing):
    created = post(indexing, body(payload={"title": "Saffron tea"})).json()
    ready = complete(indexing)
    assert ready["registry_id"] == automatic.DEFAULT_REGISTRY
    first_generation = ready["generation_id"]
    # Unpublished accepted data never becomes publicly visible merely by indexing.
    empty = indexing["client"].post("/v1/search", json={"q": "Saffron"}, headers=headers(indexing))
    assert empty.status_code == 200, empty.text
    assert empty.json()["items"] == []
    published = post(
        indexing,
        mutation(
            "set_visibility",
            created,
            event="publish",
            domain="lifecycle",
            payload={"active": True},
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": 1,
                "expected_domain_revision": 1,
            },
        ),
    )
    assert published.status_code == 202, published.text
    for _ in range(3):
        pump(indexing)
    found = indexing["client"].post("/v1/search", json={"q": "Saffron"}, headers=headers(indexing))
    assert found.status_code == 200, found.text
    assert [item["item_id"] for item in found.json()["items"]] == ["same-item"]
    indexing["client"].app.state.settings.search_indexed_enabled = True
    contextual = indexing["client"].post(
        "/v2/search", json={"q": "Saffron"}, headers=headers(indexing)
    )
    assert contextual.status_code == 200, contextual.text
    assert contextual.json()["item_total"] == 1
    if contextual.json()["context"] is not None:
        released = indexing["client"].post(
            "/v2/search/contexts/release",
            json={"context": contextual.json()["context"]["token"]},
            headers=headers(indexing),
        )
        assert released.status_code == 204, released.text
    # Repeated writes retain the serving generation and normal mutation fences.
    changed = post(
        indexing,
        mutation(
            "replace",
            published.json(),
            event="change",
            title="Cardamom tea",
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": 2,
                "expected_domain_revision": 1,
            },
        ),
    )
    assert changed.status_code == 202, changed.text
    for _ in range(3):
        pump(indexing)
    updated = indexing["client"].post(
        "/v1/search", json={"q": "Cardamom"}, headers=headers(indexing)
    )
    assert updated.status_code == 200, updated.text
    assert len(updated.json()["items"]) == 1
    deleted = post(indexing, mutation("delete", changed.json(), event="delete"))
    assert deleted.status_code == 202, deleted.text
    for _ in range(3):
        pump(indexing)
    removed = indexing["client"].post(
        "/v1/search", json={"q": "Cardamom"}, headers=headers(indexing)
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["items"] == []
    assert state(indexing)["generation_id"] == first_generation
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )
    foreign = indexing["client"].get("/v1/catalog/search-status", headers=headers(indexing, 1))
    assert foreign.status_code == 200
    assert foreign.json()["setup"] is None
    assert foreign.json()["generation_id"] is None


def test_discovery_claim_crash_replay_and_lease_fencing(indexing):
    created = post(indexing).json()
    worker, tenant = indexing["worker"], indexing["tenants"][0]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: automatic.discover(worker, tenant), range(4)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: automatic.claim(worker, tenant), range(4)))
    acquired = [work for work in claims if work is not None]
    assert len(acquired) == 1
    old = acquired[0]
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.automatic_index_setup SET lease_until="
                "clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )
    replacement = automatic.claim(worker, tenant)
    assert replacement is not None
    assert replacement["lease_token"] != old["lease_token"]
    with pytest.raises(LeaseLost):
        automatic.finish(worker, old)
    automatic.finish(worker, replacement)
    # A fresh scheduler resumes, then a real mutation invalidates its passed
    # validation immediately before activation. It must catch up and revalidate.
    for _ in range(65):
        pump(indexing)
        if state(indexing)["phase"] == "activation":
            break
    assert state(indexing)["phase"] == "activation"
    changed = post(
        indexing, mutation("replace", created, event="during-activation", title="New title")
    )
    assert changed.status_code == 202, changed.text
    ready = complete(indexing)
    assert ready["phase"] == "ready"
    assert ready["recovery_round"] >= 1


def test_revocation_pauses_setup_and_empty_tenant_does_not_create_index(indexing):
    worker, tenant = indexing["worker"], indexing["tenants"][0]
    assert not tick(worker, indexing["runtime"], indexing["settings"], tenant)
    post(indexing)
    automatic.discover(worker, tenant)
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        )
    assert tick(worker, indexing["runtime"], indexing["settings"], tenant)
    assert state(indexing)["last_error_code"] == "SOURCE_INACTIVE"
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.source_registration SET active=true, "
                "credential_version=credential_version+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": tenant},
        )
    ready = complete(indexing)
    assert ready["phase"] == "ready"


def test_bulk_import_waits_for_last_chunk_and_keeps_record_failures_visible(indexing):
    client, auth = indexing["client"], headers(indexing)
    path = "/v1/canonical/bulk-operations/auto-bulk"
    response = client.post(
        "/v1/canonical/bulk-operations",
        json={"operation_id": "auto-bulk", "expected_chunks": 2, "expected_records": 3},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    chunks = [
        [body()],
        [
            body(event_id="second", entity={"type": "item", "id": "second"}),
            body(event_id="invalid", payload={"unexpected": True}),
        ],
    ]
    for ordinal, records in enumerate(chunks):
        response = client.put(f"{path}/records/{ordinal}", json={"records": records}, headers=auth)
        assert response.status_code == 200, response.text
    for action in ("validate", "commit"):
        response = client.post(f"{path}/actions/{action}", headers=auth)
        assert response.status_code == 200, response.text
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    store = objects.ObjectStore(indexing["settings"].object_storage_directory)
    work = bulk.claim(indexing["runtime"], claims)
    assert bulk.process(indexing["runtime"], claims, store, work) == "pending"
    automatic.discover(indexing["worker"], indexing["tenants"][0])
    assert automatic.claim(indexing["worker"], indexing["tenants"][0]) is None
    work = bulk.claim(indexing["runtime"], claims)
    assert bulk.process(indexing["runtime"], claims, store, work) == "completed"
    imported = client.get(path, headers=auth).json()
    assert imported["accepted"] == 2 and imported["rejected"] == 1
    assert complete(indexing)["phase"] == "ready"


@pytest.mark.parametrize("terminal", [False, True])
def test_engine_failure_retries_or_stops_without_activation(indexing, monkeypatch, terminal):
    post(indexing)
    worker, tenant = indexing["worker"], indexing["tenants"][0]
    for _ in range(8):
        due(indexing)
        tick(worker, indexing["runtime"], indexing["settings"], tenant)
        if state(indexing)["phase"] == "index":
            break
    due(indexing)
    tick(worker, indexing["runtime"], indexing["settings"], tenant)
    work = compiled_index_construction.claim(worker, tenant, "outage-test")
    assert work is not None

    def unavailable(*args, **kwargs):
        raise EngineFailure("ENGINE_UNAVAILABLE", terminal=terminal)

    with monkeypatch.context() as fault:
        fault.setattr(indexing["adapter"], "create_compiled", unavailable)
        assert not compiled_index_construction.process(worker, indexing["adapter"], work)
    if terminal:
        due(indexing)
        tick(worker, indexing["runtime"], indexing["settings"], tenant)
        assert state(indexing)["phase"] == "needs_attention"
        result = indexing["client"].get("/v1/catalog/search-status", headers=headers(indexing))
        assert result.status_code == 200
        assert result.json()["status"] == "needs_attention"
        assert result.json()["generation_id"] is None
    else:
        assert complete(indexing)["phase"] == "ready"
