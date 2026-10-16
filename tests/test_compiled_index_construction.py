import importlib.util
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_generation_construction import construct, prepared_plan
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_projection import projection as projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing.compiled_index import construction_body
from search_platform.infrastructure.opensearch import EngineFailure

COMPILED_INDEX_SCHEMA = (
    "/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/"
    "generation-plans/{plan_id}/generation/compiled-index"
)


def request_index(fixture, *, index=0, plan_id="plan-1", body=None):
    return fixture["client"].post(
        f"/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
        f"generation-plans/{plan_id}/generation/compiled-index",
        json={} if body is None else body,
        headers={**headers(fixture, index), "Idempotency-Key": plan_id},
    )


def recover_index(fixture, *, index=0, plan_id="plan-1"):
    return fixture["client"].get(
        f"/v1/lexical-registries/catalog-default/activation-intents/activation-1/"
        f"generation-plans/{plan_id}/generation/compiled-index",
        headers=headers(fixture, index),
    )


def setup_generation(fixture):
    prepared_plan(fixture)
    generation = construct(fixture)
    assert generation.status_code == 201, generation.text
    return generation.json()


def take(fixture, *, worker="compiled-index-test", lease=30):
    work = compiled_index_construction.claim(
        fixture["worker"], fixture["tenants"][0], worker, lease
    )
    assert work is not None
    return work


def make_due(fixture):
    with fixture["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.generation_index_construction
              SET next_attempt_at=clock_timestamp()
              WHERE tenant_id=:tenant AND status='retry_wait'"""),
            {"tenant": fixture["tenants"][0]},
        )


def test_compiled_index_happy_path_is_verified_empty_and_only_building(indexing, monkeypatch):
    generation = setup_generation(indexing)
    requested = request_index(indexing)
    assert requested.status_code == 202, requested.text
    assert requested.json()["status"] == "pending"
    work = take(indexing)
    requests = []
    original = indexing["adapter"].request

    def capture(method, path, **kwargs):
        requests.append((method, path))
        return original(method, path, **kwargs)

    monkeypatch.setattr(indexing["adapter"], "request", capture)
    assert compiled_index_construction.process(indexing["worker"], indexing["adapter"], work)
    name = generation["physical_index"]
    assert [
        path
        for method, path in requests
        if method == "GET"
        and path in (f"/{name}", f"/{name}/_mapping", f"/{name}/_settings", f"/{name}/_alias")
    ] == [f"/{name}", f"/{name}"]

    result = recover_index(indexing)
    assert result.status_code == 200
    status = result.json()
    assert status["status"] == "completed"
    assert status["generation_id"] == generation["generation_id"]
    assert status["physical_index"] == generation["physical_index"]
    assert status["verified_at"] is not None and status["completed_at"] is not None
    mapping = indexing["adapter"].request("GET", f"/{generation['physical_index']}/_mapping").json()
    ownership = mapping[generation["physical_index"]]["mappings"]["_meta"]
    assert ownership["tenant_id"] == indexing["tenants"][0]
    assert ownership["generation_id"] == generation["generation_id"]
    assert ownership["generation_plan_id"] == "plan-1"
    assert ownership["compilation_id"] == generation["compilation_id"]
    assert ownership["compiled_semantic_digest"] == generation["compiled_semantic_digest"]
    assert ownership["index_contract_digest"] == status["index_contract_digest"]
    assert (
        indexing["adapter"]
        .request("GET", f"/{generation['physical_index']}/_count")
        .json()["count"]
        == 0
    )

    tenant = indexing["tenants"][0]
    with indexing["admin"].connect() as connection:
        state = connection.execute(
            text("""SELECT state,version,epoch,seeding_complete
              FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
            {"tenant": tenant, "generation": generation["generation_id"]},
        ).one()
        assert state == ("building", 2, 1, False)
        for table in (
            "generation_rebuild",
            "generation_catchup",
            "generation_validation",
            "index_work",
            "visibility_work",
            "generation_activation",
        ):
            assert (
                connection.execute(
                    text(f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": tenant},
                ).scalar_one()
                == 0
            )


def test_exact_api_retries_and_concurrent_worker_claims_converge(indexing):
    setup_generation(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: request_index(indexing), range(4)))
    assert sorted(response.status_code for response in responses) == [200, 200, 200, 202]
    bodies = [response.json() for response in responses]
    assert len({body["generation_id"] for body in bodies}) == 1
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(
            pool.map(
                lambda number: compiled_index_construction.claim(
                    indexing["worker"], indexing["tenants"][0], f"worker-{number}"
                ),
                range(4),
            )
        )
    owned = [claim for claim in claims if claim is not None]
    assert len(owned) == 1
    assert compiled_index_construction.process(indexing["worker"], indexing["adapter"], owned[0])
    retry = request_index(indexing)
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    assert retry.json()["status"] == "completed"


