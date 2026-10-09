"""Compact search authentication preserves transaction isolation and live fences."""

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup

from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def test_compact_context_checks_live_source_and_clears_after_transaction(setup):
    claims = [verify_bearer("Bearer " + token, setup["settings"]) for token in setup["tokens"]]
    for identity in claims:
        with authenticated_transaction(setup["runtime"], identity, compact=True) as (connection, _):
            assert connection.execute(
                text("SELECT current_setting('app.tenant_id'),current_setting('app.source_id')")
            ).one() == (identity.tenant_id, identity.source_id)
            assert connection.execute(
                text("SELECT DISTINCT tenant_id FROM platform.source_registration")
            ).scalars().all() == [identity.tenant_id]
        with setup["runtime"].connect() as connection:
            assert (
                connection.execute(
                    text("SELECT COALESCE(current_setting('app.tenant_id',true),'')")
                ).scalar_one()
                == ""
            )
    with setup["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.source_registration SET credential_version=credential_version+1 WHERE tenant_id=:tenant"
            ),
            {"tenant": claims[0].tenant_id},
        )
    with pytest.raises(AcceptanceError) as failure:
        with authenticated_transaction(setup["runtime"], claims[0], compact=True):
            pytest.fail("Revoked source was authenticated")
    assert failure.value.status == 401
    with authenticated_transaction(setup["runtime"], claims[1], compact=True) as (connection, _):
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.source_registration")
            ).scalar_one()
            == 1
        )


def test_compact_context_function_is_invoker_and_private(setup):
    with setup["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT prosecdef,
          has_function_privilege('public',oid,'EXECUTE'),
          has_function_privilege('search_worker',oid,'EXECUTE'),
          has_function_privilege('search_app',oid,'EXECUTE'),proconfig
          FROM pg_proc WHERE oid='platform.authenticate_source_context(text,text,text,bigint)'::regprocedure""")
        ).one() == (False, False, False, True, ["search_path=pg_catalog, platform"])
