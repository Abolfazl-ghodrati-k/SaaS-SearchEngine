import multiprocessing
import os

import jwt
import pytest
from generation_test_support import activate_legacy_fixture as activate
from generation_test_support import prepare_legacy_fixture as prepare
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body as item_body
from test_acceptance import post
from test_acceptance import setup as setup_fixture
from test_indexing import indexing as indexing_fixture
from test_projection import projection as projection_fixture
from test_projection import started_processes

from search_platform.configuration.settings import Settings
from search_platform.contracts.publication import PublicationRequest
from search_platform.indexing.document import index_name
from search_platform.indexing.generations import create, seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import claim as claim_visibility
from search_platform.indexing.visibility import process as process_visibility
from search_platform.infrastructure.database import build_engine
from search_platform.projection.store import claim_work, complete_work, read_snapshot
from search_platform.publication.service import publish
from search_platform.tenancy.authentication import verify_bearer

indexing = indexing_fixture
projection = projection_fixture
setup = setup_fixture


def publication_body(items, **changes):
    value = {
        "schema_version": "1.0",
        "publication_id": "publication-1",
        "authority_generation": 1,
        "scope_epoch": 1,
        "scope": {"scope_id": "items", "item_ids": items},
    }
    value.update(changes)
    return value


def stage(fixture, tenant_index, items):
    for item, title in items:
        response = post(
            fixture,
            item_body(
                event_id=f"stage-{item}",
                entity={"type": "item", "id": item},
                payload={"title": title},
            ),
            token=fixture["tokens"][tenant_index],
        )
        assert response.status_code == 202, response.text


def publication(fixture, tenant_index, items, value=None, token=None):
    return fixture["client"].post(
        "/v1/publications",
        json=value or publication_body(items),
        headers={"Authorization": f"Bearer {token or fixture['tokens'][tenant_index]}"},
    )


def project_all(fixture, tenant, worker="publication-projection"):
    while work := claim_work(fixture["worker"], tenant, worker):
        complete_work(fixture["worker"], work, read_snapshot(fixture["worker"], work))


def index_and_show(fixture, tenant, generation):
    while work := claim_index(fixture["worker"], tenant, "publication-indexer"):
        assert process_index(fixture["worker"], fixture["adapter"], work)
    fixture["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    while work := claim_visibility(fixture["worker"], tenant, "publication-visibility"):
        assert process_visibility(fixture["worker"], fixture["adapter"], work)


def search(fixture, tenant_index, query):
    return fixture["client"].get(
        "/v1/search",
        params={"q": query},
        headers={"Authorization": f"Bearer {fixture['tokens'][tenant_index]}"},
    )


def test_publication_visibility_pipeline_and_stale_document(indexing):
    tenant = indexing["tenants"][0]
    stage(indexing, 0, [("publish-item", "Publication catalog")])
    project_all(indexing, tenant)
    generation = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    seed(indexing["worker"], tenant, generation)
    index_and_show(indexing, tenant, generation)
    activate(indexing["admin"], tenant, generation)
    assert search(indexing, 0, "publication").json() == {"items": []}

    accepted = publication(indexing, 0, ["publish-item"])
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["items"][0]["head_revision"] == 2
    # Canonical is active, but only stale revision 1 is visible in OpenSearch.
    assert search(indexing, 0, "publication").json() == {"items": []}
    project_all(indexing, tenant)
    assert search(indexing, 0, "publication").json() == {"items": []}
    while work := claim_index(indexing["worker"], tenant, "publication-indexer"):
        assert process_index(indexing["worker"], indexing["adapter"], work)
    assert search(indexing, 0, "publication").json() == {"items": []}
    indexing["adapter"].request("POST", f"/{index_name(generation)}/_refresh").raise_for_status()
    visibility = claim_visibility(indexing["worker"], tenant, "publication-visible")
    assert visibility is not None and process_visibility(
        indexing["worker"], indexing["adapter"], visibility
    )
    assert search(indexing, 0, "publication").json() == {
        "items": [{"item_id": "publish-item", "title": "Publication catalog"}]
    }


def test_atomic_multi_item_publication_and_exact_retry(indexing):
    tenant = indexing["tenants"][0]
    stage(indexing, 0, [("item-a", "Alpha"), ("item-b", "Beta")])
    first = publication(indexing, 0, ["item-b", "item-a"])
    assert first.status_code == 202, first.text
    retry = publication(indexing, 0, ["item-a", "item-b"])
    assert retry.status_code == 200
    assert retry.json() == {**first.json(), "duplicate": True}
    with indexing["admin"].connect() as connection:
        items = connection.execute(
            text(
                "SELECT item_id,lifecycle,head_revision FROM platform.canonical_item "
                "WHERE tenant_id=:tenant ORDER BY item_id"
            ),
            {"tenant": tenant},
        ).all()
        assert items == [("item-a", "active", 2), ("item-b", "active", 2)]
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.publication WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.publication_item WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == 2
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.publication_journal WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant "
                    "AND publication_id IS NOT NULL"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == 2
        )


