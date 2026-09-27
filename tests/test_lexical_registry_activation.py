from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup_fixture
from test_lexical_registry import headers
from test_lexical_registry_persistence import (
    changed_fields,
    publication,
    publish,
    read_head,
)

setup = setup_fixture


def activation(activation_id="activation-1", revision=1, **extra):
    value = {"activation_id": activation_id, "registry_revision": revision}
    value.update(extra)
    return value


def activate(fixture, value=None, index=0, registry_id="catalog-default"):
    body = activation() if value is None else value
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/activation-intents",
        json=body,
        headers={**headers(fixture, index), "Idempotency-Key": body["activation_id"]},
    )


def read_intent(fixture, activation_id="activation-1", index=0, registry_id="catalog-default"):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}",
        headers=headers(fixture, index),
    )


def publish_two(fixture):
    assert publish(fixture).status_code == 201
    assert (
        publish(
            fixture,
            publication(2, 1, publication_id="publication-2", fields=changed_fields(2)),
        ).status_code
        == 201
    )


def test_create_and_publicly_recover_audited_activation_intent(setup):
    published = publish(setup)
    assert published.status_code == 201
    response = activate(setup)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["duplicate"] is False
    assert result["state"] == "requested"
    assert result["registry_revision"] == 1
    assert result["principal_id"]
    assert result["source_id"] == "source"
    assert result["request_id"]
    assert result["created_at"] == result["updated_at"]
    recovered = read_intent(setup)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}
    with setup["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT activation_id,registry_id,registry_revision,state,
              principal_id,source_id,request_id,created_at,updated_at
              FROM platform.lexical_registry_activation_intent
              WHERE tenant_id=:tenant"""),
            {"tenant": setup["tenants"][0]},
        ).one()
        columns = (
            connection.execute(
                text("""SELECT column_name FROM information_schema.columns
              WHERE table_schema='platform'
                AND table_name='lexical_registry_activation_intent'""")
            )
            .scalars()
            .all()
        )
    assert row.activation_id == "activation-1" and row.registry_revision == 1
    assert not {"token", "credential", "authorization", "bearer"}.intersection(columns)


def test_exact_retry_returns_one_logical_intent(setup):
    assert publish(setup).status_code == 201
    first = activate(setup)
    retry = activate(setup)
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["created_at"] == first.json()["created_at"]
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT count(*) FROM platform.lexical_registry_activation_intent
              WHERE tenant_id=:tenant"""),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 1
        )


def test_reusing_activation_identity_with_different_target_conflicts(setup):
    publish_two(setup)
    assert activate(setup, activation(revision=1)).status_code == 201
    conflict = activate(setup, activation(revision=2))
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert read_intent(setup).json()["registry_revision"] == 1


@pytest.mark.parametrize("revision", [2, 99])
def test_missing_exact_revision_is_rejected_without_fallback_or_partial_state(setup, revision):
    assert publish(setup).status_code == 201
    response = activate(setup, activation(revision=revision))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REGISTRY_REVISION_NOT_FOUND"
    assert read_head(setup).json()["revision"] == 1
    assert read_intent(setup).status_code == 404


def test_foreign_revision_and_intent_are_nondisclosing_while_ids_overlap(setup):
    assert publish(setup).status_code == 201
    assert activate(setup).status_code == 201
    assert activate(setup, index=1).status_code == 404
    assert read_intent(setup, index=1).status_code == 404

    assert publish(setup, index=1).status_code == 201
    second = activate(setup, index=1)
    assert second.status_code == 201
    assert second.json()["activation_id"] == "activation-1"
    assert second.json()["tenant_id"] == setup["tenants"][1]
    assert read_intent(setup).json()["tenant_id"] == setup["tenants"][0]


def test_concurrent_identical_requests_create_one_intent(setup):
    assert publish(setup).status_code == 201
    value = activation()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: activate(setup, value), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert sorted(response.json()["duplicate"] for response in responses) == [False, True]
    assert responses[0].json()["created_at"] == responses[1].json()["created_at"]


def test_concurrent_conflicting_identity_reuse_has_one_meaning(setup):
    publish_two(setup)
    values = [activation("shared-activation", 1), activation("shared-activation", 2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: activate(setup, value), values))
    assert sorted(response.status_code for response in responses) == [201, 409]
    assert (
        next(response for response in responses if response.status_code == 409).json()["error"][
            "code"
        ]
        == "IDEMPOTENCY_CONFLICT"
    )
    winner = read_intent(setup, "shared-activation").json()["registry_revision"]
    assert winner in (1, 2)


