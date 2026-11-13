from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

PASSWORD = "Invited administrator password 123!"


def invite_admin(env, level="viewer", email=None):
    email = email or f"{level}-{uuid4()}@example.test"
    result = env["client"].post(
        "/v1/admin/administrators/invitations",
        headers=env["headers"],
        json=dict(email=email, display_name="Invited operator", access_level=level),
    )
    assert result.status_code == 201, result.text
    token = parse_qs(urlsplit(result.json()["setup_url"]).fragment)["token"][0]
    return result.json(), token


def activate(env, level):
    account, token = invite_admin(env, level)
    result = env["client"].post(
        "/v1/admin/auth/set-password", json=dict(token=token, password=PASSWORD)
    )
    assert result.status_code == 200, result.text
    login = env["client"].post(
        "/v1/admin/auth/login", json=dict(email=account["email"], password=PASSWORD)
    )
    assert login.status_code == 200, login.text
    return account, {"Authorization": "Bearer " + login.json()["access_token"]}
