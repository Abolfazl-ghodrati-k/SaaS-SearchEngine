from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup_fixture
from test_lexical_registry import field, headers
from test_lexical_registry_activation import activate, activation
from test_lexical_registry_persistence import changed_fields, publication, publish

from search_platform.configuration.lexical_registry_compatibility import compare
from search_platform.contracts.lexical_registry import NormalizedLexicalRegistry

setup = setup_fixture


def analysis(analysis_id="analysis-1", baseline_revision=None, **extra):
    value = {"analysis_id": analysis_id, "baseline_revision": baseline_revision}
    value.update(extra)
    return value


def analyze(
    fixture,
    value=None,
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
):
    body = analysis() if value is None else value
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/activation-intents/"
        f"{activation_id}/compatibility-analyses",
        json=body,
        headers={**headers(fixture, index), "Idempotency-Key": body["analysis_id"]},
    )


def read_analysis(
    fixture,
    analysis_id="analysis-1",
    index=0,
    registry_id="catalog-default",
    activation_id="activation-1",
):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/activation-intents/"
        f"{activation_id}/compatibility-analyses/{analysis_id}",
        headers=headers(fixture, index),
    )


def publish_and_activate(fixture, revision=1, index=0):
    assert publish(fixture, index=index).status_code == 201
    if revision == 2:
        assert (
            publish(
                fixture,
                publication(
                    2,
                    1,
                    publication_id="publication-2",
                    fields=changed_fields(2),
                ),
                index=index,
            ).status_code
            == 201
        )
    assert activate(fixture, activation(revision=revision), index=index).status_code == 201


def test_explicit_null_baseline_creates_durable_initial_analysis(setup):
    publish_and_activate(setup)
    target = (
        setup["client"]
        .get("/v1/lexical-registries/catalog-default/revisions/1", headers=headers(setup))
        .json()
    )
    response = analyze(setup)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["duplicate"] is False
    assert result["classification"] == "initial_configuration"
    assert result["algorithm_version"] == "1.0"
    assert result["baseline_revision"] is None
    assert result["baseline_semantic_digest"] is None
    assert result["target_revision"] == 1
    assert result["target_semantic_digest"] == target["semantic_digest"]
    assert result["principal_id"]
    assert result["source_id"] == "source"
    assert result["request_id"]
    assert result["created_at"]
    assert result["differences"]
    order = [
        (value["dimension"], value["subject"], value["attribute"])
        for value in result["differences"]
    ]
    assert order == sorted(order)
    recovered = read_analysis(setup)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}


def test_same_revision_is_no_change_with_empty_evidence(setup):
    publish_and_activate(setup)
    result = analyze(setup, analysis(baseline_revision=1))
    assert result.status_code == 201
    assert result.json()["classification"] == "no_change"
    assert result.json()["differences"] == []
    assert result.json()["baseline_semantic_digest"] == result.json()["target_semantic_digest"]


def test_weight_only_change_is_query_compatible(setup):
    publish_and_activate(setup, revision=2)
    result = analyze(setup, analysis(baseline_revision=1))
    assert result.status_code == 201, result.text
    assert result.json()["classification"] == "query_compatible"
    assert result.json()["differences"] == [
        {
            "dimension": "field",
            "subject": "title",
            "attribute": "weight",
            "baseline": 1.0,
            "target": 2.0,
            "impact": "query_time",
        }
    ]


def test_field_contract_change_requires_rebuild(setup):
    assert publish(setup).status_code == 201
    second = publication(
        2,
        1,
        publication_id="publication-2",
        fields=[
            field(),
            field(
                name="identifier",
                path="item_id",
                type="keyword",
                searchable=False,
                weight=None,
                filterable=True,
            ),
        ],
    )
    assert publish(setup, second).status_code == 201
    assert activate(setup, activation(revision=2)).status_code == 201
    result = analyze(setup, analysis(baseline_revision=1)).json()
    assert result["classification"] == "rebuild_required"
    assert result["differences"] == [
        {
            "dimension": "field",
            "subject": "identifier",
            "attribute": "membership",
            "baseline": None,
            "target": "present",
            "impact": "index_contract",
        }
    ]


