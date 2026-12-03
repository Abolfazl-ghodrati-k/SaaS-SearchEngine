"""Protected searches through real customer accounts, wallets and search dependencies."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from test_acceptance import body
from test_customer_accounts import balance, charge, headers
from test_customer_accounts import customer_env as customer_env
from test_customer_accounts import (
    test_endpoint_only_signup_to_published_search_with_real_workers as original_customer_journey,
)
from test_indexing import cleanup_indexes
from test_mutation_lifecycle import mutation

from search_platform.accounts import search_billing
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search import admission, indexed

RAW_ALIAS = "  MODEL-A15/Cafe\u0301-۰۰۱  "
TOPUP = 10000


def _financial_state(env, account):
    tenant = account["account"]["tenant_id"]
    with env["admin"].connect() as connection:
        ledger = connection.execute(
            text(
                "SELECT coalesce(sum(amount),0) FROM platform.wallet_transaction WHERE tenant_id=:t"
            ),
            {"t": tenant},
        ).scalar_one()
        operations = (
            connection.execute(
                text(
                    "SELECT operation_id,state,price FROM platform.billed_search WHERE tenant_id=:t"
                ),
                {"t": tenant},
            )
            .mappings()
            .all()
        )
        for operation in operations:
            entries = connection.execute(
                text("""SELECT kind,amount FROM platform.wallet_transaction
                  WHERE tenant_id=:t AND reference_id=:id ORDER BY kind"""),
                {"t": tenant, "id": operation["operation_id"]},
            ).all()
            assert operation["state"] != "pending"
            expected = [("search", -operation["price"])]
            if operation["state"] == "refunded":
                expected.append(("search_refund", operation["price"]))
            assert entries == expected
    assert balance(env, account) == ledger
    return ledger


@pytest.mark.parametrize("route", ["/v1/search", "/v2/search"])
@pytest.mark.parametrize("location", ["q", "protected_identifiers"])
def test_billed_invalid_unicode_is_rejected_without_debit(customer_env, route, location):
    """ASCII JSON can carry a lone surrogate before schema validation runs."""
    env = customer_env
    account = env["register"]()
    charge(env, account)
    payload = {"q": "ordinary", "protected_identifiers": [{"field": "sku", "value": "SKU-a"}]}
    if location == "q":
        payload["q"] = "\ud800"
    else:
        payload["protected_identifiers"][0]["value"] = "\ud800"
    raw = json.dumps(payload, ensure_ascii=True).encode("ascii")
    result = env["client"].post(
        route,
        content=raw,
        headers={**headers(account, str(uuid4())), "Content-Type": "application/json"},
    )
    assert result.status_code == 400, result.text
    assert _financial_state(env, account) == 1000
    with env["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.billed_search WHERE tenant_id=:t"),
                {"t": account["account"]["tenant_id"]},
            ).scalar_one()
            == 0
        )


def _restore_engine_password(env):
    if "ACCOUNT_TEST_OPENSEARCH_PASSWORD" not in os.environ:
        pytest.skip("Private live customer OpenSearch credential not configured")
    env["client"].app.state.settings.opensearch_password = SecretStr(
        os.environ["ACCOUNT_TEST_OPENSEARCH_PASSWORD"]
    )


def test_existing_endpoint_only_customer_journey_on_live_cluster(
    customer_env, tmp_path, monkeypatch
):
    # The original fixture sets a disposable-cluster placeholder password. Restore
    # the separately supplied credential and run every original assertion unchanged.
    _restore_engine_password(customer_env)
    monkeypatch.setenv("OPENSEARCH_PASSWORD", os.environ["ACCOUNT_TEST_OPENSEARCH_PASSWORD"])
    original_customer_journey(customer_env, tmp_path)


def _post(env, account, route, payload, key=None):
    response = env["client"].post(route, json=payload, headers=headers(account, key))
    if response.status_code == 200 and env.get("account") == account:
        value = response.json()
        if route == "/v1/search" and value.get("next_cursor"):
            env["cursors"].add(value["next_cursor"])
        if route == "/v2/search" and value.get("context"):
            env["contexts"].add(value["context"]["token"])
    return response


def _items(response):
    assert response.status_code == 200, response.text
    return [item["item_id"] for item in response.json()["items"]]


def _quote(env, account, route, payload):
    result = _post(
        env, account, "/v1/billing/quote", {"route": "POST " + route, "request": payload}
    )
    assert result.status_code == 200, result.text
    return result.json()


def _operation(env, account, key):
    with env["admin"].connect() as connection:
        row = (
            connection.execute(
                text("""SELECT operation_id,state,price,quote FROM platform.billed_search
              WHERE tenant_id=:t AND idempotency_key=:key"""),
                {"t": account["account"]["tenant_id"], "key": key},
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row is not None else None


def _paid(env, account, route, payload, cost, *, key=None):
    before = _financial_state(env, account)
    pricing = _quote(env, account, route, payload)
    assert pricing["total_rial"] == cost
    assert _financial_state(env, account) == before
    key = key or str(uuid4())
    result = _post(env, account, route, payload, key)
    assert result.status_code == 200, result.text
    assert result.headers["x-search-cost-rial"] == str(cost)
    assert result.headers["x-idempotent-replay"] == "false"
    operation = _operation(env, account, key)
    assert operation["state"] == "succeeded"
    assert operation["price"] == cost and operation["quote"] == pricing
    assert result.headers["x-billing-operation-id"] == str(operation["operation_id"])
    assert _financial_state(env, account) == before - cost
    return result, key


def _replay(env, account, route, payload, original, key):
    before = _financial_state(env, account)
    result = _post(env, account, route, payload, key)
    assert result.status_code == 200 and result.content == original.content, result.text
    for name in ("x-search-cost-rial", "x-billing-operation-id"):
        assert result.headers[name] == original.headers[name]
    assert result.headers["x-idempotent-replay"] == "true"
    assert _financial_state(env, account) == before


def _rejected(env, account, route, payload, *, status=400, code=None, key=None):
    before = _financial_state(env, account)
    key = key or str(uuid4())
    result = _post(env, account, route, payload, key)
    assert result.status_code == status, result.text
    if code:
        assert result.json()["error"]["code"] == code
    assert _financial_state(env, account) == before
    operation = _operation(env, account, key)
    if operation is not None:
        assert operation["state"] == "refunded"
    return result


def _release(env, account, route, payload):
    before = _financial_state(env, account)
    result = _post(env, account, route, payload)
    assert result.status_code == 204, result.text
    assert "x-search-cost-rial" not in result.headers
    assert _financial_state(env, account) == before


def _registry(marker):
    return {
        "schema_version": "1.0",
        "registry_id": marker,
        "revision": 1,
        "replicas": 0,
        "fields": [
            {"name": "title", "path": "title", "type": "text", "searchable": True},
            {
                "name": "identifier",
                "path": "item_id",
                "type": "keyword",
                "filterable": True,
                "sortable": True,
            },
            {
                "name": "sku",
                "path": "identifiers",
                "type": "keyword",
                "searchable": True,
                "filterable": True,
            },
            {
                "name": "brand",
                "path": "brand_id",
                "type": "keyword",
                "filterable": True,
                "facetable": True,
            },
        ],
    }


def _create_brand(env, account, name):
    value = {
        "event_id": str(uuid4()),
        "source_id": "primary",
        "entity_type": "brand",
        "entity_id": name,
        "operation": "create",
        "expected_head_revision": 0,
        "authority_generation": 1,
        "scope_epoch": 1,
        "payload": {"type": "brand", "name": name},
    }
    created = _post(env, account, "/v1/catalog/mutations", value)
    assert created.status_code == 202, created.text
    current = created.json()
    value.update(
        event_id=str(uuid4()),
        operation="set_visibility",
        expected_head_revision=current["head_revision"],
        incarnation=current["incarnation"],
        active=True,
    )
    value.pop("payload")
    activated = _post(env, account, "/v1/catalog/mutations", value)
    assert activated.status_code == 202, activated.text
    return {"id": name, "incarnation": current["incarnation"]}


@pytest.fixture
def protected_customer(customer_env, tmp_path, monkeypatch):
    required = ("ACCOUNT_TEST_OPENSEARCH_URL", "ACCOUNT_TEST_WORKER_URL")
    if any(name not in os.environ for name in required):
        pytest.skip("Live customer OpenSearch/worker URLs not configured")
    env = customer_env
    _restore_engine_password(env)
    client = env["client"]
    settings = client.app.state.settings
    settings.opensearch_url = os.environ["ACCOUNT_TEST_OPENSEARCH_URL"]
    client.app.state.search_engine.close()
    adapter = client.app.state.search_engine = OpenSearch(settings)
    adapter.ready()
    account = env["register"]()
    tenant = account["account"]["tenant_id"]
    marker = "p2-protected-customer-" + uuid4().hex
    env.update(account=account, cursors=set(), contexts=set())
    charge(env, account, TOPUP)
    processes, logs, owned_pits = [], [], set()
    original = adapter.request

    def observed(method, path, **kwargs):
        result = original(method, path, **kwargs)
        if (
            method == "POST"
            and path.endswith("/_search/point_in_time")
            and result.status_code == 200
        ):
            owned_pits.add(result.json()["pit_id"])
        return result

    monkeypatch.setattr(adapter, "request", observed)
    try:
        configured = _post(
            env,
            account,
            f"/v1/lexical-registries/{marker}/revisions",
            {
                "publication_id": marker,
                "expected_head_revision": None,
                "candidate": _registry(marker),
            },
        )
        assert configured.status_code == 201, configured.text
        for item in ("a", "b", "decoy"):
            brand = _create_brand(env, account, "brand-" + item)
            identifiers = ["SKU-" + item, RAW_ALIAS] if item != "decoy" else ["SKU-decoy"]
            created = _post(
                env,
                account,
                "/v1/canonical/mutations",
                body(
                    source_id="primary",
                    event_id=marker + "-create-" + item,
                    entity={"type": "item", "id": item},
                    payload={
                        "title": "decoy ordinary title",
                        "catalog": {"identifiers": identifiers, "brand": brand},
                    },
                ),
            )
            assert created.status_code == 202, created.text
            activated = _post(
                env,
                account,
                "/v1/canonical/mutations",
                mutation(
                    "set_visibility",
                    created.json(),
                    event=marker + "-publish-" + item,
                    source_id="primary",
                    entity={"type": "item", "id": item},
                    domain="lifecycle",
                    payload={"active": True},
                    ordering={
                        "mode": "platform_cas",
                        "expected_head_revision": 1,
                        "expected_domain_revision": 1,
                    },
                ),
            )
            assert activated.status_code == 202, activated.text
        child_env = dict(
            os.environ,
            PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
            OPENSEARCH_URL=settings.opensearch_url,
            OPENSEARCH_PASSWORD=os.environ["ACCOUNT_TEST_OPENSEARCH_PASSWORD"],
            WORKER_DATABASE_URL=os.environ["ACCOUNT_TEST_WORKER_URL"],
            WORKER_POLL_SECONDS="0.1",
            WORKER_IDLE_POLL_SECONDS="0.1",
            OBJECT_STORAGE_DIRECTORY=str(tmp_path / "objects"),
        )
        for module in ("projection.worker", "indexing.worker", "indexing.automatic_worker"):
            logfile = (tmp_path / (module + ".log")).open("w+")
            logs.append(logfile)
            process_env = dict(child_env)
            if module != "indexing.automatic_worker":
                process_env["DATABASE_URL"] = os.environ["ACCOUNT_TEST_WORKER_URL"]
            processes.append(
                subprocess.Popen(
                    [sys.executable, "-m", "search_platform." + module],
                    env=process_env,
                    stdout=logfile,
                    stderr=subprocess.STDOUT,
                )
            )
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = client.get("/v1/catalog/search-status", headers=headers(account))
            assert status.status_code == 200, status.text
            assert status.json()["status"] != "needs_attention", status.text
            if status.json()["status"] == "ready":
                break
            assert all(process.poll() is None for process in processes)
            time.sleep(0.2)
        else:
            pytest.fail("Owned customer automatic setup did not reach ready: " + status.text)
        settings.search_indexed_enabled = True
        with env["admin"].connect() as connection:
            generation = (
                connection.execute(
                    text(
                        "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                    ),
                    {"t": tenant},
                )
                .mappings()
                .one()
            )
        policy = _post(
            env,
            account,
            "/v1/contextual-facet-policies/revisions",
            {
                "publication_id": marker + "-facets",
                "expected_head_revision": 1,
                "candidate": {
                    "schema_version": "1.0",
                    "compilation_id": generation["compilation_id"],
                    "compiled_semantic_digest": generation["compiled_semantic_digest"],
                    "revision": 2,
                    "global_facets": [
                        {
                            "id": "brand",
                            "field": "brand",
                            "priority": 1,
                            "domain": {"kind": "open_keyword"},
                            "initial_limit": 1,
                            "browse_size": 1,
                        }
                    ],
                    "default_global_facets": ["brand"],
                },
            },
        )
        assert policy.status_code == 201, policy.text
        assert _financial_state(env, account) == TOPUP
        yield env
    finally:
        cleanup_errors = []
        try:
            for cursor in env["cursors"]:
                result = _post(env, account, "/v1/search/cursors/release", {"cursor": cursor})
                assert result.status_code == 204, result.text
            for context in env["contexts"]:
                result = _post(env, account, "/v2/search/contexts/release", {"context": context})
                assert result.status_code == 204, result.text
            with env["admin"].connect() as connection:
                for table in ("indexed_search_session", "search_request_lease"):
                    assert (
                        connection.execute(
                            text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:t"),
                            {"t": tenant},
                        ).scalar_one()
                        == 0
                    )
            pits = adapter.request("GET", "/_search/point_in_time/_all")
            assert pits.status_code == 200
            assert not owned_pits.intersection(value["pit_id"] for value in pits.json()["pits"])
        except Exception as error:
            cleanup_errors.append(error)
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for logfile in logs:
                logfile.close()
            try:
                cleanup_indexes({"admin": env["admin"], "tenants": [tenant, tenant]}, adapter)
                with env["admin"].begin() as connection:
                    for table in ("projection_transition", "item_materialization"):
                        connection.execute(
                            text(f"DELETE FROM platform.{table} WHERE tenant_id=:t"), {"t": tenant}
                        )
            except Exception as error:
                cleanup_errors.append(error)
        if cleanup_errors:
            raise ExceptionGroup("Owned protected customer resource cleanup failed", cleanup_errors)


def _protected_payload():
    return {
        "q": "unrelated words",
        "size": 1,
        "sort": {"field": "identifier", "direction": "asc"},
        "protected_identifiers": [{"field": "sku", "value": RAW_ALIAS}],
    }


def _session_count(env, account):
    with env["admin"].connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM platform.indexed_search_session WHERE tenant_id=:tenant"),
            {"tenant": account["account"]["tenant_id"]},
        ).scalar_one()


def test_expired_billing_releases_fresh_v2_context_only(protected_customer, monkeypatch):
    env = protected_customer
    account = env["account"]
    route = "/v2/search"
    payload = _protected_payload()
    settle = search_billing._settle

    def expire_and_settle(request, claims, reservation, response):
        assert response.status_code == 200
        assert json.loads(response.body)["context"]
        assert _session_count(env, account) == 1
        with env["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.billed_search SET expires_at=clock_timestamp()-interval '1 second'
                  WHERE tenant_id=:tenant AND operation_id=:operation"""),
                {"tenant": claims.tenant_id, "operation": reservation["operation_id"]},
            )
        return settle(request, claims, reservation, response)

    with monkeypatch.context() as patched:
        patched.setattr(search_billing, "_settle", expire_and_settle)
        _rejected(env, account, route, payload, status=503, code="SEARCH_BILLING_EXPIRED")
    assert _session_count(env, account) == 0

    first, _ = _paid(env, account, route, payload, 15)
    continuation = {"cursor": first.json()["next_cursor"]}
    with monkeypatch.context() as patched:
        patched.setattr(search_billing, "_settle", expire_and_settle)
        _rejected(env, account, route, continuation, status=503, code="SEARCH_BILLING_EXPIRED")
    assert _session_count(env, account) == 1
    page, _ = _paid(env, account, route, continuation, 15)
    assert _items(page) == ["b"]
    _release(
        env, account, "/v2/search/contexts/release", {"context": first.json()["context"]["token"]}
    )