def test_publication_batches_preserve_atomicity_and_all_outbox_records(indexing):
    tenant = indexing["tenants"][0]
    identifiers = [f"batch-{i:03d}" for i in range(105)]
    stage(indexing, 0, [(identifier, "Batch publication") for identifier in identifiers])
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])
    request = PublicationRequest.model_validate(publication_body(identifiers))

    def fail(stage_name, item_count):
        if stage_name == "item" and item_count == 101:
            raise RuntimeError("second publication batch crash")

    with pytest.raises(RuntimeError, match="second publication batch crash"):
        publish(indexing["runtime"], claims, request, "batch-rollback", checkpoint=fail)
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant AND lifecycle='active'"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant AND publication_id IS NOT NULL"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == 0
        )

    statements = []

    def capture(connection, cursor, statement, parameters, context, many):
        statements.append(statement)

    event.listen(indexing["runtime"], "before_cursor_execute", capture)
    try:
        result = publish(indexing["runtime"], claims, request, "batch-success")
    finally:
        event.remove(indexing["runtime"], "before_cursor_execute", capture)
    assert [item.item_id for item in result.items] == identifiers
    assert all(item.head_revision == 2 and item.domain_revision == 1 for item in result.items)
    assert sum("platform.lock_staged_item(" in sql for sql in statements) == 2
    assert sum("platform.activate_staged_item(" in sql for sql in statements) == 2
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text(
                "SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant AND publication_id=:publication"
            ),
            {"tenant": tenant, "publication": request.publication_id},
        ).scalar_one() == len(identifiers)
    replay = publication(indexing, 0, identifiers)
    assert replay.status_code == 200, replay.text
    assert replay.json()["duplicate"] is True
    assert replay.json()["items"] == result.model_dump(mode="json")["items"]


def test_publication_rollback_has_no_partial_state(indexing):
    tenant = indexing["tenants"][0]
    stage(indexing, 0, [("item-a", "Alpha"), ("item-b", "Beta")])
    claims = verify_bearer(f"Bearer {indexing['tokens'][0]}", indexing["settings"])

    def fail(stage_name, item_count):
        if stage_name == "item" and item_count == 1:
            raise RuntimeError("publication crash")

    with pytest.raises(RuntimeError, match="publication crash"):
        publish(
            indexing["runtime"],
            claims,
            PublicationRequest.model_validate(publication_body(["item-a", "item-b"])),
            "rollback",
            checkpoint=fail,
        )
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:tenant "
                    "AND (lifecycle<>'unpublished' OR head_revision<>1)"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == 0
        )
        for table in ("publication", "publication_item", "publication_journal"):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                ).scalar_one()
                == 0
            )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant "
                    "AND publication_id IS NOT NULL"
                ),
                {"tenant": tenant},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"authority_generation": 2}, "AUTHORIZATION_FAILED"),
        ({"scope_epoch": 2}, "SCOPE_FENCE_CONFLICT"),
    ],
)
def test_publication_fences(indexing, changes, code):
    stage(indexing, 0, [("fenced", "Fenced")])
    response = publication(indexing, 0, ["fenced"], publication_body(["fenced"], **changes))
    assert response.status_code in (403, 409)
    assert response.json()["error"]["code"] == code
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT lifecycle FROM platform.canonical_item WHERE tenant_id=:tenant"),
                {"tenant": indexing["tenants"][0]},
            ).scalar_one()
            == "unpublished"
        )


def test_publication_authentication_and_tenant_boundaries(indexing):
    stage(indexing, 0, [("tenant-a", "Tenant A")])
    stage(indexing, 1, [("tenant-b", "Tenant B")])
    cross = publication(indexing, 0, ["tenant-b"])
    assert cross.status_code == 409
    assert cross.json()["error"]["code"] == "PUBLICATION_STATE_CONFLICT"
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": indexing["tenants"][0]},
        )
    assert publication(indexing, 0, ["tenant-a"]).status_code == 401
    data = jwt.decode(indexing["tokens"][1], options={"verify_signature": False})
    data["sub"] = "wrong-principal"
    forged_principal = jwt.encode(
        data, indexing["settings"].auth_signing_key.get_secret_value(), algorithm="HS256"
    )
    assert publication(indexing, 1, ["tenant-b"], token=forged_principal).status_code == 401


def publish_then_exit(database_url, token, publication_data):
    settings = Settings(database_url=SecretStr(database_url))
    engine = build_engine(settings)
    claims = verify_bearer(f"Bearer {token}", settings)
    publish(
        engine,
        claims,
        PublicationRequest.model_validate(publication_data),
        "crash-after-commit",
    )
    os._exit(31)


def test_process_exit_after_commit_recovers_through_workers(indexing):
    tenant = indexing["tenants"][0]
    stage(indexing, 0, [("recover", "Recovery catalog")])
    generation = create(indexing["admin"], tenant)
    prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    seed(indexing["worker"], tenant, generation)
    child = multiprocessing.get_context("spawn").Process(
        target=publish_then_exit,
        args=(
            os.environ["DATABASE_URL"],
            indexing["tokens"][0],
            publication_body(["recover"]),
        ),
    )
    with started_processes([child]):
        child.join(30)
        assert child.exitcode == 31
    project_all(indexing, tenant, "recovery-worker")
    index_and_show(indexing, tenant, generation)
    activate(indexing["admin"], tenant, generation)
    assert search(indexing, 0, "recovery").json()["items"][0]["item_id"] == "recover"


def test_publication_rls_and_conflicting_retry(indexing):
    stage(indexing, 0, [("rls", "RLS")])
    assert publication(indexing, 0, ["rls"]).status_code == 202
    conflict = publication(
        indexing,
        0,
        ["rls"],
        publication_body(["rls"], authority_generation=2),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    with pytest.raises(DBAPIError):
        with indexing["runtime"].begin() as connection:
            connection.execute(text("DELETE FROM platform.publication"))
