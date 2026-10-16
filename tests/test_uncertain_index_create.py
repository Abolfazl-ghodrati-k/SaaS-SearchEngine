"""Lost engine acknowledgements require actual index structure and ownership proof."""

from copy import deepcopy
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import create_fixture_index, delete_fixture_indexes, observe_fixture_index
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.configuration.settings import Settings
from search_platform.indexing.document import index_name, mapping
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch


@pytest.fixture
def raw_index():
    """Prepare one exact concrete resource before installing delete faults.

    Register cleanup before the creation attempt, so a failed preparation also
    closes its client and audits its test-owned concrete index.
    """
    adapter = OpenSearch(Settings())
    generation = uuid4()
    original = adapter.client.request
    try:
        create_fixture_index(adapter, index_name(generation), mapping(generation))
        yield adapter, generation
    finally:
        adapter.client.request = original
        try:
            delete_fixture_indexes(adapter, [generation])
        finally:
            adapter.close()


@pytest.mark.parametrize("compiled", [False, True])
@pytest.mark.parametrize("loss", ["transport", "unacknowledged", "already_exists", "server_error"])
@pytest.mark.parametrize(
    ("effect", "error"),
    [
        ("exact", None),
        ("absent", "ENGINE_UNAVAILABLE"),
        ("ownership", "GENERATION_MAPPING_MISMATCH"),
        ("settings", "GENERATION_SETTINGS_MISMATCH"),
        ("alias", "GENERATION_ALIAS_EXPOSURE"),
    ],
)
def test_uncertain_put_requires_exact_readback(monkeypatch, compiled, loss, effect, error):
    adapter = OpenSearch(Settings())
    generation = uuid4()
    name = index_name(generation)
    body = mapping(generation, "1.0")
    original = adapter.client.request
    puts = []
    delivered = []

    def lose_acknowledgement(method, path, **kwargs):
        if method == "PUT" and path == f"/{name}":
            puts.append(path)
            delivered.append(True)
            if loss == "server_error":
                return httpx.Response(
                    503, json={"error": {"type": "process_cluster_event_timeout_exception"}}
                )
            if loss == "already_exists":
                return httpx.Response(
                    400, json={"error": {"type": "resource_already_exists_exception"}}
                )
            if loss == "transport":
                raise httpx.ReadTimeout("simulated lost create acknowledgement")
            return httpx.Response(200, json={"acknowledged": False})
        return original(method, path, **kwargs)

    try:
        # Establish the exact real post-request state before injecting a protocol
        # response. A physical bootstrap failure is distinct from the intended
        # lost acknowledgement and cannot substitute another error for it.
        if effect != "absent":
            attempted = deepcopy(body)
            if effect == "ownership":
                attempted["mappings"]["_meta"]["generation_id"] = str(uuid4())
            elif effect == "settings":
                attempted["settings"]["analysis"]["analyzer"]["catalog_text_v1"]["filter"] = []
            elif effect == "alias":
                attempted["aliases"] = {f"uncertain-test-{generation.hex}": {}}
            create_fixture_index(adapter, name, attempted, allow_aliases=effect == "alias")
        monkeypatch.setattr(adapter.client, "request", lose_acknowledgement)
        if error is None:
            if compiled:
                adapter.create_compiled(name, body)
            else:
                adapter.create(generation)
        else:
            with pytest.raises(EngineFailure) as caught:
                if compiled:
                    adapter.create_compiled(name, body)
                else:
                    adapter.create(generation)
            assert caught.value.code == error
            assert caught.value.terminal is (effect != "absent")
        assert puts == [f"/{name}"]
        assert delivered == [True], "The intended acknowledgement fault must actually be delivered"
    finally:
        # Only this test's freshly generated concrete index can be removed.
        monkeypatch.setattr(adapter.client, "request", original)
        try:
            delete_fixture_indexes(adapter, [generation])
        finally:
            adapter.close()