def test_lost_response_after_create_recovers_exact_existing_index(indexing):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    first = take(indexing)
    assert not compiled_index_construction.process(
        indexing["worker"],
        indexing["adapter"],
        first,
        after_create=lambda: (_ for _ in ()).throw(RuntimeError("lost response")),
    )
    assert recover_index(indexing).json()["status"] == "retry_wait"
    make_due(indexing)
    second = take(indexing)
    assert second["attempts"] == 2
    assert compiled_index_construction.process(indexing["worker"], indexing["adapter"], second)
    assert recover_index(indexing).json()["physical_index"] == generation["physical_index"]
    indices = indexing["adapter"].request("GET", "/_cat/indices", params={"format": "json"}).json()
    assert sum(entry["index"] == generation["physical_index"] for entry in indices) == 1


@pytest.mark.parametrize(
    ("mismatch", "error_code"),
    [
        ("tenant", "GENERATION_MAPPING_MISMATCH"),
        ("generation", "GENERATION_MAPPING_MISMATCH"),
        ("compilation", "GENERATION_MAPPING_MISMATCH"),
        ("digest", "GENERATION_MAPPING_MISMATCH"),
        ("mapping", "GENERATION_MAPPING_MISMATCH"),
        ("keyword_limit", "GENERATION_MAPPING_MISMATCH"),
        ("analyzer", "GENERATION_SETTINGS_MISMATCH"),
        ("settings", "GENERATION_SETTINGS_MISMATCH"),
    ],
)
def test_existing_wrong_ownership_or_structure_fails_closed(indexing, mismatch, error_code):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    work = take(indexing)
    proven_generation, artifact = compiled_index_construction._proof(indexing["worker"], work)
    body = construction_body(
        artifact,
        compiled_index_construction._ownership(proven_generation, work["index_contract_digest"]),
    )
    incompatible = deepcopy(body)
    if mismatch == "tenant":
        incompatible["mappings"]["_meta"]["tenant_id"] = "wrong-tenant"
    elif mismatch == "generation":
        incompatible["mappings"]["_meta"]["generation_id"] = "wrong-generation"
    elif mismatch == "compilation":
        incompatible["mappings"]["_meta"]["compilation_id"] = "wrong-compilation"
    elif mismatch == "digest":
        incompatible["mappings"]["_meta"]["compiled_semantic_digest"] = "sha256:" + "0" * 64
    elif mismatch == "mapping":
        incompatible["mappings"]["properties"]["item_id"]["index"] = False
    elif mismatch == "keyword_limit":
        incompatible["mappings"]["properties"]["item_id"]["ignore_above"] = 1
    elif mismatch == "analyzer":
        incompatible["settings"]["analysis"]["analyzer"]["catalog_text_v1"]["filter"] = [
            "decimal_digit",
            "arabic_normalization",
            "persian_normalization",
        ]
    elif mismatch == "settings":
        incompatible["settings"]["number_of_replicas"] = 1
    else:
        raise AssertionError(mismatch)
    response = indexing["adapter"].request(
        "PUT",
        f"/{generation['physical_index']}",
        json=incompatible,
    )
    assert response.status_code in (200, 201)
    assert not compiled_index_construction.process(indexing["worker"], indexing["adapter"], work)
    status = recover_index(indexing).json()
    assert status["status"] == "failed"
    assert status["last_error_code"] == error_code
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
            ).scalar_one()
            == "creating"
        )