def test_policy_is_pure_deterministic_and_precedence_is_stable(setup):
    assert publish(setup).status_code == 201
    first = (
        setup["client"]
        .get("/v1/lexical-registries/catalog-default/revisions/1", headers=headers(setup))
        .json()["normalized_configuration"]
    )
    baseline = NormalizedLexicalRegistry.model_validate(first)
    target = baseline.model_copy(
        update={
            "surface": "future-surface",
            "fields": [baseline.fields[0].model_copy(update={"weight": 2.0})],
        }
    )
    first_result = compare(baseline, target)
    second_result = compare(baseline, target)
    assert first_result == second_result
    assert first_result[0] == "unsupported"
    assert [value.impact for value in first_result[1]] == ["query_time", "unsupported"]


def test_exact_retry_is_safe_and_semantic_identity_reuse_conflicts(setup):
    publish_and_activate(setup)
    first = analyze(setup, analysis(baseline_revision=None))
    retry = analyze(setup, analysis(baseline_revision=None))
    conflict = analyze(setup, analysis(baseline_revision=1))
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["created_at"] == first.json()["created_at"]
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    with setup["admin"].connect() as connection:
        count = connection.execute(
            text("""SELECT count(*) FROM platform.lexical_registry_compatibility_analysis
              WHERE tenant_id=:tenant"""),
            {"tenant": setup["tenants"][0]},
        ).scalar_one()
    assert count == 1


def test_target_is_derived_only_from_exact_activation_intent(setup):
    assert publish(setup).status_code == 201
    missing = analyze(setup)
    wrong_registry = analyze(setup, registry_id="other-registry")
    assert missing.status_code == wrong_registry.status_code == 404
    assert missing.json()["error"]["code"] == "ACTIVATION_INTENT_NOT_FOUND"
    with setup["admin"].connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM platform.lexical_registry_compatibility_analysis")
        ).scalar_one()
    assert count == 0


def test_missing_explicit_baseline_never_falls_back(setup):
    publish_and_activate(setup)
    response = analyze(setup, analysis(baseline_revision=2))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REGISTRY_REVISION_NOT_FOUND"
    assert read_analysis(setup).status_code == 404


def test_foreign_only_baseline_behaves_as_tenant_local_missing(setup):
    publish_and_activate(setup, revision=2)
    publish_and_activate(setup, index=1)
    response = analyze(setup, analysis(baseline_revision=2), index=1)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REGISTRY_REVISION_NOT_FOUND"


def test_revision_existing_only_in_another_registry_is_not_a_valid_baseline(setup):
    publish_and_activate(setup)
    assert (
        publish(
            setup,
            publication(registry_id="other-registry"),
            registry_id="other-registry",
        ).status_code
        == 201
    )
    assert (
        publish(
            setup,
            publication(
                2,
                1,
                publication_id="other-publication-2",
                registry_id="other-registry",
                fields=changed_fields(2),
            ),
            registry_id="other-registry",
        ).status_code
        == 201
    )
    response = analyze(setup, analysis(baseline_revision=2))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "REGISTRY_REVISION_NOT_FOUND"


def test_tenant_isolation_and_overlapping_analysis_identities(setup):
    publish_and_activate(setup)
    assert analyze(setup).status_code == 201
    assert read_analysis(setup, index=1).status_code == 404
    assert analyze(setup, index=1).status_code == 404

    publish_and_activate(setup, index=1)
    second = analyze(setup, index=1)
    assert second.status_code == 201
    assert second.json()["analysis_id"] == "analysis-1"
    assert second.json()["tenant_id"] == setup["tenants"][1]
    assert read_analysis(setup).json()["tenant_id"] == setup["tenants"][0]


def test_independently_identified_analyses_coexist(setup):
    publish_and_activate(setup)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda analysis_id: analyze(setup, analysis(analysis_id, 1)),
                ("analysis-a", "analysis-b"),
            )
        )
    assert [response.status_code for response in responses] == [201, 201]
    assert read_analysis(setup, "analysis-a").json()["classification"] == "no_change"
    assert read_analysis(setup, "analysis-b").json()["classification"] == "no_change"


