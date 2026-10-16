"""Readiness hints must retain tenant isolation, work and expired-lease recovery."""

from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import text
from test_acceptance import setup as setup
from test_indexing import generation, materialize, take
from test_indexing import indexing as indexing
from test_projection import projection as projection

from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create, seed
from search_platform.indexing.scheduling import runnable
from search_platform.indexing.store import process
from search_platform.indexing.visibility import claim as visibility_claim
from search_platform.indexing.visibility import process as visibility_process


def test_idle_and_legacy_generation_readiness_is_tenant_scoped(indexing):
    f = indexing
    tenant, foreign = f["tenants"]
    assert not runnable(f["worker"], tenant)
    identifier = create(f["admin"], foreign)
    assert runnable(f["worker"], foreign)
    assert not runnable(f["worker"], tenant)
    prepare(f["worker"], f["adapter"], foreign, identifier)
    seed(f["worker"], foreign, identifier)
    assert not runnable(f["worker"], foreign)


def test_index_visibility_and_expired_lease_remain_runnable(indexing):
    f = indexing
    tenant = f["tenants"][0]
    materialize(f)
    identifier = generation(f)
    assert runnable(f["worker"], tenant)
    with f["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET state='retry_wait',
              next_attempt_at=clock_timestamp()+interval '1 hour' WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    assert not runnable(f["worker"], tenant)
    with f["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    assert runnable(f["worker"], tenant)
    work = take(f)
    assert not runnable(f["worker"], tenant)
    with f["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.index_work SET lease_until=clock_timestamp()-interval '1 second'
            WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    assert runnable(f["worker"], tenant)
    work = take(f)
    assert process(f["worker"], f["adapter"], work)
    assert runnable(f["worker"], tenant)
    f["adapter"].refresh(index_name(identifier))
    visibility = visibility_claim(f["worker"], tenant, "visibility")
    assert visibility is not None
    assert not runnable(f["worker"], tenant)
    with f["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.visibility_work
              SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant"""),
            {"tenant": tenant},
        )
    assert runnable(f["worker"], tenant)
    visibility = visibility_claim(f["worker"], tenant, "visibility-recovered")
    assert visibility is not None
    assert visibility_process(f["worker"], f["adapter"], visibility)
    assert not runnable(f["worker"], tenant)
