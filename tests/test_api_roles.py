"""Actual independently configured role surfaces retain normal authorization."""

import pytest
from fastapi.testclient import TestClient

from search_platform.main import app


@pytest.mark.parametrize(
    "role,allowed,denied",
    [
        ("search", "/v1/search", "/v1/canonical/mutations"),
        ("ingestion", "/v1/canonical/mutations", "/v1/search"),
        ("control", "/v1/lexical-registries/preview", "/v1/canonical/mutations"),
    ],
)
def test_role_surface_restricts_other_operations_and_keeps_authentication(
    monkeypatch, role, allowed, denied
):
    monkeypatch.setenv("API_ROLE", role)
    if role == "ingestion":
        monkeypatch.delenv("OPENSEARCH_PASSWORD", raising=False)
    with TestClient(app) as client:
        assert client.post(allowed, json={}).status_code == 401
        result = client.post(denied, json={})
        assert result.status_code == 404 and result.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get("/openapi.json").status_code == 404
