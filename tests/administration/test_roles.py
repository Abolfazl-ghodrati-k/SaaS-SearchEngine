from uuid import uuid4

from .invitation_helpers import activate


def test_access_levels_enforced_for_users_and_wallets(admin_env):
    e = admin_env
    c = e["client"]
    user = c.post(
        "/v1/admin/users",
        headers=e["headers"],
        json=dict(
            email=f"role-user-{uuid4()}@example.test",
            display_name="Role test",
            password="Customer password 123!",
        ),
    ).json()
    for role in ("viewer", "operator", "finance"):
        _, headers = activate(e, role)
        assert c.get("/v1/admin/users", headers=headers).status_code == 200
        created = c.post(
            "/v1/admin/users",
            headers=headers,
            json=dict(
                email=f"{role}-{uuid4()}@example.test",
                display_name="New customer",
                password="Customer password 123!",
            ),
        )
        assert created.status_code == (201 if role == "operator" else 403), created.text
        adjusted = c.post(
            "/v1/admin/users/" + user["tenant_id"] + "/wallet-adjustments",
            headers=headers,
            json=dict(
                operation_id=str(uuid4()), amount_rial=100, reason="Role permission verification"
            ),
        )
        assert adjusted.status_code == (200 if role == "finance" else 403), adjusted.text