def test_terminal_create_failure_does_not_attempt_recovery():
    failure = EngineFailure("GENERATION_CREATE_FAILED", True)
    observed = []
    with pytest.raises(EngineFailure) as caught:
        OpenSearch._verify_uncertain_create("unused", failure, lambda: observed.append(True))
    assert caught.value is failure
    assert observed == []


@pytest.mark.parametrize("corruption", ["extra_index", "missing_aliases", "invalid_mapping"])
def test_combined_metadata_read_requires_one_complete_concrete_resource(monkeypatch, corruption):
    adapter = OpenSearch(Settings())
    generation = uuid4()
    name = index_name(generation)
    expected = mapping(generation)
    resource = {
        "mappings": deepcopy(expected["mappings"]),
        "settings": {"index": deepcopy(expected["settings"])},
        "aliases": {},
    }
    payload = {name: resource}
    if corruption == "extra_index":
        payload["unrelated-index"] = resource
    elif corruption == "missing_aliases":
        del resource["aliases"]
    else:
        resource["mappings"] = []
    requests = []

    def observe(method, path, **kwargs):
        requests.append((method, path))
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(adapter, "request", observe)
    try:
        with pytest.raises(EngineFailure) as caught:
            adapter.verify_compiled(name, expected, require_empty=False)
        assert caught.value.code == "GENERATION_MAPPING_MISMATCH" and caught.value.terminal
        assert requests == [("GET", f"/{name}")]
    finally:
        adapter.close()


@pytest.mark.parametrize("corruption", ["nested_type", "nested_coercion", "keyword_limit"])
def test_real_index_nested_and_unexpected_property_drift_is_rejected(corruption):
    adapter = OpenSearch(Settings())
    generation = uuid4()
    name = index_name(generation)
    expected = mapping(generation)
    expected["mappings"]["properties"]["offers"] = {
        "type": "nested",
        "dynamic": "strict",
        "properties": {"price_amount": {"type": "long", "coerce": False}},
    }
    changed = deepcopy(expected)
    price = changed["mappings"]["properties"]["offers"]["properties"]["price_amount"]
    if corruption == "nested_type":
        price.update(type="keyword")
        del price["coerce"]
    elif corruption == "nested_coercion":
        price["coerce"] = True
    else:
        changed["mappings"]["properties"]["item_id"]["ignore_above"] = 1
    try:
        create_fixture_index(adapter, name, changed)
        with pytest.raises(EngineFailure) as caught:
            adapter.verify_compiled(name, expected, require_empty=False)
        assert caught.value.code == "GENERATION_MAPPING_MISMATCH" and caught.value.terminal
    finally:
        try:
            delete_fixture_indexes(adapter, [generation])
        finally:
            adapter.close()


@pytest.mark.parametrize("deleted", [False, True])
def test_fixture_cleanup_requires_proven_absence_after_lost_ack(monkeypatch, deleted, raw_index):
    adapter, generation = raw_index
    name = index_name(generation)
    original = adapter.client.request
    deletes = []

    def lose_acknowledgement(method, path, **kwargs):
        if method == "DELETE" and path == f"/{name}":
            deletes.append(path)
            if deleted:
                response = original(method, path, **kwargs)
                assert response.status_code == 200
            raise httpx.ReadTimeout("simulated lost delete acknowledgement")
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter.client, "request", lose_acknowledgement)
    try:
        if deleted:
            delete_fixture_indexes(adapter, [generation])
            assert adapter.request("HEAD", f"/{name}").status_code == 404
        else:
            with pytest.raises(ExceptionGroup) as caught:
                delete_fixture_indexes(adapter, [generation])
            assert len(caught.value.exceptions) == 1
            failure = caught.value.exceptions[0]
            assert isinstance(failure, EngineFailure) and failure.code == "ENGINE_UNAVAILABLE"
            assert adapter.request("HEAD", f"/{name}").status_code == 200
        assert deletes == [f"/{name}"] * (1 if deleted else 3)
    finally:
        monkeypatch.setattr(adapter.client, "request", original)


