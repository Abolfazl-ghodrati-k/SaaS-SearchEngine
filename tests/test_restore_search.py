"""Lost engine reconstruction stays closed, pinned, bounded and resumable."""

from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import delete_fixture_indexes
from test_indexing import indexing as indexing
from test_profile_search import search
from test_projection import projection as projection
from test_rich_profile_search import rich

from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.infrastructure.restore_search import reconstruct


def test_privileged_restore_recovers_rich_active_index_and_resume_stays_closed(
    indexing, monkeypatch
):
    f = indexing
    generation, _ = rich(f, monkeypatch)
    query = {"q": "shared", "size": 4, "grouping": "canonical_group", "facets": ["brand", "group"]}
    before = search(f, query).json()
    delete_fixture_indexes(f["adapter"], [UUID(generation["generation_id"])])
    assert search(f, query).status_code == 503
    write = f["adapter"].write_compiled
    attempts = [0]

    def interrupt(*args, **kwargs):
        attempts[0] += 1
        if attempts[0] == 2:
            raise EngineFailure("RESTORE_TEST_INTERRUPTION")
        return write(*args, **kwargs)

    monkeypatch.setattr(f["adapter"], "write_compiled", interrupt)
    with pytest.raises(EngineFailure):
        reconstruct(f["admin"], f["adapter"], f["tenants"][0])
    assert search(f, query).status_code == 403
    monkeypatch.setattr(f["adapter"], "write_compiled", write)
    result = reconstruct(f["admin"], f["adapter"], f["tenants"][0])
    assert result["documents"] == 3 and result["generation"] == generation["generation_id"]
    assert search(f, query).status_code == 403
    with f["admin"].begin() as c:
        c.execute(
            text("UPDATE platform.source_search_policy SET admitted=true WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        )
    assert search(f, query).json() == before
    with pytest.raises(ValueError, match="Privileged offline restore role required"):
        reconstruct(f["runtime"], f["adapter"], f["tenants"][0])
