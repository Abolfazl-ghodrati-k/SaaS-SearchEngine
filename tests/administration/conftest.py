import os
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_acceptance import cleanup_tenants
from test_indexing import cleanup_indexes

from search_platform.accounts.security import password_hash, token_hash
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.main import app


class AdministrationClient(TestClient):
    def __init__(self, existing_admins):
        super().__init__(app)
        self.existing_admins = existing_admins
        self.tenants = set()
        self.invited_admins = set()
        self.sessions = set()

    def request(self, method, url, **kwargs):
        response = super().request(method, url, **kwargs)
        if method == "POST" and response.status_code == 201:
            if url == "/v1/admin/users":
                self.tenants.add(response.json()["tenant_id"])
            elif url == "/v1/admin/administrators/invitations":
                admin_id = response.json()["admin_id"]
                if admin_id not in self.existing_admins:
                    self.invited_admins.add(admin_id)
        if (
            method == "POST"
            and response.status_code == 200
            and url in ("/v1/admin/auth/login", "/v1/admin/auth/refresh")
        ):
            self.sessions.add(token_hash(response.json()["refresh_token"]))
        return response


def cleanup_administrator_state(engine, client, main_id, previous_hash):
    with engine.begin() as connection:
        # Adjustment rows must go before the owned customer wallets.
        if client.tenants:
            connection.execute(
                text("DELETE FROM platform.administrator_adjustment WHERE tenant_id = ANY(:ids)"),
                {"ids": sorted(client.tenants)},
            )
        targets = sorted(client.tenants | client.invited_admins)
        if targets:
            connection.execute(
                text("""DELETE FROM platform.administrator_audit
                    WHERE admin_id=:admin AND target = ANY(:targets)"""),
                {"admin": main_id, "targets": targets},
            )
        if client.sessions:
            connection.execute(
                text("DELETE FROM platform.administrator_session WHERE token_hash = ANY(:tokens)"),
                {"tokens": sorted(client.sessions)},
            )
        if client.invited_admins:
            for table in (
                "administrator_audit",
                "administrator_session",
                "administrator_invitation",
                "administrator",
            ):
                connection.execute(
                    text(
                        f"DELETE FROM platform.{table} WHERE admin_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"ids": sorted(client.invited_admins)},
                )
        connection.execute(
            text("UPDATE platform.administrator SET password_hash=:old WHERE admin_id=:admin"),
            {"old": previous_hash, "admin": main_id},
        )


def cleanup_customers(engine, settings, tenants):
    if not tenants:
        return
    adapter = OpenSearch(settings)
    with ExitStack() as resources:
        resources.callback(adapter.close)
        for tenant in sorted(tenants):
            owned = [tenant, tenant]
            resources.callback(cleanup_tenants, engine, owned)
            resources.callback(cleanup_indexes, {"admin": engine, "tenants": owned}, adapter)


@pytest.fixture
def admin_env(monkeypatch):
    if "ADMIN_TEST_APP_URL" not in os.environ:
        pytest.skip("Isolated administrator database required")
    monkeypatch.setenv("DATABASE_URL", os.environ["ADMIN_TEST_APP_URL"])
    monkeypatch.setenv("ADMIN_INVITATION_DELIVERY", "link")
    settings = Settings()
    engine = create_engine(os.environ["ADMIN_TEST_OWNER_URL"])
    email = "abgkcode@gmail.com"
    password = "Administrator test password 123!"
    with ExitStack() as resources:
        resources.callback(engine.dispose)
        with engine.begin() as connection:
            existing_admins = set(
                connection.execute(text("SELECT admin_id::text FROM platform.administrator"))
                .scalars()
                .all()
            )
            client = AdministrationClient(existing_admins)
            admin_id, previous_hash = connection.execute(
                text("""SELECT admin_id, password_hash FROM platform.administrator
                    WHERE email=:email FOR UPDATE"""),
                {"email": email},
            ).one()
            connection.execute(
                text("UPDATE platform.administrator SET password_hash=:hash WHERE admin_id=:id"),
                {"hash": password_hash(password), "id": admin_id},
            )
        resources.callback(cleanup_customers, engine, settings, client.tenants)
        resources.callback(cleanup_administrator_state, engine, client, admin_id, previous_hash)
        with client:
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