def test_independent_intents_for_same_revision_coexist(setup):
    assert publish(setup).status_code == 201
    assert activate(setup, activation("activation-a")).status_code == 201
    assert activate(setup, activation("activation-b")).status_code == 201
    assert read_intent(setup, "activation-a").json()["state"] == "requested"
    assert read_intent(setup, "activation-b").json()["state"] == "requested"


def test_forced_rls_least_privilege_and_foreign_mutation_denial(setup):
    assert publish(setup, index=1).status_code == 201
    assert activate(setup, index=1).status_code == 201
    with pytest.raises(DBAPIError):
        with setup["runtime"].begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": setup["tenants"][0]},
            )
            connection.execute(
                text("""UPDATE platform.lexical_registry_activation_intent
                  SET state='requested' WHERE tenant_id=:foreign"""),
                {"foreign": setup["tenants"][1]},
            )
    with setup["admin"].connect() as connection:
        security = connection.execute(
            text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class c
              JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='platform'
                AND c.relname='lexical_registry_activation_intent'""")
        ).one()
        grants = (
            connection.execute(
                text("""SELECT privilege_type FROM information_schema.role_table_grants
              WHERE table_schema='platform'
                AND table_name='lexical_registry_activation_intent'
                AND grantee='search_app' ORDER BY privilege_type""")
            )
            .scalars()
            .all()
        )
        roles = connection.execute(
            text("""SELECT rolname,rolsuper,rolbypassrls FROM pg_roles
              WHERE rolname IN ('search_app','search_worker') ORDER BY rolname""")
        ).all()
    assert security == (True, True)
    assert grants == ["INSERT", "SELECT"]
    assert [role.rolname for role in roles] == ["search_app", "search_worker"]
    assert all(not role.rolsuper and not role.rolbypassrls for role in roles)


def test_database_foreign_key_rejects_detached_target(setup):
    with pytest.raises(DBAPIError):
        with setup["admin"].begin() as connection:
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_activation_intent
                  (tenant_id,activation_id,registry_id,registry_revision,state,
                   principal_id,source_id,request_id,created_at,updated_at)
                  VALUES (:tenant,'detached','missing',1,'requested','p','s','r',
                    clock_timestamp(),clock_timestamp())"""),
                {"tenant": setup["tenants"][0]},
            )


def test_activation_request_has_no_registry_generation_engine_routing_or_search_side_effect(setup):
    assert publish(setup).status_code == 201
    tenant = setup["tenants"][0]
    with setup["admin"].connect() as connection:
        database_before = connection.execute(
            text("""SELECT
              (SELECT revision FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant)"""),
            {"tenant": tenant},
        ).one()
    indices_before = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_before = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert activate(setup).status_code == 201
    with setup["admin"].connect() as connection:
        database_after = connection.execute(
            text("""SELECT
              (SELECT revision FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant)"""),
            {"tenant": tenant},
        ).one()
    indices_after = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_after = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert database_after == database_before == (1, 0, 0, 0)
    assert indices_after == indices_before
    assert search_after.status_code == search_before.status_code
    assert search_after.json() == search_before.json()


def test_closed_request_authentication_and_tenant_override(setup):
    assert publish(setup).status_code == 201
    assert activate(setup, activation(tenant_id=setup["tenants"][1])).status_code == 400
    assert (
        setup["client"]
        .post("/v1/lexical-registries/catalog-default/activation-intents", json=activation())
        .status_code
        == 401
    )


def test_openapi_exposes_closed_activation_create_and_read_contract(setup):
    schema = setup["client"].get("/openapi.json").json()
    paths = schema["paths"]
    create = paths["/v1/lexical-registries/{registry_id}/activation-intents"]["post"]
    read = paths["/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}"]["get"]
    assert "201" in create["responses"] and "200" in create["responses"]
    assert "409" in create["responses"] and "404" in create["responses"]
    assert "200" in read["responses"] and "404" in read["responses"]
    components = schema["components"]["schemas"]
    request = components["LexicalRegistryActivationRequest"]
    assert request["additionalProperties"] is False
    assert set(request["required"]) == {"activation_id", "registry_revision"}
    assert "tenant_id" not in request["properties"]
    response = components["LexicalRegistryActivationIntentResponse"]
    assert response["additionalProperties"] is False
    assert {"activation_id", "registry_id", "registry_revision", "state"}.issubset(
        response["properties"]
    )
