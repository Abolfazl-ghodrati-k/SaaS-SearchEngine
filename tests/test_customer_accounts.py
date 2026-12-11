"""Account and wallet correctness against real PostgreSQL using application credentials."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import cleanup_tenants

from search_platform.accounts.pricing import AGREEMENT_DIGEST, AGREEMENT_VERSION, quote
from search_platform.accounts.security import password_hash, password_matches
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.hybrid_search import HYBRID_SEARCH_PATH, HybridSearchResponse
from search_platform.contracts.search import SearchResponse
from search_platform.main import app

PASSWORD = "A long test password 123!"


def test_password_hashes_have_unique_salts_and_compare_safely():
    a, b = password_hash(PASSWORD), password_hash(PASSWORD)
    assert a != b and PASSWORD not in a
    assert password_matches(PASSWORD, a)
    assert not password_matches("wrong", a)
    assert not password_matches(PASSWORD, "broken")


def test_tariff_uses_requested_size_words_filters_and_facets():
    assert quote("کفش قرمز", 20, 2, 3)["total_rial"] == 50
    assert quote("x", 1, 0, 0)["total_rial"] == 13
    assert quote("", 50, 0, 1)["total_rial"] == 62


@pytest.fixture
def customer_env(monkeypatch):
    if "ACCOUNT_TEST_APP_URL" not in os.environ:
        pytest.skip("Isolated customer PostgreSQL URLs not configured")
    monkeypatch.setenv("DATABASE_URL", os.environ["ACCOUNT_TEST_APP_URL"])
    monkeypatch.setenv("AUTH_SIGNING_KEY", "account-flow-test-signing-key-minimum-32-characters")
    monkeypatch.setenv("AUTH_MOCK_DELIVERY_ENABLED", "true")
    monkeypatch.setenv("MOCK_PAYMENTS_ENABLED", "true")
    monkeypatch.setenv("SEARCH_INDEXED_ENABLED", "false")
    monkeypatch.setenv("OPENSEARCH_PASSWORD", "account-test-opensearch")
    admin = create_engine(os.environ["ACCOUNT_TEST_ADMIN_URL"])
    tenants = []
    with admin.begin() as c:
        c.execute(text("DELETE FROM platform.auth_rate_window"))
    with TestClient(app) as client:

        def register():
            email = f"customer-{uuid4()}@example.test"
            result = client.post(
                "/v1/auth/signup",
                json={"email": email, "password": PASSWORD, "display_name": "Test owner"},
            )
            assert result.status_code == 201, result.text
            signup = result.json()
            with admin.connect() as c:
                tenants.append(
                    c.execute(
                        text("SELECT tenant_id FROM platform.customer_account WHERE email=:email"),
                        {"email": email},
                    ).scalar_one()
                )
            verified = client.post(
                "/v1/auth/email/verify", json={"token": signup["verification"]["mock_token"]}
            )
            assert verified.status_code == 200, verified.text
            logged_in = client.post("/v1/auth/login", json={"email": email, "password": PASSWORD})
            assert logged_in.status_code == 200, logged_in.text
            return logged_in.json()

        yield {"client": client, "admin": admin, "register": register}
    try:
        for tenant in tenants:
            cleanup_tenants(admin, [tenant, tenant])
        with admin.begin() as c:
            c.execute(text("DELETE FROM platform.auth_rate_window"))
    finally:
        admin.dispose()


def headers(account, key=None):
    value = {"Authorization": "Bearer " + account["access_token"]}
    if key:
        value["Idempotency-Key"] = key
    return value


def sign(env, account):
    result = env["client"].post(
        "/v1/contracts",
        headers=headers(account),
        json={
            "version": AGREEMENT_VERSION,
            "digest": AGREEMENT_DIGEST,
            "legal_name": "Test Owner",
            "accepted": True,
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def charge(env, account, amount=1000):
    sign(env, account)
    client = env["client"]
    payment = client.post(
        "/v1/payments",
        headers=headers(account),
        json={"amount_rial": amount, "idempotency_key": str(uuid4())},
    )
    assert payment.status_code == 201, payment.text
    result = client.post(
        f"/v1/payments/{payment.json()['payment_id']}/mock-confirm", headers=headers(account)
    )
    assert result.status_code == 200, result.text
    return result.json()


def balance(env, account):
    response = env["client"].get("/v1/wallet", headers=headers(account))
    assert response.status_code == 200, response.text
    return response.json()["balance_rial"]


def test_signup_verification_login_and_atomic_tenant_provisioning(customer_env):
    env = customer_env
    account = env["register"]()
    me = env["client"].get("/v1/auth/me", headers=headers(account))
    assert me.status_code == 200 and me.json()["verified_at"]
    assert "password_hash" not in me.text and "no-store" in me.headers["cache-control"]
    with env["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM platform.ownership_scope WHERE tenant_id=:t AND source_id='primary'"
                ),
                {"t": account["account"]["tenant_id"]},
            ).scalar_one()
            == 1
        )
        assert (
            c.execute(
                text("SELECT balance FROM platform.customer_wallet WHERE tenant_id=:t"),
                {"t": account["account"]["tenant_id"]},
            ).scalar_one()
            == 0
        )
    assert (
        env["client"].get("/v1/onboarding", headers=headers(account)).json()["next_action"]
        == "accept_agreement"
    )


def test_refresh_rotation_reuse_logout_and_password_recovery(customer_env):
    env = customer_env
    client = env["client"]
    account = env["register"]()
    rotated = client.post("/v1/auth/refresh", json={"refresh_token": account["refresh_token"]})
    assert rotated.status_code == 200
    assert (
        client.post(
            "/v1/auth/refresh", json={"refresh_token": account["refresh_token"]}
        ).status_code
        == 401
    )
    assert client.get("/v1/auth/me", headers=headers(rotated.json())).status_code == 401
    login = client.post(
        "/v1/auth/login", json={"email": account["account"]["email"], "password": PASSWORD}
    ).json()
    forgot = client.post(
        "/v1/auth/password/forgot", json={"email": account["account"]["email"]}
    ).json()
    reset = {"token": forgot["mock_token"], "password": "A different strong password 456!"}
    assert client.post("/v1/auth/password/reset", json=reset).status_code == 200
    assert client.post("/v1/auth/password/reset", json=reset).status_code == 400
    assert client.get("/v1/auth/me", headers=headers(login)).status_code == 401
    assert (
        client.post(
            "/v1/auth/login", json={"email": account["account"]["email"], "password": PASSWORD}
        ).status_code
        == 401
    )
    login = client.post(
        "/v1/auth/login", json={"email": account["account"]["email"], "password": reset["password"]}
    ).json()
    assert client.post("/v1/auth/logout", headers=headers(login)).status_code == 204
    assert client.get("/v1/auth/me", headers=headers(login)).status_code == 401
    assert (
        client.post("/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code
        == 401
    )


def test_agreements_gate_payments_and_evidence_is_immutable(customer_env):
    env = customer_env
    account = env["register"]()
    client = env["client"]
    result = client.post(
        "/v1/payments",
        headers=headers(account),
        json={"amount_rial": 1000, "idempotency_key": str(uuid4())},
    )
    assert result.status_code == 403 and result.json()["error"]["code"] == "AGREEMENT_REQUIRED"
    signed = sign(env, account)
    assert sign(env, account)["contract_id"] == signed["contract_id"]
    assert "پیش‌پرداخت" in signed["agreement_text"]
    assert (
        client.get("/v1/contracts/" + signed["contract_id"], headers=headers(account)).status_code
        == 200
    )
    client.app.state.settings.mock_payments_enabled = False
    assert (
        client.post(
            "/v1/payments",
            headers=headers(account),
            json={"amount_rial": 1000, "idempotency_key": str(uuid4())},
        ).status_code
        == 503
    )


def test_payment_confirmation_refund_and_tenant_isolation(customer_env):
    env = customer_env
    account, other = env["register"](), env["register"]()
    client = env["client"]
    paid = charge(env, account)
    payment_id = paid["payment"]["payment_id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(
                lambda _: client.post(
                    f"/v1/payments/{payment_id}/mock-confirm", headers=headers(account)
                ),
                range(8),
            )
        )
    assert all(r.status_code == 200 and r.json()["receipt"] == paid["receipt"] for r in responses)
    assert balance(env, account) == 1000
    assert client.get(f"/v1/payments/{payment_id}", headers=headers(other)).status_code == 404
    rid = paid["receipt"]["receipt_id"]
    assert client.get(f"/v1/financial/receipts/{rid}", headers=headers(other)).status_code == 404
    body = {"amount_rial": 400, "idempotency_key": str(uuid4())}
    first = client.post(
        f"/v1/payments/{payment_id}/mock-refunds", headers=headers(account), json=body
    )
    assert first.status_code == 201, first.text
    again = client.post(
        f"/v1/payments/{payment_id}/mock-refunds", headers=headers(account), json=body
    )
    assert again.json() == first.json() and balance(env, account) == 600
    body["amount_rial"] = 401
    assert (
        client.post(
            f"/v1/payments/{payment_id}/mock-refunds", headers=headers(account), json=body
        ).status_code
        == 409
    )
    assert (
        client.get("/v1/financial/summary", headers=headers(account)).json()["balance_rial"] == 600
    )


def test_search_debits_replay_errors_and_concurrent_overspend(customer_env, monkeypatch):
    env = customer_env
    account = env["register"]()
    charge(env, account)
    client = env["client"]
    import search_platform.search.api as search_api

    calls = []

    def successful(*args, **kwargs):
        calls.append(1)
        return SearchResponse(items=[])

    monkeypatch.setattr(search_api, "search", successful)
    # GET search asks for 20 results and a one-word query: 10+20+2=32 IRR.
    key = str(uuid4())
    first = client.get("/v1/search?q=shoes", headers=headers(account, key))
    assert first.status_code == 200, first.text
    assert first.headers["x-search-cost-rial"] == "32" and balance(env, account) == 968
    repeat = client.get("/v1/search?q=shoes", headers=headers(account, key))
    assert repeat.status_code == 200 and repeat.headers["x-idempotent-replay"] == "true"
    assert repeat.json() == first.json() and len(calls) == 1 and balance(env, account) == 968
    assert client.get("/v1/search?q=other", headers=headers(account, key)).status_code == 409
    assert client.get("/v1/search?q=shoes", headers=headers(account)).status_code == 400

    def failure(*args, **kwargs):
        raise AcceptanceError(503, "SEARCH_UNAVAILABLE", "Test search failure")

    monkeypatch.setattr(search_api, "search", failure)
    failed_key = str(uuid4())
    assert client.get("/v1/search?q=shoes", headers=headers(account, failed_key)).status_code == 503
    assert balance(env, account) == 968
    assert client.get("/v1/search?q=shoes", headers=headers(account, failed_key)).status_code == 409
    monkeypatch.setattr(search_api, "search", successful)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(
                lambda _: client.get("/v1/search?q=shoes", headers=headers(account, str(uuid4()))),
                range(35),
            )
        )
    assert sum(r.status_code == 200 for r in responses) == 30
    assert sum(r.status_code == 402 for r in responses) == 5
    assert balance(env, account) == 8
    with env["admin"].connect() as c:
        ledger = c.execute(
            text("SELECT sum(amount) FROM platform.wallet_transaction WHERE tenant_id=:t"),
            {"t": account["account"]["tenant_id"]},
        ).scalar_one()
        assert ledger == 8


def test_hybrid_search_bills_bounded_response_replays_and_refunds(customer_env, monkeypatch):
    env = customer_env
    account = env["register"]()
    charge(env, account)
    tenant = account["account"]["tenant_id"]
    client = env["client"]
    result = HybridSearchResponse(
        generation_id=uuid4(), ranking="hybrid", items=[{"item_id": "item", "title": "Title"}]
    )
    body = {"q": "کفش قرمز", "size": 1}
    key = str(uuid4())
    with monkeypatch.context() as patch:
        service = Mock()
        service.search.return_value = result
        patch.setattr(client.app.state, "hybrid_search", service)
        priced = client.post(
            "/v1/billing/quote",
            json={"route": "POST " + HYBRID_SEARCH_PATH, "request": body},
            headers=headers(account),
        )
        assert priced.status_code == 200 and priced.json()["total_rial"] == 15
        first = client.post(HYBRID_SEARCH_PATH, json=body, headers=headers(account, key))
        assert first.status_code == 200, first.text
        assert first.headers["x-search-cost-rial"] == "15"
        assert first.json() == result.model_dump(mode="json")
        replay = client.post(HYBRID_SEARCH_PATH, json=body, headers=headers(account, key))
        assert replay.content == first.content and replay.headers["x-idempotent-replay"] == "true"
        conflict = client.post(
            HYBRID_SEARCH_PATH, json={**body, "size": 2}, headers=headers(account, key)
        )
        assert conflict.status_code == 409
        invalid = client.post(
            HYBRID_SEARCH_PATH,
            json={**body, "cursor": "v3.invalid"},
            headers=headers(account, str(uuid4())),
        )
        assert invalid.status_code == 400
        service.search.assert_called_once()

        service.search.side_effect = AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search unavailable."
        )
        failed = client.post(HYBRID_SEARCH_PATH, json=body, headers=headers(account, str(uuid4())))
        assert failed.status_code == 503
        assert balance(env, account) == 985

    with env["admin"].connect() as connection:
        assert connection.execute(
            text("SELECT state FROM platform.billed_search WHERE tenant_id=:tenant ORDER BY state"),
            {"tenant": tenant},
        ).scalars().all() == ["refunded", "succeeded"]
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.billing_cursor WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == 0
        )


def test_successful_search_replays_exactly_after_response_delivery_fails(customer_env, monkeypatch):
    import search_platform.search.api as search_api

    env = customer_env
    account = env["register"]()
    charge(env, account)
    retrievals = []
    emitted = []

    def search(*args, **kwargs):
        retrievals.append(1)
        return SearchResponse(items=[])

    monkeypatch.setattr(search_api, "search", search)
    client = env["client"]

    async def drop_response(scope, receive, send):
        async def interrupted_send(message):
            if message["type"] == "http.response.body":
                emitted.append(message["body"])
                raise OSError("simulated client disconnect")
            await send(message)

        await client.app(scope, receive, interrupted_send)

    key = str(uuid4())
    with closing(TestClient(drop_response)) as interrupted:
        with pytest.raises(OSError, match="simulated client disconnect"):
            interrupted.get("/v1/search?q=shoes", headers=headers(account, key))

    with env["admin"].connect() as c:
        operation_id, state, stored = c.execute(
            text("""SELECT operation_id,state,response_body FROM platform.billed_search
              WHERE tenant_id=:tenant AND idempotency_key=:key"""),
            {"tenant": account["account"]["tenant_id"], "key": key},
        ).one()
    assert state == "succeeded" and emitted == [stored.encode("utf-8")]
    replay = client.get("/v1/search?q=shoes", headers=headers(account, key))
    assert replay.status_code == 200 and replay.content == emitted[0]
    assert replay.headers["x-idempotent-replay"] == "true"
    assert replay.headers["x-billing-operation-id"] == str(operation_id)
    assert replay.headers["x-search-cost-rial"] == "32"
    assert retrievals == [1] and balance(env, account) == 968
    with env["admin"].connect() as c:
        entries = c.execute(
            text("""SELECT kind,amount FROM platform.wallet_transaction
              WHERE tenant_id=:tenant AND reference_id=:operation"""),
            {"tenant": account["account"]["tenant_id"], "operation": operation_id},
        ).all()
    assert entries == [("search", -32)]


def reserve_searches(env, account, count):
    import json

    from search_platform.accounts.api import call
    from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

    claims = verify_bearer(headers(account)["Authorization"], env["client"].app.state.settings)
    with authenticated_transaction(env["client"].app.state.engine, claims) as (c, _):
        return [
            UUID(
                call(
                    c,
                    "customer_reserve_search(:key,:hash,CAST(:q AS jsonb),:agreement)",
                    key=str(uuid4()),
                    hash="a" * 64,
                    q=json.dumps(quote("x", 20, 0, 0)),
                    agreement=AGREEMENT_VERSION,
                )["operation_id"]
            )
            for _ in range(count)
        ]


def test_expired_reservation_is_recovered_exactly_once(customer_env):
    env = customer_env
    account = env["register"]()
    charge(env, account)
    (operation_id,) = reserve_searches(env, account, 1)
    assert balance(env, account) == 968
    with env["admin"].begin() as c:
        c.execute(
            text(
                "UPDATE platform.billed_search SET expires_at=clock_timestamp()-interval '1 second' WHERE operation_id=:id"
            ),
            {"id": operation_id},
        )
    assert balance(env, account) == 1000
    assert balance(env, account) == 1000


def test_worker_recovers_expired_searches_in_tenant_batches(customer_env, monkeypatch):
    import search_platform.search.api as search_api
    from search_platform.projection.store import worker_transaction
    from search_platform.search.expiry import recover_search_billing

    env = customer_env
    if "ACCOUNT_TEST_WORKER_URL" not in os.environ:
        pytest.skip("Isolated customer PostgreSQL worker URL not configured")
    account, other = env["register"](), env["register"]()
    tenant, foreign = (value["account"]["tenant_id"] for value in (account, other))
    charge(env, account)
    charge(env, other)
    monkeypatch.setattr(search_api, "search", lambda *args, **kwargs: SearchResponse(items=[]))
    succeeded_response = env["client"].get(
        "/v1/search?q=shoes", headers=headers(account, str(uuid4()))
    )
    assert succeeded_response.status_code == 200, succeeded_response.text
    succeeded = UUID(succeeded_response.headers["x-billing-operation-id"])
    expired_first, expired_second, future = reserve_searches(env, account, 3)
    (foreign_expired,) = reserve_searches(env, other, 1)
    with env["admin"].begin() as c:
        c.execute(
            text("""UPDATE platform.billed_search SET expires_at=clock_timestamp()-interval '1 minute'
              WHERE operation_id=ANY(CAST(:ids AS uuid[]))"""),
            {"ids": [expired_first, expired_second, succeeded, foreign_expired]},
        )
        c.execute(
            text("""UPDATE platform.billed_search SET expires_at=clock_timestamp()+interval '10 minutes'
              WHERE operation_id=:id"""),
            {"id": future},
        )

    recovery = text("SELECT platform.customer_recover_expired_searches(:tenant,:limit)")
    worker = create_engine(os.environ["ACCOUNT_TEST_WORKER_URL"])
    try:
        runtime = env["client"].app.state.engine
        with pytest.raises(DBAPIError) as denied, runtime.begin() as c:
            c.execute(recovery, {"tenant": tenant, "limit": 1})
        assert denied.value.orig.sqlstate == "42501"
        with pytest.raises(DBAPIError) as denied, worker_transaction(worker, foreign) as c:
            c.execute(recovery, {"tenant": tenant, "limit": 1})
        assert denied.value.orig.sqlstate == "42501"
        with pytest.raises(DBAPIError) as invalid, worker_transaction(worker, tenant) as c:
            c.execute(recovery, {"tenant": tenant, "limit": 0})
        assert invalid.value.orig.sqlstate == "22023"

        # Keep the wallet locked by another transaction to prove nonblocking recovery.
        with env["admin"].begin() as lock:
            lock.execute(
                text(
                    "SELECT balance FROM platform.customer_wallet WHERE tenant_id=:tenant FOR UPDATE"
                ),
                {"tenant": tenant},
            ).one()
            with worker_transaction(worker, tenant) as c:
                c.execute(text("SET LOCAL lock_timeout = '1s'"))
                assert c.execute(recovery, {"tenant": tenant, "limit": 1}).scalar_one() == 0

        assert recover_search_billing(worker, tenant, limit=1) == 1
        with env["admin"].connect() as c:
            pending_after_batch = c.execute(
                text("""SELECT count(*) FROM platform.billed_search
                  WHERE tenant_id=:tenant AND state='pending' AND expires_at<=clock_timestamp()"""),
                {"tenant": tenant},
            ).scalar_one()
        assert pending_after_batch == 1
        assert recover_search_billing(worker, tenant, limit=1) == 1
        assert recover_search_billing(worker, tenant, limit=1) == 0
        assert recover_search_billing(worker, foreign, limit=1) == 1
        assert recover_search_billing(worker, foreign, limit=1) == 0
    finally:
        worker.dispose()

    with env["admin"].connect() as c:
        owners = {"tenant": tenant, "foreign": foreign}
        states = dict(
            c.execute(
                text("""SELECT operation_id,state FROM platform.billed_search
                  WHERE tenant_id IN (:tenant,:foreign)"""),
                owners,
            ).all()
        )
        refunds = c.execute(
            text("""SELECT tenant_id,reference_id,amount FROM platform.wallet_transaction
              WHERE tenant_id IN (:tenant,:foreign) AND kind='search_refund'"""),
            owners,
        ).all()
    assert states == {
        succeeded: "succeeded",
        expired_first: "refunded",
        expired_second: "refunded",
        future: "pending",
        foreign_expired: "refunded",
    }
    assert len(refunds) == 3
    assert set(refunds) == {
        (tenant, expired_first, 32),
        (tenant, expired_second, 32),
        (foreign, foreign_expired, 32),
    }
    assert balance(env, account) == 936 and balance(env, other) == 1000


def test_application_cannot_forge_balances_or_read_other_customer_rows(customer_env):
    env = customer_env
    account, other = env["register"](), env["register"]()
    charge(env, account)
    from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

    runtime = env["client"].app.state.engine
    claims = verify_bearer(headers(other)["Authorization"], env["client"].app.state.settings)
    with authenticated_transaction(runtime, claims) as (c, _):
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.customer_wallet WHERE tenant_id=:t"),
                {"t": account["account"]["tenant_id"]},
            ).scalar_one()
            == 0
        )
    with pytest.raises(DBAPIError):
        with runtime.begin() as c:
            c.execute(text("UPDATE platform.customer_wallet SET balance=999999"))
    with pytest.raises(DBAPIError):
        with runtime.begin() as c:
            c.execute(text("SELECT password_hash FROM platform.customer_account"))


def test_both_post_search_routes_quote_page_cost_and_bill_cursor_pages(customer_env, monkeypatch):
    import json

    import search_platform.search.api as search_api
    import search_platform.search.contextual as contextual
    from search_platform.contracts.profile_search import ProfileSearchResponse

    env = customer_env
    account = env["register"]()
    charge(env, account)
    client = env["client"]

    def profile(*args, **kwargs):
        body = args[-1]
        assert body.size == 3
        return ProfileSearchResponse(
            items=[],
            item_total=0,
            facets={},
            facet_metadata={},
            next_cursor="test-profile-cursor" if body.cursor is None else None,
            compiled_semantic_digest="sha256:" + "a" * 64,
            generation_id=str(uuid4()),
        )

    monkeypatch.setattr(search_api, "execute", profile)
    payload = {
        "q": "red shoes",
        "size": 3,
        "filters": [{"field": "item_id", "operator": "equals", "value": "one"}],
        "facets": ["item_id"],
    }
    pricing = client.post(
        "/v1/billing/quote",
        headers=headers(account),
        json={"route": "POST /v1/search", "request": payload},
    )
    assert pricing.status_code == 200 and pricing.json()["total_rial"] == 24
    first = client.post("/v1/search", headers=headers(account, str(uuid4())), json=payload)
    assert first.status_code == 200 and first.headers["x-search-cost-rial"] == "24"
    payload["cursor"] = first.json()["next_cursor"]
    # Size omitted on continuation inherits the page size used for its quote.
    payload.pop("size")
    next_page = client.post("/v1/search", headers=headers(account, str(uuid4())), json=payload)
    assert next_page.status_code == 200 and next_page.headers["x-search-cost-rial"] == "24"

    def contextual_result(*args, **kwargs):
        if kwargs.get("facet"):
            return json.dumps({"facet": {"more_cursor": None}})
        if getattr(args[-1], "cursor", None):
            return json.dumps({"next_cursor": None})
        assert args[-1].size == 20
        return json.dumps(
            {
                "next_cursor": "contextual-page-cursor",
                "facets": [{"more_cursor": "contextual-facet-cursor"}],
            }
        )

    monkeypatch.setattr(contextual, "run", contextual_result)
    result = client.post(
        "/v2/search",
        headers=headers(account, str(uuid4())),
        json={"q": "red shoes", "facet_groups": []},
    )
    assert result.status_code == 200 and result.headers["x-search-cost-rial"] == "34"
    result = client.post(
        "/v2/search",
        headers=headers(account, str(uuid4())),
        json={"cursor": "contextual-page-cursor"},
    )
    assert result.status_code == 200 and result.headers["x-search-cost-rial"] == "34"
    result = client.post(
        "/v2/search/facets/more",
        headers=headers(account, str(uuid4())),
        json={"cursor": "contextual-facet-cursor"},
    )
    assert result.status_code == 200 and result.headers["x-search-cost-rial"] == "62"
    assert balance(env, account) == 1000 - 24 - 24 - 34 - 34 - 62
    before = balance(env, account)
    bad = client.post(
        "/v2/search", headers=headers(account, str(uuid4())), json={"q": "x", "size": 101}
    )
    assert bad.status_code == 400 and balance(env, account) == before


def test_common_auth_failures_change_password_rate_limits_and_payload_bounds(customer_env):
    env = customer_env
    client = env["client"]
    account = env["register"]()
    change = client.post(
        "/v1/auth/password/change",
        headers=headers(account),
        json={"current_password": PASSWORD, "new_password": "Another long password 234!"},
    )
    assert change.status_code == 204
    assert client.get("/v1/auth/me", headers=headers(account)).status_code == 401
    assert (
        client.post(
            "/v1/auth/login",
            json={"email": account["account"]["email"], "password": "Another long password 234!"},
        ).status_code
        == 200
    )
    oversized = client.post("/v1/auth/login", content='{"email":"' + "a" * 20000 + '"}')
    assert oversized.status_code == 413 and "a" * 100 not in oversized.text
    client.app.state.settings.auth_mock_delivery_enabled = False
    client.app.state.settings.auth_smtp_host = None
    assert (
        client.post(
            "/v1/auth/email/verification-request", json={"email": "unknown@example.test"}
        ).status_code
        == 503
    )
    client.app.state.settings.auth_mock_delivery_enabled = True
    for _ in range(21):
        response = client.post(
            "/v1/auth/login", json={"email": "unknown@example.test", "password": "incorrect"}
        )
    assert response.status_code == 429


def test_endpoint_only_signup_to_published_search_with_real_workers(customer_env, tmp_path):
    """Customer state is created only through HTTP; normal workers finish indexing."""
    import subprocess
    import sys
    import time
    from pathlib import Path

    from pydantic import SecretStr
    from test_acceptance import body
    from test_indexing import cleanup_indexes
    from test_mutation_lifecycle import mutation

    from search_platform.infrastructure.opensearch import OpenSearch

    if (
        "ACCOUNT_TEST_OPENSEARCH_URL" not in os.environ
        or "ACCOUNT_TEST_WORKER_URL" not in os.environ
    ):
        pytest.skip("Live customer OpenSearch/worker URLs not configured")
    env = customer_env
    client = env["client"]
    settings = client.app.state.settings
    settings.opensearch_url = os.environ["ACCOUNT_TEST_OPENSEARCH_URL"]
    if "ACCOUNT_TEST_OPENSEARCH_PASSWORD" in os.environ:
        settings.opensearch_password = SecretStr(os.environ["ACCOUNT_TEST_OPENSEARCH_PASSWORD"])
    client.app.state.search_engine.close()
    adapter = client.app.state.search_engine = OpenSearch(settings)
    adapter.ready()
    account = env["register"]()
    tenant = account["account"]["tenant_id"]
    charge(env, account, 10000)
    child_env = dict(
        os.environ,
        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
        OPENSEARCH_URL=settings.opensearch_url,
        OPENSEARCH_PASSWORD=settings.opensearch_password.get_secret_value(),
        WORKER_DATABASE_URL=os.environ["ACCOUNT_TEST_WORKER_URL"],
        WORKER_POLL_SECONDS="0.1",
        WORKER_IDLE_POLL_SECONDS="0.1",
        OBJECT_STORAGE_DIRECTORY=str(tmp_path / "objects"),
    )
    processes, logs = [], []
    try:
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
        for index in range(3):
            created = client.post(
                "/v1/canonical/mutations",
                headers=headers(account),
                json=body(
                    source_id="primary",
                    event_id=f"create-{index}",
                    entity={"type": "item", "id": f"tea-{index}"},
                    payload={"title": f"Saffron tea {index}"},
                ),
            )
            assert created.status_code == 202, created.text
            published = client.post(
                "/v1/canonical/mutations",
                headers=headers(account),
                json=mutation(
                    "set_visibility",
                    created.json(),
                    event=f"publish-{index}",
                    entity={"type": "item", "id": f"tea-{index}"},
                    source_id="primary",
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
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            status = client.get("/v1/catalog/search-status", headers=headers(account))
            assert status.status_code == 200, status.text
            assert status.json()["status"] != "needs_attention", status.text
            if status.json()["status"] == "ready":
                break
            assert all(p.poll() is None for p in processes)
            time.sleep(0.2)
        else:
            for log in logs:
                log.flush()
                log.seek(0)
                print(log.read())
            pytest.fail("Automatic index setup did not reach ready: " + status.text)
        settings.search_indexed_enabled = True
        first = client.post(
            "/v1/search", headers=headers(account, str(uuid4())), json={"q": "Saffron", "size": 1}
        )
        assert first.status_code == 200, first.text
        assert first.json()["item_total"] == 3 and len(first.json()["items"]) == 1
        assert first.headers["x-search-cost-rial"] == "13"
        key = str(uuid4())
        second = client.post(
            "/v1/search",
            headers=headers(account, key),
            json={"q": "Saffron", "cursor": first.json()["next_cursor"]},
        )
        assert second.status_code == 200, second.text
        assert second.headers["x-search-cost-rial"] == "13"
        again = client.post(
            "/v1/search",
            headers=headers(account, key),
            json={"q": "Saffron", "cursor": first.json()["next_cursor"]},
        )
        assert again.status_code == 200 and again.json() == second.json()
        lexical = client.get("/v1/search?q=Saffron", headers=headers(account, str(uuid4())))
        assert lexical.status_code == 200 and len(lexical.json()["items"]) == 3, lexical.text
        contextual = client.post(
            "/v2/search",
            headers=headers(account, str(uuid4())),
            json={"q": "Saffron", "size": 1, "facet_groups": []},
        )
        assert contextual.status_code == 200 and contextual.json()["item_total"] == 3, (
            contextual.text
        )
        assert contextual.headers["x-search-cost-rial"] == "13"
        more = client.post(
            "/v2/search",
            headers=headers(account, str(uuid4())),
            json={"cursor": contextual.json()["next_cursor"]},
        )
        assert more.status_code == 200 and more.headers["x-search-cost-rial"] == "13", more.text
        before = balance(env, account)
        released = client.post(
            "/v1/search/cursors/release",
            headers=headers(account),
            json={"cursor": second.json()["next_cursor"]},
        )
        assert released.status_code == 204 and balance(env, account) == before
        assert before == 10000 - 13 - 13 - 32 - 13 - 13
        assert client.get("/v1/financial/receipts", headers=headers(account)).json()["items"]
        assert (
            client.get("/v1/onboarding", headers=headers(account)).json()["next_action"] == "search"
        )
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for log in logs:
            log.close()
        cleanup_indexes({"admin": env["admin"], "tenants": [tenant, tenant]}, adapter)
        with env["admin"].begin() as c:
            for table in ("projection_transition", "item_materialization"):
                c.execute(text(f"DELETE FROM platform.{table} WHERE tenant_id=:t"), {"t": tenant})


def test_inflight_search_retry_does_not_run_or_charge_again(customer_env, monkeypatch):
    from threading import Event

    import search_platform.search.api as search_api

    env = customer_env
    account = env["register"]()
    charge(env, account)
    entered, proceed = Event(), Event()

    def slow_search(*args, **kwargs):
        entered.set()
        assert proceed.wait(10)
        return SearchResponse(items=[])

    monkeypatch.setattr(search_api, "search", slow_search)
    key = str(uuid4())
    client = env["client"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.get, "/v1/search?q=shoes", headers=headers(account, key))
        try:
            assert entered.wait(5)
            duplicate = client.get("/v1/search?q=shoes", headers=headers(account, key))
            assert (
                duplicate.status_code == 409
                and duplicate.json()["error"]["code"] == "REQUEST_IN_PROGRESS"
            )
            assert balance(env, account) == 968
        finally:
            proceed.set()
        assert first.result(timeout=10).status_code == 200
    assert balance(env, account) == 968


def test_additional_source_cannot_bypass_customer_billing(customer_env):
    from search_platform.infrastructure.local_provision import issue_token, provision

    env = customer_env
    account = env["register"]()
    settings = env["client"].app.state.settings
    principal, version = provision(
        env["admin"], account["account"]["tenant_id"], "secondary", own_items=False
    )
    token = issue_token(settings, account["account"]["tenant_id"], "secondary", principal, version)
    response = env["client"].get(
        "/v1/search?q=shoes",
        headers={"Authorization": "Bearer " + token, "Idempotency-Key": str(uuid4())},
    )
    assert (
        response.status_code == 403
        and response.json()["error"]["code"] == "CUSTOMER_OWNER_REQUIRED"
    )
    assert balance(env, account) == 0
