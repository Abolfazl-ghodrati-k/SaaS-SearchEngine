from pathlib import Path

import pytest
from generation_test_support import activate_legacy_fixture as activate
from sqlalchemy import create_engine, text
from test_acceptance import body, post
from test_acceptance import setup as setup_fixture
from test_indexing import generation
from test_indexing import indexing as indexing_fixture
from test_projection import claim as projection_claim
from test_projection import finish as finish_projection
from test_projection import projection as projection_fixture

from search_platform.connectors.unversioned_rest.clients import RemoteError
from search_platform.connectors.unversioned_rest.fixture import FixtureState
from search_platform.connectors.unversioned_rest.models import Enumeration, SourceItem, Webhook
from search_platform.connectors.unversioned_rest.service import Connector, IncompleteEnumeration
from search_platform.connectors.unversioned_rest.store import Store
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.snapshot.apply import claim_apply, process_batch

setup = setup_fixture
indexing = indexing_fixture
projection = projection_fixture


class FixtureSource:
    def __init__(self, state: FixtureState):
        self.state = state
        self.reads = 0

    def get_item(self, item_id: str) -> SourceItem | None:
        self.reads += 1
        try:
            return self.state.read(item_id)
        except RuntimeError as exc:
            raise RemoteError(503, "SOURCE_UNAVAILABLE", retryable=True) from exc

    def enumerate_items(self) -> Enumeration:
        try:
            return self.state.enumerate()
        except RuntimeError as exc:
            raise RemoteError(503, "SOURCE_UNAVAILABLE", retryable=True) from exc


class TestPlatform:
    __test__ = False

    def __init__(self, fixture, token_index=0):
        self.fixture = fixture
        self.headers = {"Authorization": f"Bearer {fixture['tokens'][token_index]}"}
        self.before_mutate = None
        self.before_apply = None
        self.lose_response = False

    def request(self, method, path, payload=None):
        response = self.fixture["client"].request(method, path, json=payload, headers=self.headers)
        if response.status_code >= 400:
            error = response.json()["error"]
            raise RemoteError(
                response.status_code,
                error["code"],
                retryable=response.status_code >= 500 or error["retryable"],
            )
        return response.json()

    def entity(self, item_id):
        try:
            return self.request("GET", f"/v1/canonical/entities/item/{item_id}")
        except RemoteError as exc:
            if exc.status == 404:
                return None
            raise

    def checkpoint(self):
        return self.request("GET", "/v1/canonical/scopes/items/checkpoint")

    def mutate(self, payload):
        if self.before_mutate:
            callback, self.before_mutate = self.before_mutate, None
            callback(payload)
        result = self.request("POST", "/v1/canonical/mutations", payload)
        if self.lose_response:
            self.lose_response = False
            raise RemoteError(503, "RESPONSE_LOST", retryable=True)
        return result

    def create_snapshot(self, payload):
        return self.request("POST", "/v1/snapshots", payload)

    def put_chunk(self, snapshot_id, number, payload):
        return self.request("PUT", f"/v1/snapshots/{snapshot_id}/chunks/{number}", payload)

    def complete_snapshot(self, snapshot_id, payload):
        return self.request("POST", f"/v1/snapshots/{snapshot_id}/complete", payload)

    def apply_snapshot(self, snapshot_id):
        if self.before_apply:
            callback, self.before_apply = self.before_apply, None
            callback()
        return self.request("POST", f"/v1/snapshots/{snapshot_id}/apply")

    def snapshot_apply(self, snapshot_id):
        return self.request("GET", f"/v1/snapshots/{snapshot_id}/apply")


