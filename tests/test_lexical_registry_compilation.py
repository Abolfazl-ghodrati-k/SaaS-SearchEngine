import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup_fixture
from test_lexical_registry import field, headers
from test_lexical_registry_activation import activate
from test_lexical_registry_compatibility import analysis, analyze
from test_lexical_registry_persistence import changed_fields, publication, publish, read_revision

from search_platform.configuration.lexical_registry_compilation import (
    SUPPORTED_FIELD_PROPERTIES,
    SUPPORTED_PAGINATION_PROPERTIES,
    SUPPORTED_REGISTRY_PROPERTIES,
    canonical_artifact,
    compile_registry,
    compiled_digest,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    LexicalFieldPreview,
    NormalizedLexicalRegistry,
    PaginationPolicy,
)

setup = setup_fixture


def compilation(compilation_id="compilation-1", **extra):
    value = {"compilation_id": compilation_id, "compiler_version": "1.0"}
    value.update(extra)
    return value


def compile_revision(
    fixture,
    value=None,
    revision=1,
    index=0,
    registry_id="catalog-default",
):
    body = compilation() if value is None else value
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/revisions/{revision}/compilations",
        json=body,
        headers={**headers(fixture, index), "Idempotency-Key": body["compilation_id"]},
    )


def read_compilation(
    fixture,
    compilation_id="compilation-1",
    revision=1,
    index=0,
    registry_id="catalog-default",
):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/revisions/{revision}/compilations/{compilation_id}",
        headers=headers(fixture, index),
    )


def publish_two(fixture, index=0):
    assert publish(fixture, index=index).status_code == 201
    assert (
        publish(
            fixture,
            publication(2, 1, publication_id="publication-2", fields=changed_fields(2)),
            index=index,
        ).status_code
        == 201
    )


def test_compile_rich_registry_into_typed_durable_contract_and_recover(setup):
    value = publication(
        fields=[
            field(weight=2),
            field(
                name="identifier",
                path="item_id",
                type="keyword",
                searchable=True,
                weight=0.5,
                filterable=True,
                facetable=True,
                facet_bucket_limit=25,
                sortable=True,
            ),
        ],
        pagination={"mode": "cursor", "default_size": 10, "maximum_size": 50},
    )
    published = publish(setup, value)
    assert published.status_code == 201
    response = compile_revision(setup)
    assert response.status_code == 201, response.text
    result = response.json()
    artifact = result["compiled_artifact"]
    assert result["duplicate"] is False
    assert result["compiler_version"] == "1.0"
    assert result["artifact_schema_version"] == artifact["artifact_schema_version"] == "1.0"
    assert result["registry_semantic_digest"] == published.json()["semantic_digest"]
    assert result["compiled_semantic_digest"].startswith("sha256:")
    assert [entry["name"] for entry in artifact["registry_fields"]] == ["identifier", "title"]
    assert [entry["query_mode"] for entry in artifact["search_contract"]["fields"]] == [
        "term",
        "match",
    ]
    assert artifact["filter_contract"][0]["operators"] == ["equals", "in", "exists"]
    assert artifact["facet_contract"] == [
        {"name": "identifier", "path": "item_id", "bucket_limit": 25}
    ]
    assert artifact["sort_contract"]["deterministic_tie_break"] == "item_id:asc"
    assert artifact["pagination_contract"]["mechanism"] == "pit_search_after"
    assert artifact["index_contract"]["dynamic"] == "strict"
    assert artifact["index_contract"]["settings"]["analyzers"][0]["name"] == "catalog_text_v1"
    assert result["principal_id"] and result["source_id"] == "source"
    assert result["request_id"] and result["created_at"]
    recovered = read_compilation(setup)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}


def test_exact_retry_returns_original_and_conflicting_revision_reuse_is_rejected(setup):
    publish_two(setup)
    first = compile_revision(setup)
    retry = compile_revision(setup)
    conflict = compile_revision(setup, revision=2)
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["created_at"] == first.json()["created_at"]
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert read_compilation(setup).json()["registry_revision"] == 1


