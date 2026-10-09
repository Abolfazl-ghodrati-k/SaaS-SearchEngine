"""Operator admission, catalog privileges and ordering registration invariants."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import post
from test_acceptance import setup as setup
from test_snapshot import auth


def test_restricted_traffic_is_source_private_and_can_resume_without_authority_change(setup):
    f = setup
    assert post(f).status_code == 202
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.source_search_policy VALUES(:t,'source',false,'canary excluded',clock_timestamp())"
            ),
            {"t": f["tenants"][0]},
        )
    assert f["client"].get("/v1/search?q=item", headers=auth(f)).status_code == 403
    assert f["client"].get("/v1/search?q=item", headers=auth(f, 1)).status_code == 200
    with f["admin"].begin() as c:
        c.execute(
            text("UPDATE platform.source_search_policy SET admitted=true WHERE tenant_id=:t"),
            {"t": f["tenants"][0]},
        )
    assert f["client"].get("/v1/search?q=item", headers=auth(f)).status_code == 200


def test_source_priority_is_explicit_and_cannot_change_after_canonical_history(setup):
    f = setup
    with f["admin"].begin() as c:
        c.execute(
            text(
                "INSERT INTO platform.catalog_ordering VALUES(:t,'source','item','platform_cas',7)"
            ),
            {"t": f["tenants"][0]},
        )
    assert post(f).status_code == 202
    with f["admin"].begin() as c:
        with pytest.raises(DBAPIError, match="ordering must be registered"):
            with c.begin_nested():
                c.execute(
                    text("UPDATE platform.catalog_ordering SET priority=1 WHERE tenant_id=:t"),
                    {"t": f["tenants"][0]},
                )


def test_new_tables_force_rls_and_security_functions_have_no_public_execute(setup):
    f = setup
    with f["admin"].connect() as c:
        tables = c.execute(
            text("""SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class
          JOIN pg_namespace n ON n.oid=relnamespace WHERE n.nspname='platform'
          AND (relname LIKE 'catalog_%' OR relname LIKE 'bulk_%' OR relname LIKE 'native_%' OR relname IN ('snapshot_publication','source_search_policy')) AND relkind='r'""")
        ).all()
        assert len(tables) >= 19 and all(row[1] and row[2] for row in tables)
        functions = c.execute(
            text("""SELECT p.oid::regprocedure::text,
          EXISTS(SELECT FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
          FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='platform'
          AND proname IN ('catalog_serving_payload','catalog_dependency_proofs','catalog_offer_set_proof','advance_snapshot_item_epoch','commit_snapshot_scope','guard_catalog_ordering','catalog_candidate_payloads')""")
        ).all()
        assert len(functions) == 7 and all(not row[1] for row in functions)
        for table in (
            "catalog_object",
            "bulk_operation",
            "bulk_chunk",
            "bulk_outcome",
            "native_item_version",
            "native_catalog_version",
            "source_search_policy",
        ):
            assert not c.execute(
                text("SELECT has_table_privilege('search_worker',:table,'INSERT,UPDATE,DELETE')"),
                {"table": "platform." + table},
            ).scalar_one()