def test_concurrent_identical_requests_create_one_analysis(setup):
    publish_and_activate(setup)
    value = analysis(baseline_revision=1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: analyze(setup, value), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert sorted(response.json()["duplicate"] for response in responses) == [False, True]
    assert responses[0].json()["created_at"] == responses[1].json()["created_at"]


def test_concurrent_conflicting_requests_leave_one_meaning(setup):
    publish_and_activate(setup)
    values = [analysis("shared-analysis", None), analysis("shared-analysis", 1)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: analyze(setup, value), values))
    assert sorted(response.status_code for response in responses) == [201, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    winner = read_analysis(setup, "shared-analysis").json()
    assert winner["classification"] in ("initial_configuration", "no_change")


def test_forced_rls_least_privilege_and_database_integrity(setup):
    publish_and_activate(setup, index=1)
    assert analyze(setup, index=1).status_code == 201
    foreign_tenant = setup["tenants"][1]
    with setup["admin"].connect() as connection:
        foreign_digest = connection.execute(
            text("""SELECT target_semantic_digest
              FROM platform.lexical_registry_compatibility_analysis
              WHERE tenant_id=:tenant AND analysis_id='analysis-1'"""),
            {"tenant": foreign_tenant},
        ).scalar_one()
    with pytest.raises(DBAPIError):
        with setup["runtime"].begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": setup["tenants"][0]},
            )
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compatibility_analysis
                  (tenant_id,analysis_id,activation_id,registry_id,
                   baseline_revision,baseline_semantic_digest,
                   target_revision,target_semantic_digest,algorithm_version,
                   classification,differences,principal_id,source_id,request_id,created_at)
                  VALUES (:foreign,'foreign-insert','activation-1','catalog-default',
                    NULL,NULL,1,:digest,'1.0','initial_configuration','[]',
                    'p','s','r',clock_timestamp())"""),
                {"foreign": foreign_tenant, "digest": foreign_digest},
            )
    with pytest.raises(DBAPIError):
        with setup["runtime"].begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": setup["tenants"][0]},
            )
            connection.execute(
                text("""UPDATE platform.lexical_registry_compatibility_analysis
                  SET classification='no_change' WHERE tenant_id=:foreign"""),
                {"foreign": setup["tenants"][1]},
            )
    with setup["admin"].connect() as connection:
        security = connection.execute(
            text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class c
              JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='platform'
                AND c.relname='lexical_registry_compatibility_analysis'""")
        ).one()
        grants = (
            connection.execute(
                text("""SELECT privilege_type FROM information_schema.role_table_grants
                  WHERE table_schema='platform'
                    AND table_name='lexical_registry_compatibility_analysis'
                    AND grantee='search_app' ORDER BY privilege_type""")
            )
            .scalars()
            .all()
        )
        roles = connection.execute(
            text("""SELECT rolname,rolsuper,rolbypassrls FROM pg_roles
              WHERE rolname IN ('search_app','search_worker') ORDER BY rolname""")
        ).all()
        columns = (
            connection.execute(
                text("""SELECT column_name FROM information_schema.columns
                  WHERE table_schema='platform'
                    AND table_name='lexical_registry_compatibility_analysis'""")
            )
            .scalars()
            .all()
        )
    assert security == (True, True)
    assert grants == ["INSERT", "SELECT"]
    assert [role.rolname for role in roles] == ["search_app", "search_worker"]
    assert all(not role.rolsuper and not role.rolbypassrls for role in roles)
    assert not {"token", "credential", "authorization", "bearer"}.intersection(columns)