def test_missing_and_foreign_revisions_are_tenant_local_missing(setup):
    assert publish(setup).status_code == 201
    assert compile_revision(setup, revision=2).status_code == 404
    foreign = compile_revision(setup, index=1)
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "REGISTRY_REVISION_NOT_FOUND"
    assert read_compilation(setup, index=1).status_code == 404


def test_overlapping_tenant_artifact_identities_are_isolated(setup):
    assert publish(setup).status_code == 201
    first = compile_revision(setup)
    assert read_compilation(setup, index=1).status_code == 404
    assert publish(setup, index=1).status_code == 201
    second = compile_revision(setup, index=1)
    assert first.status_code == second.status_code == 201
    assert first.json()["compilation_id"] == second.json()["compilation_id"]
    assert first.json()["tenant_id"] == setup["tenants"][0]
    assert second.json()["tenant_id"] == setup["tenants"][1]
    assert read_compilation(setup).json()["tenant_id"] == setup["tenants"][0]
    assert read_compilation(setup, index=1).json()["tenant_id"] == setup["tenants"][1]


def test_compiler_is_canonical_and_revision_identity_is_not_compiled_semantics(setup):
    assert publish(setup).status_code == 201
    normalized = NormalizedLexicalRegistry.model_validate(
        read_revision(setup, 1).json()["normalized_configuration"]
    )
    another_identity = normalized.model_copy(
        update={"registry_id": "another-registry", "revision": 99}
    )
    first = compile_registry(normalized)
    second = compile_registry(normalized)
    third = compile_registry(another_identity)
    assert first == second == third
    assert canonical_artifact(first) == canonical_artifact(second) == canonical_artifact(third)
    assert compiled_digest(first) == compiled_digest(second) == compiled_digest(third)


def test_independent_artifact_ids_have_identical_compiled_semantics(setup):
    assert publish(setup).status_code == 201
    first = compile_revision(setup, compilation("compilation-a"))
    second = compile_revision(setup, compilation("compilation-b"))
    assert first.status_code == second.status_code == 201
    assert first.json()["compiled_semantic_digest"] == second.json()["compiled_semantic_digest"]
    assert first.json()["compiled_artifact"] == second.json()["compiled_artifact"]


def test_closed_policy_covers_every_normalized_property_and_rejects_unknown_schema(setup):
    assert SUPPORTED_REGISTRY_PROPERTIES == set(NormalizedLexicalRegistry.model_fields)
    assert SUPPORTED_FIELD_PROPERTIES == set(LexicalFieldPreview.model_fields)
    assert SUPPORTED_PAGINATION_PROPERTIES == set(PaginationPolicy.model_fields)
    assert publish(setup).status_code == 201
    normalized = NormalizedLexicalRegistry.model_validate(
        read_revision(setup, 1).json()["normalized_configuration"]
    )
    artifact = compile_registry(normalized)
    compiled_field = artifact.registry_fields[0]
    assert compiled_field.model_dump() == {
        "name": "title",
        "path": "title",
        "indexed_type": "text",
        "lexical_mode": "analyzed",
        "analyzer": "catalog_text_v1",
        "searchable": True,
        "boost": 1.0,
        "filterable": False,
        "filter_operators": [],
        "facetable": False,
        "facet_bucket_limit": None,
        "sortable": False,
        "sort_directions": [],
    }
    with pytest.raises(AcceptanceError) as error:
        compile_registry(normalized.model_copy(update={"schema_version": "future"}))
    assert error.value.error.code == "COMPILER_INPUT_UNSUPPORTED"


def test_concurrent_identical_requests_create_one_artifact(setup):
    assert publish(setup).status_code == 201
    value = compilation()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: compile_revision(setup, value), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert sorted(response.json()["duplicate"] for response in responses) == [False, True]
    assert responses[0].json()["compiled_artifact"] == responses[1].json()["compiled_artifact"]


