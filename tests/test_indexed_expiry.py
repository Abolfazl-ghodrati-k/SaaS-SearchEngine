"""Expired PIT ownership cleanup is tenant-bound and preserves live sessions."""

import os
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_projection import projection as projection

from search_platform.search.expiry import expire_sessions


def test_expiry_limit_is_bounded_before_database_access():
    for value in (0, 101, True, -1):
        with pytest.raises(ValueError):
            expire_sessions(Mock(), Mock(), "tenant", value)


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real dependencies required")
def test_expiry_cleans_only_expired_owned_sessions_and_closes_after_sql(projection):
    f = projection
    tenant = f["tenants"][0]
    with f["admin"].begin() as c:
        for expired, token_hash in ((True, "a" * 64), (False, "b" * 64)):
            c.execute(
                text("""INSERT INTO platform.indexed_search_session
              (tenant_id,source_id,token_hash,principal_id,credential_version,generation_id,
              generation_version,generation_epoch,compiled_semantic_digest,request_hash,security_hash,
              pit_id,frozen_at,created_at,expires_at)
              SELECT :tenant,'source',:token,principal_id,credential_version,:generation,1,1,
                'digest','request','security',:pit,clock_timestamp()-interval '400 seconds',
                CASE WHEN :expired THEN clock_timestamp()-interval '300 seconds' ELSE clock_timestamp() END,
                CASE WHEN :expired THEN clock_timestamp()-interval '181 seconds' ELSE clock_timestamp()+interval '100 seconds' END
              FROM platform.source_registration WHERE tenant_id=:tenant AND source_id='source'"""),
                {
                    "tenant": tenant,
                    "token": token_hash,
                    "generation": uuid4(),
                    "pit": "expired-pit" if expired else "live-pit",
                    "expired": expired,
                },
            )
    adapter = Mock()

    def close(*a, **k):
        assert f["worker"].pool.checkedout() == 0
        assert k["json"] == {"pit_id": ["expired-pit"]}

    adapter.request.side_effect = close
    assert expire_sessions(f["worker"], adapter, f["tenants"][1]) == 0
    assert expire_sessions(f["worker"], adapter, tenant, 1) == 1
    assert expire_sessions(f["worker"], adapter, tenant) == 0
    adapter.request.assert_called_once()
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT pit_id FROM platform.indexed_search_session WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == "live-pit"
        )