@pytest.fixture
def connector_setup(setup, tmp_path: Path):
    state = FixtureState()
    source = FixtureSource(state)
    platform = TestPlatform(setup)
    store = Store(tmp_path / "connector.sqlite")
    connector = Connector(setup["tenants"][0], "source", source, platform, store)
    worker = create_engine(__import__("os").environ["TEST_WORKER_URL"])
    yield {
        **setup,
        "state": state,
        "source": source,
        "platform": platform,
        "store": store,
        "connector": connector,
        "worker": worker,
    }
    try:
        with setup["admin"].begin() as connection:
            for table in ("snapshot_apply", "snapshot_item", "snapshot_chunk", "snapshot"):
                connection.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id IN (:a,:b)"),
                    {"a": setup["tenants"][0], "b": setup["tenants"][1]},
                )
    finally:
        worker.dispose()


def canonical(fixture, item_id="same-item", token_index=0):
    response = fixture["client"].get(
        f"/v1/canonical/entities/item/{item_id}",
        headers={"Authorization": f"Bearer {fixture['tokens'][token_index]}"},
    )
    return None if response.status_code == 404 else response.json()


def drain(fixture):
    while (
        claim := claim_apply(fixture["worker"], fixture["tenants"][0], "connector-test", 30)
    ) is not None:
        process_batch(fixture["worker"], claim)


def deliver(fixture, webhook):
    assert fixture["connector"].receive(webhook)
    assert fixture["connector"].run_once() == "complete"


def test_delayed_duplicate_and_shuffled_webhooks_always_read_current_rest(connector_setup):
    state = connector_setup["state"]
    a = state.change(SourceItem(item_id="same-item", title="A", active=True), "a")
    b = state.change(SourceItem(item_id="same-item", title="B", active=True), "b")
    deliver(connector_setup, b)
    deliver(connector_setup, a)
    assert connector_setup["connector"].receive(b) is False
    current = canonical(connector_setup)
    assert current["domains"][0]["payload"] == {"title": "B"}
    assert current["lifecycle"] == "active"
    assert connector_setup["source"].reads >= 3

    hidden = state.change(SourceItem(item_id="same-item", title="B", active=False), "hidden")
    c = state.change(SourceItem(item_id="same-item", title="C", active=True), "c")
    for webhook in (hidden, b, c, hidden):
        connector_setup["connector"].receive(webhook)
        connector_setup["connector"].run_once()
    current = canonical(connector_setup)
    assert current["domains"][0]["payload"] == {"title": "C"}
    assert current["lifecycle"] == "active"


def test_unpublish_republish_preserves_incarnation_and_uses_current_metadata(connector_setup):
    state = connector_setup["state"]
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="one", active=True), "create"),
    )
    original = canonical(connector_setup)["entity"]["incarnation"]
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="two", active=False), "hide"),
    )
    assert canonical(connector_setup)["lifecycle"] == "unpublished"
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="three", active=True), "show"),
    )
    current = canonical(connector_setup)
    assert current["entity"]["incarnation"] == original
    assert current["domains"][0]["payload"] == {"title": "three"}
    assert current["lifecycle"] == "active"


def test_outage_never_implies_delete_then_confirmed_delete_and_recreate(connector_setup):
    state = connector_setup["state"]
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="present", active=True), "create"),
    )
    original = canonical(connector_setup)["entity"]["incarnation"]
    state.failures = 1
    connector_setup["connector"].receive(Webhook(event_id="outage", item_id="same-item"))
    assert connector_setup["connector"].run_once() == "retry"
    assert canonical(connector_setup)["lifecycle"] == "active"
    connector_setup["store"].make_due(connector_setup["tenants"][0], "outage")
    assert connector_setup["connector"].run_once() == "complete"

    deliver(connector_setup, state.delete("same-item", "delete"))
    assert canonical(connector_setup)["lifecycle"] == "tombstoned"
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="reborn", active=True), "recreate"),
    )
    current = canonical(connector_setup)
    assert current["entity"]["incarnation"] != original
    assert current["lifecycle"] == "active"