def test_concurrent_conflicting_revision_reuse_has_one_meaning(setup):
    publish_two(setup)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(lambda revision: compile_revision(setup, revision=revision), (1, 2))
        )
    assert sorted(response.status_code for response in responses) == [201, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_compilation_is_independent_of_activation_and_compatibility_state(setup):
    assert publish(setup).status_code == 201
    before = compile_revision(setup, compilation("before-workflow"))
    assert before.status_code == 201
    assert activate(setup).status_code == 201
    assert analyze(setup, analysis("workflow-analysis", 1)).status_code == 201
    after = compile_revision(setup, compilation("after-workflow"))
    assert after.status_code == 201
    assert before.json()["compiled_semantic_digest"] == after.json()["compiled_semantic_digest"]
    assert before.json()["compiled_artifact"] == after.json()["compiled_artifact"]


def test_forced_rls_least_privilege_foreign_insert_and_audit_schema(setup):
    assert publish(setup, index=1).status_code == 201
    foreign = compile_revision(setup, index=1)
    assert foreign.status_code == 201
    with setup["admin"].connect() as connection:
        foreign_row = (
            connection.execute(
                text("""SELECT * FROM platform.lexical_registry_compilation
                  WHERE tenant_id=:tenant AND compilation_id='compilation-1'"""),
                {"tenant": setup["tenants"][1]},
            )
            .mappings()
            .one()
        )
    with pytest.raises(DBAPIError):
        with setup["runtime"].begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": setup["tenants"][0]},
            )
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compilation
                  (tenant_id,compilation_id,registry_id,registry_revision,
                   registry_semantic_digest,compiler_version,artifact_schema_version,
                   compiled_semantic_digest,compiled_artifact,
                   principal_id,source_id,request_id,created_at)
                  VALUES (:foreign,'foreign-insert',:registry,:revision,
                    :registry_digest,:compiler,:artifact_schema,
                    :compiled_digest,CAST(:artifact AS jsonb),
                    :principal,:source,:request,:created)"""),
                {
                    "foreign": foreign_row["tenant_id"],
                    "registry": foreign_row["registry_id"],
                    "revision": foreign_row["registry_revision"],
                    "registry_digest": foreign_row["registry_semantic_digest"],
                    "compiler": foreign_row["compiler_version"],
                    "artifact_schema": foreign_row["artifact_schema_version"],
                    "compiled_digest": foreign_row["compiled_semantic_digest"],
                    "artifact": json.dumps(foreign_row["compiled_artifact"], sort_keys=True),
                    "principal": foreign_row["principal_id"],
                    "source": foreign_row["source_id"],
                    "request": foreign_row["request_id"],
                    "created": foreign_row["created_at"],
                },
            )
    with setup["admin"].connect() as connection:
        security = connection.execute(
            text("""SELECT relrowsecurity,relforcerowsecurity FROM pg_class c
              JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='platform' AND c.relname='lexical_registry_compilation'""")
        ).one()
        grants = (
            connection.execute(
                text("""SELECT privilege_type FROM information_schema.role_table_grants
                  WHERE table_schema='platform' AND table_name='lexical_registry_compilation'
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
                  WHERE table_schema='platform' AND table_name='lexical_registry_compilation'""")
            )
            .scalars()
            .all()
        )
    assert security == (True, True)
    assert grants == ["INSERT", "SELECT"]
    assert [role.rolname for role in roles] == ["search_app", "search_worker"]
    assert all(not role.rolsuper and not role.rolbypassrls for role in roles)
    assert not {"token", "credential", "authorization", "bearer"}.intersection(columns)


def test_database_fk_rejects_artifact_detached_from_registry_digest(setup):
    assert publish(setup).status_code == 201
    with pytest.raises(DBAPIError):
        with setup["admin"].begin() as connection:
            connection.execute(
                text("""INSERT INTO platform.lexical_registry_compilation
                  (tenant_id,compilation_id,registry_id,registry_revision,
                   registry_semantic_digest,compiler_version,artifact_schema_version,
                   compiled_semantic_digest,compiled_artifact,
                   principal_id,source_id,request_id,created_at)
                  VALUES (:tenant,'detached','catalog-default',1,
                    :digest,'1.0','1.0',:digest,
                    '{"artifact_schema_version":"1.0", "registry_schema_version":"1.0",
                      "surface":"catalog"}','p','s','r',clock_timestamp())"""),
                {"tenant": setup["tenants"][0], "digest": "sha256:" + "0" * 64},
            )


