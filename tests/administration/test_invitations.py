from sqlalchemy import text

from .invitation_helpers import PASSWORD, activate, invite_admin


def test_invited_email_sets_password_once_then_signs_in(admin_env):
    e = admin_env
    c = e["client"]
    account, token = invite_admin(e)
    assert (
        c.post(
            "/v1/admin/auth/login", json=dict(email=account["email"], password=PASSWORD)
        ).status_code
        == 401
    )
    assert (
        c.post("/v1/admin/auth/invitations/inspect", json=dict(token=token)).json()["email"]
        == account["email"]
    )
    response = c.post("/v1/admin/auth/set-password", json=dict(token=token, password=PASSWORD))
    assert response.status_code == 200, response.text
    assert (
        c.post("/v1/admin/auth/set-password", json=dict(token=token, password=PASSWORD)).status_code
        == 400
    )
    login = c.post("/v1/admin/auth/login", json=dict(email=account["email"], password=PASSWORD))
    assert login.status_code == 200 and login.json()["account"]["access_level"] == "viewer"
    with e["engine"].connect() as connection:
        stored = connection.execute(
            text("SELECT token_hash FROM platform.administrator_invitation WHERE admin_id=:a"),
            dict(a=account["admin_id"]),
        ).scalar_one()
        assert stored != token and len(stored) == 64


def test_expired_and_reissued_invites_and_main_identity_are_protected(admin_env):
    e = admin_env
    c = e["client"]
    account, old = invite_admin(e)
    _, new = invite_admin(e, email=account["email"])
    assert c.post("/v1/admin/auth/invitations/inspect", json=dict(token=old)).status_code == 400
    with e["engine"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.administrator_invitation SET expires_at=clock_timestamp()-interval '1 second' WHERE admin_id=:a"
            ),
            dict(a=account["admin_id"]),
        )
    assert (
        c.post("/v1/admin/auth/set-password", json=dict(token=new, password=PASSWORD)).status_code
        == 400
    )
    assert (
        c.post(
            "/v1/admin/administrators/invitations",
            headers=e["headers"],
            json=dict(email="abgkcode@gmail.com", display_name="Forbidden", access_level="viewer"),
        ).status_code
        == 409
    )
    assert (
        c.post(
            "/v1/admin/administrators/access",
            headers=e["headers"],
            json=dict(admin_id=str(e["admin_id"]), access_level="viewer", active=False),
        ).status_code
        == 409
    )


def test_lower_admin_cannot_invite_and_access_changes_revoke_sessions(admin_env):
    e = admin_env
    c = e["client"]
    account, h = activate(e, "operator")
    assert c.get("/v1/admin/administrators", headers=h).status_code == 403
    assert (
        c.post(
            "/v1/admin/administrators/invitations",
            headers=h,
            json=dict(email="denied@example.test", display_name="Denied", access_level="viewer"),
        ).status_code
        == 403
    )
    assert c.get("/v1/admin/jobs", headers=h).status_code == 200
    result = c.post(
        "/v1/admin/administrators/access",
        headers=e["headers"],
        json=dict(admin_id=account["admin_id"], access_level="viewer", active=True),
    )
    assert result.status_code == 200, result.text
    assert c.get("/v1/admin/jobs", headers=h).status_code == 401