def test_database_foreign_keys_reject_analysis_detached_from_intent_target(setup):
    publish_and_activate(setup)
    with setup["admin"].connect() as connection:
        digest = connection.execute(
            text("""SELECT semantic_digest FROM platform.lexical_registry_revision
              WHERE tenant_id=:tenant AND registry_id='catalog-default' AND revision=1"""),
            {"tenant": setup["tenants"][0]},
        ).scalar_one()
    with pytest.raises(DBAPIError):
        with setup["admin"].begin() as connection:
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compatibility_analysis
                  (tenant_id,analysis_id,activation_id,registry_id,
                   baseline_revision,baseline_semantic_digest,
                   target_revision,target_semantic_digest,algorithm_version,
                   classification,differences,principal_id,source_id,request_id,created_at)
                  VALUES (:tenant,'detached','activation-1','catalog-default',
                    NULL,NULL,2,:digest,'1.0','no_change','[]','p','s','r',clock_timestamp())"""),
                {"tenant": setup["tenants"][0], "digest": digest},
            )


def test_analysis_has_no_generation_routing_index_or_search_side_effect(setup):
    publish_and_activate(setup)
    tenant = setup["tenants"][0]
    with setup["admin"].connect() as connection:
        before = connection.execute(
            text("""SELECT
              (SELECT revision FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
              (SELECT state FROM platform.lexical_registry_activation_intent
                WHERE tenant_id=:tenant AND activation_id='activation-1'),
              (SELECT updated_at FROM platform.lexical_registry_activation_intent
                WHERE tenant_id=:tenant AND activation_id='activation-1'),
              (SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.generation_transition WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.generation_activation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_progress WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_transition WHERE tenant_id=:tenant),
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
    assert analyze(setup).status_code == 201
    with setup["admin"].connect() as connection:
        after = connection.execute(
            text("""SELECT
              (SELECT revision FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
              (SELECT state FROM platform.lexical_registry_activation_intent
                WHERE tenant_id=:tenant AND activation_id='activation-1'),
              (SELECT updated_at FROM platform.lexical_registry_activation_intent
                WHERE tenant_id=:tenant AND activation_id='activation-1'),
              (SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.generation_transition WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.generation_activation WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_work WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_progress WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.visibility_transition WHERE tenant_id=:tenant),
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
    assert before == after
    assert before[0:2] == (1, "requested")
    assert all(value == 0 for value in before[3:])
    assert indices_before == indices_after
    assert search_before.status_code == search_after.status_code
    assert search_before.json() == search_after.json()


def test_closed_required_nullable_contract_authentication_and_key_binding(setup):
    publish_and_activate(setup)
    path = (
        "/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
        "compatibility-analyses"
    )
    assert (
        setup["client"]
        .post(path, json={"analysis_id": "missing"}, headers=headers(setup))
        .status_code
        == 400
    )
    assert analyze(setup, analysis(tenant_id=setup["tenants"][1])).status_code == 400
    assert setup["client"].post(path, json=analysis()).status_code == 401
    mismatch = setup["client"].post(
        path,
        json=analysis(),
        headers={**headers(setup), "Idempotency-Key": "different"},
    )
    assert mismatch.status_code == 400


def test_openapi_exposes_closed_compatibility_create_and_read_contract(setup):
    schema = setup["client"].get("/openapi.json").json()
    base = (
        "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
        "compatibility-analyses"
    )
    create = schema["paths"][base]["post"]
    read = schema["paths"][base + "/{analysis_id}"]["get"]
    assert {"200", "201", "400", "401", "404", "409"}.issubset(create["responses"])
    assert {"200", "400", "401", "404"}.issubset(read["responses"])
    components = schema["components"]["schemas"]
    request = components["LexicalRegistryCompatibilityRequest"]
    assert request["additionalProperties"] is False
    assert set(request["required"]) == {"analysis_id", "baseline_revision"}
    assert {
        branch.get("type") for branch in request["properties"]["baseline_revision"]["anyOf"]
    } == {
        "integer",
        "null",
    }
    assert not {
        "tenant_id",
        "target_revision",
        "target_semantic_digest",
        "baseline_semantic_digest",
        "classification",
        "differences",
    }.intersection(request["properties"])
    response = components["LexicalRegistryCompatibilityResponse"]
    assert response["additionalProperties"] is False
    assert {
        "baseline_semantic_digest",
        "target_semantic_digest",
        "algorithm_version",
        "classification",
        "differences",
    }.issubset(response["properties"])