def test_fixture_cleanup_confirms_delayed_delete_without_resubmitting(monkeypatch, raw_index):
    adapter, generation = raw_index
    name = index_name(generation)
    original = adapter.client.request
    deletes, heads = [], []
    committed = False

    def delayed_commit(method, path, **kwargs):
        nonlocal committed
        if path == f"/{name}" and method == "DELETE":
            deletes.append(path)
            raise httpx.ReadTimeout("lost acknowledgement before asynchronous delete commit")
        response = original(method, path, **kwargs)
        if path == f"/{name}" and method == "HEAD" and deletes:
            heads.append(response.status_code)
            if not committed:
                assert response.status_code == 200
                applied = original("DELETE", path)
                assert applied.status_code == 200 and applied.json()["acknowledged"] is True
                committed = True
        return response

    monkeypatch.setattr(adapter.client, "request", delayed_commit)
    try:
        delete_fixture_indexes(adapter, [generation])
        assert deletes == [f"/{name}"]
        assert heads == [200, 404, 404]
        assert adapter.request("HEAD", f"/{name}").status_code == 404
    finally:
        monkeypatch.setattr(adapter.client, "request", original)


@pytest.mark.parametrize("transient", ["GENERATION_INDEX_MISSING", "ENGINE_UNAVAILABLE"])
def test_uncertain_create_observes_delayed_commit_without_another_put(monkeypatch, transient):
    attempts = []

    def verify():
        attempts.append(True)
        if len(attempts) < 3:
            raise EngineFailure(transient, transient == "GENERATION_INDEX_MISSING")

    monkeypatch.setattr("search_platform.infrastructure.opensearch.time.sleep", lambda _: None)
    OpenSearch._verify_uncertain_create(
        "owned-delayed-index", EngineFailure("ENGINE_UNAVAILABLE"), verify
    )
    assert len(attempts) == 3


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_concrete_index_server_waits_fit_client_budget(monkeypatch, method):
    adapter = OpenSearch(Settings())
    observed = []

    def request(verb, path, **kwargs):
        observed.append(kwargs)
        return httpx.Response(200, json={"acknowledged": True})

    monkeypatch.setattr(adapter.client, "request", request)
    try:
        adapter.request(method, "/" + index_name(uuid4()))
        assert observed[0]["params"] == {"cluster_manager_timeout": "2s", "timeout": "2s"}
        adapter.request(method, "/unrelated-resource")
        assert "params" not in observed[1]
    finally:
        adapter.close()


@pytest.mark.parametrize("deleted", [False, True])
def test_unacknowledged_delete_needs_actual_absence(monkeypatch, deleted, raw_index):
    adapter, generation = raw_index
    name = index_name(generation)
    original = adapter.client.request
    attempts = []

    def unacknowledged(method, path, **kwargs):
        if method == "DELETE" and path == "/" + name:
            attempts.append(path)
            if deleted:
                original(method, path, **kwargs).raise_for_status()
            return httpx.Response(200, json={"acknowledged": False})
        return original(method, path, **kwargs)

    monkeypatch.setattr(adapter.client, "request", unacknowledged)
    try:
        if deleted:
            delete_fixture_indexes(adapter, [generation])
        else:
            with pytest.raises(ExceptionGroup):
                delete_fixture_indexes(adapter, [generation])
        assert attempts == ["/" + name] * (1 if deleted else 3)
        assert adapter.request("HEAD", "/" + name).status_code == (404 if deleted else 200)
    finally:
        monkeypatch.setattr(adapter.client, "request", original)


