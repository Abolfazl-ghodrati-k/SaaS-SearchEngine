"""A new interpreter continues a durable indexed journey after activation."""

import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_phase2_control import release
from test_plan_generation_activation import take_activation
from test_profile_search import populated, replacement_profile, search
from test_profile_search import transitioning_profile as transitioning_profile
from test_projection import projection as projection

from search_platform.indexing import plan_activation
from search_platform.search.indexed import decode

pytestmark = pytest.mark.skipif(
    "TEST_ADMIN_URL" not in os.environ, reason="real dependencies required"
)


def test_new_process_continues_original_generation_and_fixed_session(
    transitioning_profile, monkeypatch
):
    f = transitioning_profile
    settings = f["client"].app.state.settings
    monkeypatch.setattr(settings, "search_indexed_enabled", True)
    old = populated(f)
    new, activate = replacement_profile(f, old, 0.1)
    query = {
        "q": "shared",
        "size": 1,
        "facets": ["identifier"],
        "sort": {"field": "identifier", "direction": "asc"},
    }
    first = search(f, query)
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    token_hash = decode(cursor, settings)[0]
    with f["admin"].connect() as c:
        expiry = c.execute(
            text("SELECT expires_at FROM platform.indexed_search_session WHERE token_hash=:token"),
            {"token": token_hash},
        ).scalar_one()
    activate()
    assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
    # Credentials use stdin, never command-line arguments or printed output.
    script = """
import json,sys
from fastapi.testclient import TestClient
from search_platform.main import app
payload=json.load(sys.stdin)
with TestClient(app) as client:
    response=client.post("/v1/search",json=payload["request"],
        headers={"Authorization":"Bearer "+payload["bearer"]})
    print(json.dumps({"status":response.status_code,"body":response.json()}))
"""
    child = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps({"request": {**query, "cursor": cursor}, "bearer": f["tokens"][0]}),
        text=True,
        capture_output=True,
        timeout=45,
        check=True,
    )
    result = json.loads(child.stdout)
    assert result["status"] == 200, result
    second = result["body"]
    assert second["generation_id"] == old["generation_id"]
    assert second["compiled_semantic_digest"] == first.json()["compiled_semantic_digest"]
    assert second["facets"] == first.json()["facets"]
    assert second["items"][0]["item_id"] == "b"
    assert search(f, {**query, "cursor": cursor}).json() == second
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT expires_at FROM platform.indexed_search_session WHERE token_hash=:token"
                ),
                {"token": token_hash},
            ).scalar_one()
            == expiry
        )
    fresh = search(f, query)
    assert fresh.status_code == 200 and fresh.json()["generation_id"] == new["generation_id"]
    assert release(f, cursor).status_code == 204
    assert release(f, fresh.json()["next_cursor"]).status_code == 204
