import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from search_platform.accounts.security import password_hash
from search_platform.main import app


@pytest.fixture
def admin_env(monkeypatch):
    if "ADMIN_TEST_APP_URL" not in os.environ:
        pytest.skip("Isolated administrator database required")
    monkeypatch.setenv("DATABASE_URL", os.environ["ADMIN_TEST_APP_URL"])
    monkeypatch.setenv("ADMIN_INVITATION_DELIVERY", "link")
    engine = create_engine(os.environ["ADMIN_TEST_OWNER_URL"])
    email = "abgkcode@gmail.com"
    password = "Administrator test password 123!"
    with engine.begin() as c:
        admin_id = c.execute(
            text(
                "UPDATE platform.administrator SET password_hash=:h WHERE email=:e RETURNING admin_id"
            ),
            dict(e=email, h=password_hash(password)),
        ).scalar_one()
    with TestClient(app) as client:
        login = client.post("/v1/admin/auth/login", json=dict(email=email, password=password))
        assert login.status_code == 200, login.text
        tokens = login.json()
        headers = {"Authorization": "Bearer " + tokens["access_token"]}
        yield dict(
            client=client,
            headers=headers,
            tokens=tokens,
            engine=engine,
            email=email,
            password=password,
            admin_id=admin_id,
        )
    with engine.begin() as c:
        c.execute(
            text("DELETE FROM platform.administrator_audit WHERE admin_id=:a"), dict(a=admin_id)
        )
        c.execute(
            text("DELETE FROM platform.administrator_adjustment WHERE admin_id=:a"),
            dict(a=admin_id),
        )
        c.execute(
            text("DELETE FROM platform.administrator_session WHERE admin_id=:a"), dict(a=admin_id)
        )
        c.execute(
            text(
                "UPDATE platform.administrator SET password_hash=NULL,active=true WHERE admin_id=:a"
            ),
            dict(a=admin_id),
        )
    engine.dispose()