def test_deadline_after_v2_finalization_releases_fresh_paid_context(
    protected_customer, monkeypatch
):
    env = protected_customer
    account = env["account"]
    finalize = indexed._finalize

    def finalize_at_deadline(*args, **kwargs):
        result = finalize(*args, **kwargs)
        assert _session_count(env, account) == 1
        admission._deadline.set(0.0)
        return result

    monkeypatch.setattr(indexed, "_finalize", finalize_at_deadline)
    _rejected(
        env,
        account,
        "/v2/search",
        _protected_payload(),
        status=503,
        code="SEARCH_DEADLINE_EXCEEDED",
    )
    assert _session_count(env, account) == 0


def test_protected_customer_real_pages_facets_wallet_and_replay(protected_customer):
    env = protected_customer
    account = env["account"]
    other = env["register"]()
    charge(env, other, TOPUP)
    base = _protected_payload()
    payload = {**base, "facets": ["brand"]}
    pricing = _quote(env, account, "/v1/search", payload)
    assert pricing["filter_count"] == 0 and pricing["components"]["filters_rial"] == 0
    first, key = _paid(env, account, "/v1/search", payload, 17)
    assert _items(first) == ["a"] and first.json()["item_total"] == 2
    assert first.json()["facets"]["brand"] == [
        {"value": "brand-a", "count": 1},
        {"value": "brand-b", "count": 1},
    ]
    _replay(env, account, "/v1/search", payload, first, key)
    conflicting = {**payload, "protected_identifiers": [{"field": "sku", "value": "SKU-a"}]}
    before = _financial_state(env, account)
    conflict = _post(env, account, "/v1/search", conflicting, key)
    assert (
        conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    assert _financial_state(env, account) == before
    cursor = first.json()["next_cursor"]
    continuation = {**payload, "cursor": cursor}
    continuation.pop("size")
    _rejected(env, other, "/v1/search", continuation, code="INVALID_BILLING_CURSOR")
    _rejected(
        env,
        account,
        "/v1/search",
        {**continuation, "protected_identifiers": []},
        code="SEARCH_CURSOR_MISMATCH",
    )
    _rejected(
        env,
        account,
        "/v1/search",
        {**continuation, "protected_identifiers": conflicting["protected_identifiers"]},
        code="SEARCH_CURSOR_MISMATCH",
    )
    second, second_key = _paid(env, account, "/v1/search", continuation, 17)
    assert _items(second) == ["b"] and second.json()["next_cursor"] is None
    _replay(env, account, "/v1/search", continuation, second, second_key)
    _release(env, account, "/v1/search/cursors/release", {"cursor": cursor})
    _rejected(env, account, "/v1/search", continuation)

    payload = {**base, "facet_groups": [{"id": "brand"}], "explore_facets": True}
    first, key = _paid(env, account, "/v2/search", payload, 17)
    assert _items(first) == ["a"] and first.json()["item_total"] == 2
    _replay(env, account, "/v2/search", payload, first, key)
    before = _financial_state(env, account)
    conflict = _post(env, account, "/v2/search", {**payload, "protected_identifiers": []}, key)
    assert (
        conflict.status_code == 409 and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    assert _financial_state(env, account) == before
    with env["admin"].connect() as connection:
        saved = connection.execute(
            text("""SELECT contextual_request FROM platform.indexed_search_session
              WHERE tenant_id=:t AND search_contract='contextual-facets-v1'"""),
            {"t": account["account"]["tenant_id"]},
        ).scalar_one()
    assert saved["protected_identifiers"] == base["protected_identifiers"]
    assert saved["protected_identifiers"][0]["value"].encode() == RAW_ALIAS.encode()
    hits = first.json()["next_cursor"]
    facet = first.json()["facets"][0]
    assert facet["buckets"] == [{"value": "brand-a", "count": 1}]
    facet_cursor = facet["more_cursor"]
    assert hits and facet_cursor
    _rejected(env, other, "/v2/search", {"cursor": hits}, code="INVALID_BILLING_CURSOR")
    _rejected(
        env,
        other,
        "/v2/search/facets/more",
        {"cursor": facet_cursor},
        code="INVALID_BILLING_CURSOR",
    )
    _rejected(env, account, "/v2/search", {"cursor": hits, "protected_identifiers": []})
    second, second_key = _paid(env, account, "/v2/search", {"cursor": hits}, 17)
    assert _items(second) == ["b"] and second.json()["next_cursor"] is None
    assert second.json()["facets"] == first.json()["facets"]
    _replay(env, account, "/v2/search", {"cursor": hits}, second, second_key)
    more, more_key = _paid(env, account, "/v2/search/facets/more", {"cursor": facet_cursor}, 62)
    assert more.json()["facet"]["buckets"] == [{"value": "brand-b", "count": 1}]
    _replay(env, account, "/v2/search/facets/more", {"cursor": facet_cursor}, more, more_key)
    extra = 0
    if more.json()["facet"]["more_cursor"]:
        exhausted, _ = _paid(
            env,
            account,
            "/v2/search/facets/more",
            {"cursor": more.json()["facet"]["more_cursor"]},
            62,
        )
        assert exhausted.json()["facet"]["buckets"] == []
        assert exhausted.json()["facet"]["complete"] is True
        assert exhausted.json()["facet"]["more_cursor"] is None
        extra = 62
    _release(
        env, account, "/v2/search/contexts/release", {"context": first.json()["context"]["token"]}
    )
    _rejected(env, account, "/v2/search", {"cursor": hits})
    _rejected(env, account, "/v2/search/facets/more", {"cursor": facet_cursor})
    assert _financial_state(env, account) == TOPUP - 17 * 4 - 62 - extra
    assert _financial_state(env, other) == TOPUP


def test_protected_customer_empty_invalid_and_engine_failure_refunds(
    protected_customer, monkeypatch
):
    env = protected_customer
    account = env["account"]
    base = _protected_payload()
    for route in ("/v1/search", "/v2/search"):
        _rejected(
            env,
            account,
            route,
            {**base, "protected_identifiers": [{"field": "unknown", "value": RAW_ALIAS}]},
            code="INVALID_PROTECTED_IDENTIFIER",
        )
        _rejected(
            env, account, route, {**base, "protected_identifiers": [{"field": "sku", "value": 123}]}
        )
        _rejected(
            env,
            account,
            route,
            {"cursor": "invalid-cursor", "q": "unrelated words"}
            if route == "/v1/search"
            else {"cursor": "invalid-cursor"},
        )
        for selectors in (
            [{"field": "sku", "value": "SKU-missing"}],
            [{"field": "sku", "value": "SKU-a"}, {"field": "identifier", "value": "b"}],
        ):
            empty, _ = _paid(env, account, route, {**base, "protected_identifiers": selectors}, 15)
            assert _items(empty) == [] and empty.json()["item_total"] == 0
        filtered, _ = _paid(
            env,
            account,
            route,
            {**base, "filters": [{"field": "identifier", "operator": "equals", "value": "a"}]},
            20,
        )
        assert _items(filtered) == ["a"] and filtered.json()["item_total"] == 1
        adapter = env["client"].app.state.search_engine
        original = adapter.request
        failures = []

        def failure(method, path, **kwargs):
            if method == "POST" and path == "/_search":
                failures.append(path)
                raise EngineFailure("ENGINE_UNAVAILABLE")
            return original(method, path, **kwargs)

        key = str(uuid4())
        with monkeypatch.context() as injected:
            injected.setattr(adapter, "request", failure)
            _rejected(env, account, route, base, status=503, code="SEARCH_UNAVAILABLE", key=key)
        assert failures
        operation = _operation(env, account, key)
        assert operation["state"] == "refunded" and operation["price"] == 15
        _rejected(env, account, route, base, status=409, code="REQUEST_REFUNDED", key=key)
    assert _financial_state(env, account) == TOPUP - 15 * 4 - 20 * 2


def test_null_settlement_outcome_is_rejected(protected_customer):
    from uuid import uuid4

    from sqlalchemy.exc import DBAPIError

    env = protected_customer
    account = env["account"]
    with env["admin"].begin() as connection:
        connection.execute(
            text(
                "SELECT set_config('app.tenant_id',:t,true),set_config('app.source_id','primary',true),set_config('app.principal_id',:p,true)"
            ),
            {"t": account["account"]["tenant_id"], "p": str(uuid4())},
        )
        with pytest.raises(DBAPIError, match="Settlement outcome is required"):
            connection.execute(
                text(
                    "SELECT platform.customer_settle_search(CAST(:id AS uuid),NULL,NULL,NULL,NULL,CAST('[]' AS jsonb))"
                ),
                {"id": str(uuid4())},
            )
    with env["admin"].begin() as connection:
        connection.execute(
            text(
                "SELECT set_config('app.tenant_id',:t,true),set_config('app.source_id','primary',true),set_config('app.principal_id',:p,true)"
            ),
            {"t": account["account"]["tenant_id"], "p": str(uuid4())},
        )
        missing = connection.execute(
            text(
                "SELECT platform.customer_settle_search(CAST(:id AS uuid),true,'{}',200,'application/json',CAST('[]' AS jsonb))"
            ),
            {"id": str(uuid4())},
        ).scalar_one()
        assert missing == {"outcome": "not_found"}


def test_expired_billing_cleans_context_when_refund_fails(protected_customer, monkeypatch):
    env = protected_customer
    account = env["account"]
    route = "/v2/search"
    payload = _protected_payload()
    settle = search_billing._settle

    def expire_and_fail_refund(request, claims, reservation, response):
        with env["admin"].begin() as connection:
            connection.execute(
                text("""UPDATE platform.billed_search SET expires_at=clock_timestamp()-interval '1 second'
                  WHERE tenant_id=:tenant AND operation_id=:operation"""),
                {"tenant": claims.tenant_id, "operation": reservation["operation_id"]},
            )
        original_call = search_billing.call

        def fail_second_call(connection, query, **params):
            if params.get("ok") is False:
                raise RuntimeError("transient refund failure")
            return original_call(connection, query, **params)

        with monkeypatch.context() as patched_call:
            patched_call.setattr(search_billing, "call", fail_second_call)
            return settle(request, claims, reservation, response)

    with monkeypatch.context() as patched:
        patched.setattr(search_billing, "_settle", expire_and_fail_refund)
        rejected = _post(env, account, route, payload, key=str(uuid4()))
    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "SEARCH_BILLING_EXPIRED"
    assert "pending recovery" in rejected.json()["error"]["message"]
    assert "was refunded" not in rejected.json()["error"]["message"]
    assert _session_count(env, account) == 0
    # Reading the wallet recovers the expired pending reservation cleanly.
    wallet = env["client"].get("/v1/wallet", headers=headers(account))
    assert wallet.status_code == 200 and wallet.json()["balance_rial"] == TOPUP
    assert _financial_state(env, account) == TOPUP
