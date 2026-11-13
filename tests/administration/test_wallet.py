from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def test_adjustment_atomic_idempotent_and_audited(admin_env):
    e = admin_env
    c = e["client"]
    h = e["headers"]
    user = c.post(
        "/v1/admin/users",
        headers=h,
        json=dict(
            email=f"wallet-{uuid4()}@example.test",
            display_name="Wallet QA",
            password="Customer password 123!",
        ),
    ).json()
    tenant = user["tenant_id"]
    route = f"/v1/admin/users/{tenant}/wallet-adjustments"
    body = dict(operation_id=str(uuid4()), amount_rial=1000, reason="QA opening credit")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: c.post(route, headers=h, json=body), range(2)))
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    assert {r.json()["replayed"] for r in responses} == {True, False}
    assert c.post(route, headers=h, json={**body, "amount_rial": 2000}).status_code == 409
    assert (
        c.post(
            route, headers=h, json={**body, "operation_id": str(uuid4()), "amount_rial": -1001}
        ).status_code
        == 409
    )
    with e["engine"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT balance FROM platform.customer_wallet WHERE tenant_id=:t"),
                dict(t=tenant),
            ).scalar_one()
            == 1000
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.wallet_transaction WHERE tenant_id=:t AND kind='admin_adjustment'"
                ),
                dict(t=tenant),
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.administrator_audit WHERE target=:t AND action='adjust_wallet'"
                ),
                dict(t=tenant),
            ).scalar_one()
            == 1
        )


def test_app_database_role_cannot_read_admin_credentials(admin_env):
    import os

    from sqlalchemy import create_engine

    engine = create_engine(os.environ["ADMIN_TEST_APP_URL"])
    try:
        with engine.begin() as connection, pytest.raises(DBAPIError):
            connection.execute(text("SELECT password_hash FROM platform.administrator"))
    finally:
        engine.dispose()