def test_cas_conflict_rereads_source_and_platform_and_does_not_reuse_stale_payload(connector_setup):
    state = connector_setup["state"]
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="same-item", title="A", active=False), "create"),
    )
    webhook = state.change(SourceItem(item_id="same-item", title="B", active=False), "update")

    def compete(_payload):
        current = canonical(connector_setup)
        competing = body(
            event_id="competing-writer",
            operation="replace",
            incarnation=current["entity"]["incarnation"],
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": current["head_revision"],
                "expected_domain_revision": current["domains"][0]["revision"],
            },
            payload={"title": "competitor"},
        )
        assert post(connector_setup, competing).status_code == 202
        state.change(SourceItem(item_id="same-item", title="C", active=False), "not-delivered")

    connector_setup["platform"].before_mutate = compete
    deliver(connector_setup, webhook)
    assert canonical(connector_setup)["domains"][0]["payload"] == {"title": "C"}


def test_response_loss_crash_marker_loss_restart_cache_loss_and_lease_reclaim(connector_setup):
    state = connector_setup["state"]
    webhook = state.change(
        SourceItem(item_id="same-item", title="durable", active=False), "durable"
    )
    connector_setup["connector"].receive(webhook)
    connector_setup["platform"].lose_response = True
    assert connector_setup["connector"].run_once() == "retry"
    assert canonical(connector_setup)["domains"][0]["payload"] == {"title": "durable"}
    connector_setup["store"].clear_cache()
    connector_setup["store"].make_due(connector_setup["tenants"][0], "durable")
    restarted = Connector(
        connector_setup["tenants"][0],
        "source",
        connector_setup["source"],
        connector_setup["platform"],
        Store(connector_setup["store"].path),
    )
    assert restarted.run_once() == "complete"
    assert canonical(connector_setup)["head_revision"] == 1

    reclaimed = state.change(SourceItem(item_id="lease", title="lease", active=False), "lease")
    restarted.receive(reclaimed)
    dead = connector_setup["store"].claim(connector_setup["tenants"][0], 30)
    assert dead is not None
    connector_setup["store"].expire(connector_setup["tenants"][0], "lease")
    assert restarted.run_once() == "complete"


def test_dropped_webhook_partial_enumeration_and_bounded_snapshot_resume(connector_setup):
    state = connector_setup["state"]
    for number in range(3):
        state.change(
            SourceItem(item_id=f"item-{number}", title=f"title-{number}", active=False),
            f"dropped-{number}",
            emit=False,
        )
    state.enumeration_complete = False
    with pytest.raises(IncompleteEnumeration):
        connector_setup["connector"].reconcile("partial")
    assert canonical(connector_setup, "item-0") is None
    state.enumeration_complete = True

    def crash_after_first_chunk(point):
        if point == "chunk:2":
            raise RuntimeError("connector stopped")

    with pytest.raises(RuntimeError, match="connector stopped"):
        connector_setup["connector"].reconcile(
            "resume-snapshot",
            chunk_size=1,
            upload_order=[2, 0, 1],
            checkpoint=crash_after_first_chunk,
        )
    restarted = Connector(
        connector_setup["tenants"][0],
        "source",
        connector_setup["source"],
        connector_setup["platform"],
        Store(connector_setup["store"].path),
    )
    first = restarted.reconcile("resume-snapshot", chunk_size=1, upload_order=[1, 2, 0])
    assert first["status"] == "pending"
    drain(connector_setup)
    restarted.finish_reconcile("resume-snapshot")
    assert canonical(connector_setup, "item-2")["domains"][0]["payload"] == {"title": "title-2"}


def test_empty_complete_reconciliation_deletes_last_item(connector_setup):
    state = connector_setup["state"]
    deliver(
        connector_setup,
        state.change(SourceItem(item_id="last", title="last", active=False), "last"),
    )
    state.delete("last", "dropped-delete", emit=False)
    result = connector_setup["connector"].reconcile("empty-complete")
    assert result["status"] == "pending"
    drain(connector_setup)
    assert canonical(connector_setup, "last")["lifecycle"] == "tombstoned"


