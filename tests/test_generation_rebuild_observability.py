from sqlalchemy import text
from test_acceptance import post
from test_acceptance import setup as setup_fixture
from test_generation_rebuild import (
    due_rebuild,
    managed_generation,
    take_rebuild,
)
from test_indexing import indexing as indexing_fixture
from test_projection import claim as projection_claim
from test_projection import finish
from test_projection import projection as projection_fixture

from search_platform.indexing.observability import _latest_counts
from search_platform.indexing.rebuild import process as process_rebuild

indexing = indexing_fixture
projection = projection_fixture
setup = setup_fixture


def _headers(fixture, index=0):
    return {"Authorization": f"Bearer {fixture['tokens'][index]}"}


def test_rebuild_diagnostics_are_authorized_bounded_and_read_only(indexing):
    generation, _ = managed_generation(indexing)
    with indexing["admin"].connect() as connection:
        before = connection.execute(
            text("""SELECT status,phase,processed_count,enqueued_count,attempts,lease_token
              FROM platform.generation_rebuild WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        ).one()

    response = indexing["client"].get(
        f"/v1/generations/{generation}/rebuild/diagnostics", headers=_headers(indexing)
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["requirements"] == {
        "total": 0,
        "satisfied": 0,
        "remaining": 0,
        "quarantined_or_cancelled": 0,
    }
    assert payload["boundary"]["scope_count"] >= 1
    assert "source_id" not in str(payload["boundary"])
    assert "worker_id" not in payload and "lease_token" not in str(payload)
    assert (
        indexing["client"].get(f"/v1/generations/{generation}/rebuild/diagnostics").status_code
        == 401
    )
    assert (
        indexing["client"]
        .get(f"/v1/generations/{generation}/rebuild/diagnostics", headers=_headers(indexing, 1))
        .status_code
        == 404
    )
    with indexing["admin"].connect() as connection:
        after = connection.execute(
            text("""SELECT status,phase,processed_count,enqueued_count,attempts,lease_token
              FROM platform.generation_rebuild WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": indexing["tenants"][0], "generation": generation},
        ).one()
    assert after == before
    assert _latest_counts[("pending", "scan")] == 1


def test_rebuild_diagnostics_reports_requirement_progress_and_retry(indexing):
    assert post(indexing).status_code == 202
    finish(indexing, projection_claim(indexing))
    generation, _ = managed_generation(indexing)
    assert process_rebuild(indexing["worker"], take_rebuild(indexing)) == "pending"
    due_rebuild(indexing)
    response = indexing["client"].get(
        f"/v1/generations/{generation}/rebuild/diagnostics", headers=_headers(indexing)
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["phase"] == "drain"
    assert payload["processed_count"] == 1
    assert payload["requirements"] == {
        "total": 1,
        "satisfied": 0,
        "remaining": 1,
        "quarantined_or_cancelled": 0,
    }
    assert payload["retry_attempt_count"] == 0