def test_compilation_has_no_generation_workflow_or_search_side_effect(setup):
    assert publish(setup).status_code == 201
    tenant = setup["tenants"][0]
    inventory_sql = text("""SELECT
      (SELECT revision FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
      (SELECT published_at FROM platform.lexical_registry_head WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.lexical_registry_activation_intent WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.lexical_registry_compatibility_analysis WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_transition WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_rebuild WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_rebuild_item WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_catchup WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_validation WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.generation_activation WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.index_work WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.visibility_work WHERE tenant_id=:tenant),
      (SELECT count(*) FROM platform.outbox WHERE tenant_id=:tenant)""")
    with setup["admin"].connect() as connection:
        before = connection.execute(inventory_sql, {"tenant": tenant}).one()
    indices_before = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_before = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert compile_revision(setup).status_code == 201
    with setup["admin"].connect() as connection:
        after = connection.execute(inventory_sql, {"tenant": tenant}).one()
    indices_after = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_after = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert before == after
    assert before[0] == 1 and all(value == 0 for value in before[2:])
    assert indices_before == indices_after
    assert search_before.status_code == search_after.status_code
    assert search_before.json() == search_after.json()


def test_closed_request_authentication_tenant_override_and_key_binding(setup):
    assert publish(setup).status_code == 201
    assert compile_revision(setup, compilation(tenant_id=setup["tenants"][1])).status_code == 400
    path = "/v1/lexical-registries/catalog-default/revisions/1/compilations"
    assert setup["client"].post(path, json=compilation()).status_code == 401
    mismatch = setup["client"].post(
        path,
        json=compilation(),
        headers={**headers(setup), "Idempotency-Key": "different"},
    )
    assert mismatch.status_code == 400


def test_openapi_exposes_closed_compilation_create_read_and_artifact_contract(setup):
    schema = setup["client"].get("/openapi.json").json()
    base = "/v1/lexical-registries/{registry_id}/revisions/{revision}/compilations"
    create = schema["paths"][base]["post"]
    read = schema["paths"][base + "/{compilation_id}"]["get"]
    assert {"200", "201", "400", "401", "404", "409"}.issubset(create["responses"])
    assert {"200", "400", "401", "404"}.issubset(read["responses"])
    components = schema["components"]["schemas"]
    request = components["LexicalRegistryCompilationRequest"]
    assert request["additionalProperties"] is False
    assert request["required"] == ["compilation_id"]
    assert not {
        "tenant_id",
        "registry_semantic_digest",
        "compiled_semantic_digest",
        "compiled_artifact",
    }.intersection(request["properties"])
    assert request["properties"]["compiler_version"]["enum"] == ["1.0", "1.1"]
    assert request["properties"]["compiler_version"]["default"] == "1.1"
    response = components["LexicalRegistryCompilationResponse"]
    assert response["additionalProperties"] is False
    assert {
        "registry_semantic_digest",
        "compiler_version",
        "artifact_schema_version",
        "compiled_semantic_digest",
        "compiled_artifact",
    }.issubset(response["properties"])
    assert components["CompiledLexicalRegistry"]["additionalProperties"] is False
    assert components["CompiledIndexContract"]["additionalProperties"] is False
