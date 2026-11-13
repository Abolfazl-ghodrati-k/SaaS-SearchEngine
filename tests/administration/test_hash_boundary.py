def test_unauthenticated_create_does_not_hash_password(admin_env, monkeypatch):
    def unexpected_hash(_):
        raise AssertionError("Anonymous request reached password hashing")

    monkeypatch.setattr("search_platform.administration.api.password_hash", unexpected_hash)
    response = admin_env["client"].post(
        "/v1/admin/users",
        json=dict(
            email="anonymous@example.test",
            display_name="Denied",
            password="Long enough password 123!",
        ),
    )
    assert response.status_code == 401
