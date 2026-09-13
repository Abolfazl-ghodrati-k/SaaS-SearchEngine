import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine, check_database, tenant_transaction
from search_platform.main import app
from search_platform.tenancy.context import TenantContext


def test_context_validation() -> None:
    with pytest.raises(ValidationError):
        TenantContext(tenant_id="", source_id="source")


def test_health() -> None:
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").json() == {"status": "ready"}
        assert client.post("/v1/canonical/mutations", json={}).status_code == 401


def test_real_postgres_tenant_isolation_and_transaction_cleanup() -> None:
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    # Force reuse of the exact same underlying connection.
    engine = build_engine(Settings())
    tenant_a, tenant_b = f"test-{uuid4()}", f"test-{uuid4()}"
    try:
        with admin.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO platform.tenant (tenant_id, placement_bucket) "
                    "VALUES (:a, 0), (:b, 0)"
                ),
                {"a": tenant_a, "b": tenant_b},
            )
        check_database(engine)
        with engine.connect() as connection:
            role = connection.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            ).one()
            assert role == (False, False)
            assert connection.execute(text("SELECT tenant_id FROM platform.tenant")).all() == []
        for tenant in (tenant_a, tenant_b, tenant_a):
            with tenant_transaction(
                engine, TenantContext(tenant_id=tenant, source_id="same-source")
            ) as connection:
                assert connection.execute(
                    text("SELECT tenant_id FROM platform.tenant")
                ).scalars().all() == [tenant]
        with pytest.raises(RuntimeError):
            with tenant_transaction(
                engine, TenantContext(tenant_id=tenant_a, source_id="source")
            ) as connection:
                connection.execute(text("CREATE TEMP TABLE rollback_probe (id integer)"))
                raise RuntimeError("injected failure")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT tenant_id FROM platform.tenant")).all() == []
            assert (
                connection.execute(text("SELECT to_regclass('pg_temp.rollback_probe')")).scalar()
                is None
            )
        with pytest.raises(DBAPIError):
            with tenant_transaction(
                engine, TenantContext(tenant_id=tenant_a, source_id="source")
            ) as connection:
                connection.execute(
                    text("UPDATE platform.tenant SET placement_bucket = 2 WHERE tenant_id = :b"),
                    {"b": tenant_b},
                )
    finally:
        with admin.begin() as connection:
            connection.execute(
                text("DELETE FROM platform.tenant WHERE tenant_id IN (:a, :b)"),
                {"a": tenant_a, "b": tenant_b},
            )
        engine.dispose()
        admin.dispose()


def test_readiness_fails_closed() -> None:
    class UnavailableEngine:
        def connect(self) -> None:
            raise RuntimeError("secret database failure")

    with TestClient(app) as client:
        app.state.engine = UnavailableEngine()
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}
        assert client.get("/health/live").status_code == 200
