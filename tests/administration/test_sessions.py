def test_refresh_rotation_logout_and_disabled_admin(admin_env):
    e = admin_env
    c = e["client"]
    result = c.post("/v1/admin/auth/refresh", json={"refresh_token": e["tokens"]["refresh_token"]})
    assert result.status_code == 200
    assert c.get("/v1/admin/users", headers=e["headers"]).status_code == 401
    assert (
        c.post(
            "/v1/admin/auth/refresh", json={"refresh_token": e["tokens"]["refresh_token"]}
        ).status_code
        == 401
    )
    h = {"Authorization": "Bearer " + result.json()["access_token"]}
    assert c.post("/v1/admin/auth/logout", headers=h).status_code == 200
    assert c.get("/v1/admin/users", headers=h).status_code == 401