def test_corrupt_bound_artifact_fails_before_opensearch_side_effect(indexing):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.lexical_registry_compilation
              SET compiled_artifact=compiled_artifact || '{"registry_fields":[]}'::jsonb
              WHERE tenant_id=:tenant AND compilation_id=:compilation"""),
            {"tenant": indexing["tenants"][0], "compilation": generation["compilation_id"]},
        )
    assert not compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take(indexing)
    )
    assert recover_index(indexing).status_code == 500
    response = indexing["adapter"].request("HEAD", f"/{generation['physical_index']}")
    assert response.status_code == 404


def test_opensearch_outage_is_retryable_and_never_transitions(indexing):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202

    class Unavailable:
        def create_compiled(self, name, body):
            raise EngineFailure("ENGINE_UNAVAILABLE")

    assert not compiled_index_construction.process(
        indexing["worker"], Unavailable(), take(indexing)
    )
    status = recover_index(indexing).json()
    assert status["status"] == "retry_wait"
    assert status["last_error_code"] == "ENGINE_UNAVAILABLE"
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("""SELECT state FROM platform.search_generation
              WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": indexing["tenants"][0], "generation": generation["generation_id"]},
            ).scalar_one()
            == "creating"
        )
    make_due(indexing)
    assert compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take(indexing)
    )


def test_commit_failure_after_verified_external_effect_converges(indexing):
    generation = setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    first = take(indexing)
    assert not compiled_index_construction.process(
        indexing["worker"],
        indexing["adapter"],
        first,
        checkpoint=lambda stage: (_ for _ in ()).throw(RuntimeError(stage)),
    )
    assert (
        indexing["adapter"].request("HEAD", f"/{generation['physical_index']}").status_code == 200
    )
    assert recover_index(indexing).json()["status"] == "retry_wait"
    make_due(indexing)
    assert compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take(indexing)
    )
    assert recover_index(indexing).json()["status"] == "completed"


def test_foreign_tenant_closed_contract_rls_and_narrow_privileges(indexing):
    setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    assert recover_index(indexing, index=1).status_code == 404
    assert request_index(indexing, index=1).status_code == 404
    assert request_index(indexing, body={"physical_index": "forbidden"}).status_code == 400
    schema = indexing["client"].get("/openapi.json").json()
    operation = schema["paths"][COMPILED_INDEX_SCHEMA]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/CompiledIndexConstructionRequest"
    }
    assert (
        schema["components"]["schemas"]["CompiledIndexConstructionRequest"]["additionalProperties"]
        is False
    )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
              WHERE oid='platform.generation_index_construction'::regclass""")
        ).scalar_one()
        assert (
            connection.execute(
                text("""SELECT has_table_privilege(
              'search_app','platform.generation_index_construction','UPDATE')""")
            ).scalar_one()
            is False
        )
        assert (
            connection.execute(
                text("""SELECT has_table_privilege(
              'search_worker','platform.generation_index_construction','INSERT')""")
            ).scalar_one()
            is False
        )


def test_direct_sql_rejects_incoherent_fence_and_migration_retains_evidence(indexing):
    setup_generation(indexing)
    assert request_index(indexing).status_code == 202
    tenant = indexing["tenants"][0]
    with indexing["admin"].connect() as connection:
        generation = dict(
            connection.execute(
                text("SELECT * FROM platform.search_generation WHERE tenant_id=:tenant"),
                {"tenant": tenant},
            )
            .mappings()
            .one()
        )
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""INSERT INTO platform.generation_index_construction
              (placement_bucket,tenant_id,generation_id,generation_plan_id,physical_index,
               generation_version,generation_epoch,compilation_id,compiler_version,
               artifact_schema_version,compiled_semantic_digest,index_contract_digest,
               requested_principal_id,requested_source_id,requested_request_id)
              VALUES (:placement_bucket,:tenant_id,:generation_id,:generation_plan_id,
               :physical_index,99,:epoch,:compilation_id,:compiler_version,
               :artifact_schema_version,:compiled_semantic_digest,:digest,'x','x','x')"""),
            {**generation, "digest": "sha256:" + "0" * 64},
        )

    spec = importlib.util.spec_from_file_location(
        "compiled_index_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0031_compiled_index_construction.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain compiled index construction evidence"):
                    migration.downgrade()
        finally:
            transaction.rollback()