def test_stale_empty_snapshot_is_superseded_and_rebuild_converges(connector_setup):
    state = connector_setup["state"]

    def newer_item():
        item = SourceItem(item_id="newer", title="newer", active=False)
        state.change(item, "newer")
        connector_setup["connector"].converge("newer", "newer-webhook")

    connector_setup["platform"].before_apply = newer_item
    stale = connector_setup["connector"].reconcile("stale-empty")
    assert stale["status"] == "superseded"
    assert canonical(connector_setup, "newer")["lifecycle"] == "unpublished"
    current = connector_setup["connector"].reconcile("rebuilt")
    assert current["status"] == "pending"
    drain(connector_setup)
    assert canonical(connector_setup, "newer")["domains"][0]["payload"] == {"title": "newer"}


def test_tenant_scoped_dedupe_and_canonical_isolation(connector_setup, tmp_path):
    shared = Webhook(event_id="overlap", item_id="same-item")
    connector_setup["state"].change(
        SourceItem(item_id="same-item", title="tenant-a", active=False), "source-a", emit=False
    )
    assert connector_setup["connector"].receive(shared)
    assert connector_setup["store"].enqueue(connector_setup["tenants"][1], shared)
    connector_setup["connector"].run_once()
    assert canonical(connector_setup)["domains"][0]["payload"] == {"title": "tenant-a"}
    assert canonical(connector_setup, token_index=1) is None


def test_core_has_no_connector_import_and_connector_has_no_core_storage_dependency():
    root = Path(__file__).parents[1] / "src" / "search_platform"
    core = [path for path in root.rglob("*.py") if "connectors" not in path.parts]
    assert all("search_platform.connectors" not in path.read_text() for path in core)
    connector_files = list((root / "connectors" / "unversioned_rest").glob("*.py"))
    forbidden = ("sqlalchemy", "canonical_acceptance.service", "infrastructure.opensearch")
    assert all(token not in path.read_text() for path in connector_files for token in forbidden)


def test_connector_active_unpublished_deleted_states_converge_through_public_search(
    indexing, tmp_path
):
    state = FixtureState()
    connector = Connector(
        indexing["tenants"][0],
        "source",
        FixtureSource(state),
        TestPlatform(indexing),
        Store(tmp_path / "search-connector.sqlite"),
    )

    def converge_workers(generation_id):
        while work := projection_claim(indexing):
            finish_projection(indexing, work)
        while work := claim_index(indexing["worker"], indexing["tenants"][0], "connector-index"):
            assert process_index(indexing["worker"], indexing["adapter"], work)
        indexing["adapter"].request(
            "POST", f"/sp-title-v1-{generation_id.hex}/_refresh"
        ).raise_for_status()
        while work := claim_visibility(
            indexing["worker"], indexing["tenants"][0], "connector-visible"
        ):
            assert process_visibility(indexing["worker"], indexing["adapter"], work)

    created = state.change(
        SourceItem(item_id="connector-search", title="Connector searchable", active=True),
        "search-create",
    )
    connector.receive(created)
    connector.run_once()
    while work := projection_claim(indexing):
        finish_projection(indexing, work)
    generation_id = generation(indexing)
    converge_workers(generation_id)
    activate(indexing["admin"], indexing["tenants"][0], generation_id)
    headers = {"Authorization": f"Bearer {indexing['tokens'][0]}"}
    assert indexing["client"].get("/v1/search?q=searchable", headers=headers).json()["items"]

    hidden = state.change(
        SourceItem(item_id="connector-search", title="Connector searchable", active=False),
        "search-hide",
    )
    connector.receive(hidden)
    connector.run_once()
    converge_workers(generation_id)
    assert indexing["client"].get("/v1/search?q=searchable", headers=headers).json() == {
        "items": []
    }

    deleted = state.delete("connector-search", "search-delete")
    connector.receive(deleted)
    connector.run_once()
    converge_workers(generation_id)
    assert indexing["client"].get("/v1/search?q=searchable", headers=headers).json() == {
        "items": []
    }
