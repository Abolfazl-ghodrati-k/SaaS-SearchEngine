from uuid import uuid4

import jwt

from search_platform.configuration.settings import Settings


def test_admin_authentication_is_separate_and_no_signup(admin_env):
    e = admin_env
    c = e["client"]
    h = e["headers"]
    assert c.get("/v1/admin/summary").status_code == 401
    assert c.post("/v1/admin/auth/signup", json={}).status_code in (404, 405)
    assert c.get("/v1/admin/auth/me", headers=h).json()["role"] == "administrator"
    assert c.get("/v1/wallet", headers=h).status_code == 401
    settings = Settings()
    token = jwt.decode(e["tokens"]["access_token"], options={"verify_signature": False})
    token["aud"] = settings.auth_audience
    token["role"] = "customer"
    forged = jwt.encode(token, settings.auth_signing_key.get_secret_value(), algorithm="HS256")
    assert (
        c.get("/v1/admin/users", headers={"Authorization": "Bearer " + forged}).status_code == 401
    )


def test_users_job_filters_and_profile_edit(admin_env):
    e = admin_env
    c = e["client"]
    h = e["headers"]
    email = f"user-{uuid4()}@example.test"
    user = c.post(
        "/v1/admin/users",
        headers=h,
        json=dict(email=email, display_name="مشتری آزمایشی", password="Customer password 123!"),
    )
    assert user.status_code == 201, user.text
    tenant = user.json()["tenant_id"]
    rows = c.get("/v1/admin/users", headers=h, params=dict(q=email)).json()
    assert rows["total"] == 1 and rows["items"][0]["balance_rial"] == 0
    assert (
        c.post(
            "/v1/admin/users/" + tenant,
            headers=h,
            json=dict(email=email, display_name="Edited", active=False),
        ).status_code
        == 200
    )
    assert (
        c.get("/v1/admin/users", headers=h, params=dict(tenant_id=tenant)).json()["items"][0][
            "active"
        ]
        is False
    )
    for route in ("jobs", "usage"):
        result = c.get(
            "/v1/admin/" + route, headers=h, params=dict(tenant_id=tenant, status="pending")
        )
        assert result.status_code == 200, result.text
        assert result.json()["items"] == []
    assert c.get("/v1/admin/audit", headers=h).status_code == 200