@pytest.mark.parametrize("transient", [True, False])
def test_fixture_construction_uses_only_durable_transient_retry(indexing, monkeypatch, transient):
    from test_compiled_index_construction import request_index, setup_generation, take
    from test_indexing import finish_fixture_construction

    setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    work = take(indexing)
    original = indexing["adapter"].create_compiled
    calls = []

    def create(name, body):
        calls.append(name)
        if len(calls) == 1:
            raise EngineFailure(
                "ENGINE_UNAVAILABLE" if transient else "GENERATION_MAPPING_MISMATCH", not transient
            )
        return original(name, body)

    monkeypatch.setattr(indexing["adapter"], "create_compiled", create)
    assert finish_fixture_construction(indexing, work) is transient
    assert len(calls) == (2 if transient else 1)
    with indexing["admin"].connect() as c:
        row = c.execute(
            text(
                "SELECT status,attempts FROM platform.generation_index_construction WHERE tenant_id=:t AND generation_id=:g"
            ),
            {"t": indexing["tenants"][0], "g": work["generation_id"]},
        ).one()
        assert row.status == ("completed" if transient else "failed")
        assert row.attempts == (2 if transient else 1)


@pytest.mark.parametrize("replaced", [False, True])
@pytest.mark.parametrize("loss", ["queued", "transport", "unacknowledged"])
def test_queued_delete_retry_cannot_remove_another_index_incarnation(monkeypatch, replaced, loss):
    adapter = OpenSearch(Settings())
    generation = uuid4()
    name = index_name(generation)
    deletes, reads = [], []
    absent = False

    def request(method, path, **kwargs):
        nonlocal absent
        assert path == "/" + name
        if method == "GET":
            reads.append(True)
            uuid = "replacement" if replaced and len(reads) > 1 else "original"
            return httpx.Response(200, json={name: {"settings": {"index": {"uuid": uuid}}}})
        if method == "HEAD":
            return httpx.Response(404 if absent else 200)
        assert method == "DELETE"
        deletes.append(path)
        if len(deletes) == 1:
            if loss == "transport":
                raise EngineFailure("ENGINE_UNAVAILABLE")
            if loss == "unacknowledged":
                return httpx.Response(200, json={"acknowledged": False})
            return httpx.Response(
                503, json={"error": {"type": "process_cluster_event_timeout_exception"}}
            )
        absent = True
        return httpx.Response(200, json={"acknowledged": True})

    monkeypatch.setattr(adapter, "request", request)
    monkeypatch.setattr("test_indexing.time.sleep", lambda _: None)
    try:
        if replaced:
            with pytest.raises(ExceptionGroup):
                delete_fixture_indexes(adapter, [generation])
            assert len(deletes) == 1 and not absent
        else:
            delete_fixture_indexes(adapter, [generation])
            assert len(deletes) == 2 and absent
        assert len(reads) == 2
    finally:
        adapter.close()


@pytest.mark.parametrize("drift", [False, True])
def test_fixture_queued_create_retries_only_proven_absence(monkeypatch, drift):
    adapter = OpenSearch(Settings())
    generation = uuid4()
    name = index_name(generation)
    expected = mapping(generation)
    original = adapter.client.request
    puts = []
    try:
        if drift:
            changed = deepcopy(expected)
            changed["mappings"]["_meta"]["generation_id"] = str(uuid4())
            create_fixture_index(adapter, name, changed)

        def queued(method, path, **kwargs):
            if method == "PUT" and path == "/" + name:
                puts.append(path)
                if len(puts) == 1:
                    return httpx.Response(
                        503, json={"error": {"type": "process_cluster_event_timeout_exception"}}
                    )
            return original(method, path, **kwargs)

        with monkeypatch.context() as scoped:
            scoped.setattr(adapter.client, "request", queued)
            if drift:
                with pytest.raises(EngineFailure, match="GENERATION_MAPPING_MISMATCH"):
                    create_fixture_index(adapter, name, expected)
                assert puts == ["/" + name]
            else:
                create_fixture_index(adapter, name, expected)
                assert 2 <= len(puts) <= 3
                observe_fixture_index(adapter, name, expected)
    finally:
        monkeypatch.setattr(adapter.client, "request", original)
        try:
            delete_fixture_indexes(adapter, [generation])
        finally:
            adapter.close()
