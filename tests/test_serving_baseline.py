import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from generation_test_support import activate_legacy_fixture
from generation_test_support import withdraw_and_retire_legacy_fixture as retire
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_indexing import generation
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_lexical_registry_activation import activate
from test_lexical_registry_compatibility import analyze, read_analysis
from test_lexical_registry_compilation import compile_revision
from test_lexical_registry_persistence import changed_fields, publication, publish
from test_projection import projection as projection

from search_platform.configuration import serving_baseline
from search_platform.contracts.serving_baseline import (
    CompiledRuntimeProvenance,
    FixedCatalogRuntime,
)
from search_platform.indexing.document import mapping
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer

BASE = "/v1/serving-baselines"
ANALYSES = "/v1/lexical-registries/catalog-default/activation-intents/activation-1/serving-compatibility-analyses"


def active(fixture, index=0):
    identifier = generation(fixture, fixture["tenants"][index])
    activate_legacy_fixture(fixture["admin"], fixture["tenants"][index], identifier)
    return identifier


def baseline_request(fixture, identifier, baseline_id="baseline-1", index=0):
    with fixture["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT version,epoch FROM platform.search_generation
          WHERE tenant_id=:tenant AND generation_id=:id"""),
            {"tenant": fixture["tenants"][index], "id": identifier},
        ).one()
    return {
        "baseline_id": baseline_id,
        "generation_id": str(identifier),
        "generation_version": row.version,
        "generation_epoch": row.epoch,
    }


def capture(fixture, body, index=0):
    return fixture["client"].post(BASE, json=body, headers=headers(fixture, index))


def inputs(fixture, index=0):
    assert publish(fixture, index=index).status_code == 201
    assert activate(fixture, index=index).status_code == 201
    assert compile_revision(fixture, index=index).status_code == 201


def serving_analysis(
    fixture, baseline_id="baseline-1", analysis_id="serving-analysis-1", index=0, **changes
):
    body = {
        "analysis_id": analysis_id,
        "baseline_id": baseline_id,
        "compilation_id": "compilation-1",
        **changes,
    }
    return fixture["client"].post(ANALYSES, json=body, headers=headers(fixture, index))


def test_legacy_admission_exact_contract_fence_audit_and_recovery(indexing):
    identifier = active(indexing)
    body = baseline_request(indexing, identifier)
    created = capture(indexing, body)
    assert created.status_code == 201, created.text
    result = created.json()
    assert result["generation_id"] == str(identifier)
    assert result["generation_version"] == 3 and result["generation_epoch"] == 1
    assert result["generation_activated_at"]
    assert result["principal_id"] and result["request_id"] and result["source_id"] == "source"
    provenance = result["provenance"]
    assert provenance["kind"] == "legacy_fixed_runtime"
    assert "registry_id" not in provenance and "compilation_id" not in provenance
    assert provenance["runtime_contract"]["runtime_contract_version"] == "fixed_catalog_runtime/1.1"
    assert provenance["runtime_contract"]["pagination"] == "first_page_only_no_cursor"
    assert result["baseline_semantic_digest"] == serving_baseline.semantic_digest(
        provenance["runtime_contract"]
    )
    recovered = indexing["client"].get(BASE + "/baseline-1", headers=headers(indexing))
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}


def test_contract_matches_real_mapping_and_query_builder(indexing):
    contract = FixedCatalogRuntime().model_dump(mode="json")
    body = mapping(uuid4())
    properties = body["mappings"]["properties"]
    assert sorted(contract["keyword_fields"]) == sorted(
        k for k, v in properties.items() if v["type"] == "keyword"
    )
    assert sorted(contract["long_fields"]) == sorted(
        k for k, v in properties.items() if v["type"] == "long"
    )
    assert all(
        properties[k]["coerce"] is contract["numeric_coercion"] for k in contract["long_fields"]
    )
    analyzer = body["settings"]["analysis"]["analyzer"][contract["analyzer"]]
    assert (
        analyzer["filter"] == contract["token_filters"]
        and analyzer["tokenizer"] == contract["tokenizer"]
    )
    assert properties["title"]["analyzer"] == contract["analyzer"]
    # Capture the actual adapter request and a real engine response.
    from unittest.mock import patch

    identifier = generation(indexing)
    with patch.object(
        indexing["adapter"],
        "request",
        wraps=indexing["adapter"].request,
    ) as call:
        indexing["adapter"].lexical_search(identifier, "tenant", "word")
    query = call.call_args.kwargs["json"]
    assert query["size"] == contract["public_result_limit"]
    assert query["query"]["bool"]["must"] == [{"match": {"title": {"query": "word"}}}]
    assert query["sort"] == [{"_score": "desc"}, {"item_id": "asc"}]
    assert query["query"]["bool"]["filter"] == [
        {"term": {"tenant_id": "tenant"}},
        {"term": {"lifecycle": "active"}},
        {"term": {"searchable": True}},
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"extra": True},
        {"runtime_contract_version": "2.0"},
        {"facets": ["item_id"]},
        {"pagination": "cursor"},
        {"public_result_limit": 100},
    ],
)
def test_closed_legacy_semantics(change):
    with pytest.raises(ValidationError):
        FixedCatalogRuntime.model_validate({**FixedCatalogRuntime().model_dump(), **change})


def test_semantic_digest_excludes_identity_and_canonical_order(indexing):
    values = []
    for index in range(2):
        identifier = active(indexing, index)
        result = capture(
            indexing, baseline_request(indexing, identifier, index=index), index
        ).json()
        values.append(result)
    assert values[0]["generation_id"] != values[1]["generation_id"]
    assert values[0]["baseline_semantic_digest"] == values[1]["baseline_semantic_digest"]
    contract = values[0]["provenance"]["runtime_contract"]
    assert serving_baseline.semantic_digest(contract) == serving_baseline.semantic_digest(
        dict(reversed(list(contract.items())))
    )


def test_historical_evidence_and_exact_retry_survive_retirement(indexing):
    identifier = active(indexing)
    body = baseline_request(indexing, identifier)
    original = capture(indexing, body).json()
    inputs(indexing)
    result = serving_analysis(indexing)
    assert result.status_code == 201, result.text
    assert result.json()["classification"] == "rebuild_required"
    assert result.json()["planning_eligible"] is True
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    recovered = indexing["client"].get(BASE + "/baseline-1", headers=headers(indexing)).json()
    assert recovered == {k: v for k, v in original.items() if k != "duplicate"}
    retry = capture(indexing, body)
    assert retry.status_code == 200 and retry.json()["duplicate"] is True
    analysis = (
        indexing["client"].get(ANALYSES + "/serving-analysis-1", headers=headers(indexing)).json()
    )
    assert analysis["planning_eligible"] is False
    assert serving_analysis(indexing, analysis_id="new").status_code == 409
    exact = serving_analysis(indexing)
    assert exact.status_code == 200 and exact.json()["planning_eligible"] is False


def test_replacement_generation_invalidates_old_baseline(indexing):
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    inputs(indexing)
    assert serving_analysis(indexing).status_code == 201
    active(indexing)
    assert serving_analysis(indexing, analysis_id="another").status_code == 409
    assert (
        indexing["client"]
        .get(ANALYSES + "/serving-analysis-1", headers=headers(indexing))
        .json()["planning_eligible"]
        is False
    )


def test_bootstrap_is_explicit_no_evidence_row_and_aba_is_stale(indexing):
    inputs(indexing)
    original = serving_analysis(indexing, baseline_id=None)
    assert original.status_code == 201, original.text
    assert original.json()["baseline_kind"] == "bootstrap"
    assert original.json()["baseline_id"] is original.json()["baseline_semantic_digest"] is None
    assert original.json()["classification"] == "initial_configuration"
    identifier = active(indexing)
    assert serving_analysis(indexing, baseline_id=None, analysis_id="during").status_code == 409
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    old = indexing["client"].get(ANALYSES + "/serving-analysis-1", headers=headers(indexing)).json()
    assert old["planning_eligible"] is False
    new = serving_analysis(indexing, baseline_id=None, analysis_id="after")
    assert new.status_code == 201 and new.json()["planning_eligible"] is True
    assert new.json()["serving_fence"] != original.json()["serving_fence"]
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.serving_baseline WHERE tenant_id=:t"),
                {"t": indexing["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_registry_only_analyses_remain_ineligible(indexing):
    inputs(indexing)
    before = analyze(indexing)
    assert before.status_code == 201
    assert before.json()["analysis_mode"] == "registry_comparison"
    assert before.json()["planning_eligible"] is False
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    assert serving_analysis(indexing).status_code == 201
    assert read_analysis(indexing).json() == {
        k: v for k, v in before.json().items() if k != "duplicate"
    }


@pytest.mark.parametrize("change", [{"generation_version": 2}, {"generation_epoch": 2}])
def test_stale_capture_fails_without_partial_evidence(indexing, change):
    identifier = active(indexing)
    assert (
        capture(indexing, {**baseline_request(indexing, identifier), **change}).status_code == 409
    )
    assert (
        indexing["client"].get(BASE + "/baseline-1", headers=headers(indexing)).status_code == 404
    )


def test_baseline_idempotency_conflicting_fence_and_generation(indexing):
    identifier = active(indexing)
    body = baseline_request(indexing, identifier)
    assert capture(indexing, body).status_code == 201
    assert capture(indexing, body).status_code == 200
    for changes in (
        {"generation_epoch": 2},
        {"generation_version": 4},
        {"generation_id": str(uuid4())},
    ):
        result = capture(indexing, {**body, **changes})
        assert (
            result.status_code == 409 and result.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        )


def test_concurrent_identical_and_conflicting_creation(indexing):
    identifier = active(indexing)
    body = baseline_request(indexing, identifier)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: capture(indexing, body).status_code, range(4)))
    assert sorted(results) == [200, 200, 200, 201]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda epoch: capture(indexing, {**body, "generation_epoch": epoch}).status_code,
                [1, 2],
            )
        )
    assert sorted(results) == [200, 409]


def test_capture_serializes_with_retirement(indexing, monkeypatch):
    identifier = active(indexing)
    body = baseline_request(indexing, identifier)
    reached, release = Event(), Event()
    original = serving_baseline.fixed_runtime

    def paused():
        reached.set()
        assert release.wait(10)
        return original()

    monkeypatch.setattr(serving_baseline, "fixed_runtime", paused)
    with ThreadPoolExecutor(max_workers=2) as pool:
        capturing = pool.submit(capture, indexing, body)
        try:
            assert reached.wait(10)
            with indexing["admin"].begin() as connection:
                assert (
                    connection.execute(
                        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key,0))"),
                        {"key": "index-generation:" + indexing["tenants"][0]},
                    ).scalar_one()
                    is False
                )
            retiring = pool.submit(retire, indexing["admin"], indexing["tenants"][0], identifier)
        finally:
            release.set()
        assert capturing.result().status_code == 201
        retiring.result()
    inputs(indexing)
    assert serving_analysis(indexing).status_code == 409


def test_tenant_isolation_overlapping_baseline_ids_and_foreign_inputs(indexing):
    first = active(indexing)
    first_body = baseline_request(indexing, first)
    assert capture(indexing, first_body, index=1).status_code == 404
    assert capture(indexing, first_body).status_code == 201
    assert (
        indexing["client"].get(BASE + "/baseline-1", headers=headers(indexing, 1)).status_code
        == 404
    )
    inputs(indexing, index=1)
    assert serving_analysis(indexing, index=1).status_code == 404
    second = active(indexing, 1)
    assert capture(indexing, baseline_request(indexing, second, index=1), 1).status_code == 201
    assert serving_analysis(indexing, index=1).status_code == 201


def test_wrong_activation_compilation_and_foreign_analysis(indexing):
    inputs(indexing)
    assert serving_analysis(indexing, baseline_id=None, compilation_id="missing").status_code == 404
    path = ANALYSES.replace("activation-1", "missing")
    assert (
        indexing["client"]
        .post(
            path,
            json={"analysis_id": "x", "baseline_id": None, "compilation_id": "compilation-1"},
            headers=headers(indexing),
        )
        .status_code
        == 404
    )
    assert (
        publish(
            indexing, publication(2, 1, publication_id="second", fields=changed_fields(2))
        ).status_code
        == 201
    )
    assert compile_revision(indexing, {"compilation_id": "other"}, revision=2).status_code == 201
    assert serving_analysis(indexing, baseline_id=None, compilation_id="other").status_code == 409
    assert serving_analysis(indexing, baseline_id=None).status_code == 201
    assert (
        indexing["client"]
        .get(ANALYSES + "/serving-analysis-1", headers=headers(indexing, 1))
        .status_code
        == 404
    )


def test_analysis_concurrency_and_identity_conflicts(indexing):
    inputs(indexing)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: serving_analysis(indexing, baseline_id=None).status_code, range(4))
        )
    assert sorted(results) == [200, 200, 200, 201]
    assert (
        serving_analysis(indexing, baseline_id=None, compilation_id="different").status_code == 409
    )


def test_db_rls_grants_foreign_insert_and_mismatched_analysis_digest(indexing):
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    inputs(indexing)
    assert serving_analysis(indexing).status_code == 201
    claims = verify_bearer("Bearer " + indexing["tokens"][1], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(text("SELECT count(*) FROM platform.serving_baseline")).scalar_one()
            == 0
        )
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with (
        pytest.raises(DBAPIError),
        authenticated_transaction(indexing["runtime"], claims) as (connection, _),
    ):
        connection.execute(
            text("""INSERT INTO platform.serving_baseline
          SELECT :foreign,baseline_id,placement_bucket,generation_id,generation_version,generation_epoch,
            generation_state,generation_activated_at,kind,runtime_contract,baseline_semantic_digest,
            registry_id,registry_revision,registry_semantic_digest,compilation_id,compiler_version,
            artifact_schema_version,compiled_semantic_digest,principal_id,source_id,request_id,created_at
          FROM platform.serving_baseline WHERE tenant_id=:tenant"""),
            {"foreign": indexing["tenants"][1], "tenant": indexing["tenants"][0]},
        )
    with indexing["admin"].connect() as connection:
        for table in ("serving_baseline", "serving_compatibility_analysis"):
            flags = connection.execute(
                text(
                    "SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid=CAST(:table AS regclass)"
                ),
                {"table": "platform." + table},
            ).one()
            assert all(flags)
            for privilege, expected in (
                ("SELECT", True),
                ("INSERT", True),
                ("UPDATE", False),
                ("DELETE", False),
            ):
                assert (
                    connection.execute(
                        text("SELECT has_table_privilege('search_app',:table,:privilege)"),
                        {"table": "platform." + table, "privilege": privilege},
                    ).scalar_one()
                    is expected
                )
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.serving_compatibility_analysis SET compiled_semantic_digest=:digest
          WHERE tenant_id=:tenant"""),
            {"digest": "sha256:" + "0" * 64, "tenant": indexing["tenants"][0]},
        )
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.serving_baseline SET registry_id='fabricated'
          WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )


def test_future_compiled_provenance_is_closed_and_requires_exact_tuple():
    with pytest.raises(ValidationError):
        CompiledRuntimeProvenance.model_validate({"kind": "compiled_registry_runtime"})
    with pytest.raises(ValidationError):
        CompiledRuntimeProvenance.model_validate({"kind": "unknown"})


def test_no_runtime_side_effects(indexing):
    identifier = active(indexing)
    inputs(indexing)
    tenant = indexing["tenants"][0]

    def snapshot():
        with indexing["admin"].connect() as connection:
            tables = (
                connection.execute(
                    text("""SELECT table_name FROM information_schema.columns
              WHERE table_schema='platform' AND column_name='tenant_id'
              AND table_name NOT IN ('serving_baseline','serving_compatibility_analysis') ORDER BY table_name""")
                )
                .scalars()
                .all()
            )
            return {
                table: sorted(
                    json.dumps(row[0], sort_keys=True, default=str)
                    for row in connection.execute(
                        text(
                            f'SELECT row_to_json(t) FROM platform."{table}" t WHERE tenant_id=:tenant'
                        ),
                        {"tenant": tenant},
                    )
                )
                for table in tables
            }

    def indices():
        return sorted(
            (i["index"], i["uuid"])
            for i in indexing["adapter"]
            .request("GET", "/_cat/indices", params={"format": "json"})
            .json()
        )

    search_before = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    assert search_before.status_code == 200
    # Search admission updates its own budget; only the following control calls
    # belong inside the inventory comparison for execution-free baseline capture.
    before = snapshot()
    before_indices = indices()
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    assert serving_analysis(indexing).status_code == 201
    assert snapshot() == before
    assert indices() == before_indices
    search_after = indexing["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(indexing)
    )
    assert search_after.status_code == 200 and search_after.json() == search_before.json()


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"baseline_id": ""},
        {"generation_id": "bad"},
        {"generation_version": 0},
        {"generation_epoch": True},
        {"kind": "compiled_registry_runtime"},
    ],
)
def test_invalid_closed_baseline_requests(indexing, change):
    assert (
        capture(
            indexing,
            {
                "baseline_id": "id",
                "generation_id": str(uuid4()),
                "generation_version": 3,
                "generation_epoch": 1,
                **change,
            },
        ).status_code
        == 400
    )


def test_auth_keys_closed_analysis_and_openapi(indexing):
    body = {
        "baseline_id": "id",
        "generation_id": str(uuid4()),
        "generation_version": 3,
        "generation_epoch": 1,
    }
    assert indexing["client"].post(BASE, json=body).status_code == 401
    assert indexing["client"].get(BASE + "/id").status_code == 401
    assert (
        indexing["client"]
        .post(BASE, json=body, headers={**headers(indexing), "Idempotency-Key": "other"})
        .status_code
        == 400
    )
    assert serving_analysis(indexing, extra="bad").status_code == 400
    schema = indexing["client"].get("/openapi.json").json()
    assert {"200", "201", "400", "401", "404", "409"} <= schema["paths"][BASE]["post"][
        "responses"
    ].keys()
    for name in (
        "FixedCatalogRuntime",
        "ServingBaselineRequest",
        "ServingBaselineResponse",
        "ServingCompatibilityRequest",
        "ServingCompatibilityResponse",
        "CompiledRuntimeProvenance",
    ):
        assert schema["components"]["schemas"][name]["additionalProperties"] is False
    assert schema["paths"][BASE]["post"]["security"]


@pytest.mark.parametrize(
    "column,value",
    [
        ("registry_semantic_digest", "sha256:" + "0" * 64),
        ("compiled_semantic_digest", "sha256:" + "0" * 64),
        ("compilation_id", "missing"),
        ("registry_revision", 2),
    ],
)
def test_reserved_compiled_shape_rejects_mismatched_database_references(indexing, column, value):
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    inputs(indexing)
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.serving_baseline SET
          kind='compiled_registry_runtime',runtime_contract=NULL,
          registry_id=c.registry_id,registry_revision=c.registry_revision,
          registry_semantic_digest=c.registry_semantic_digest,compilation_id=c.compilation_id,
          compiler_version=c.compiler_version,artifact_schema_version=c.artifact_schema_version,
          compiled_semantic_digest=c.compiled_semantic_digest,
          baseline_semantic_digest=c.compiled_semantic_digest
          FROM platform.lexical_registry_compilation c
          WHERE serving_baseline.tenant_id=:tenant AND c.tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )
        connection.execute(
            text(f"UPDATE platform.serving_baseline SET {column}=:value WHERE tenant_id=:tenant"),
            {"tenant": indexing["tenants"][0], "value": value},
        )


@pytest.mark.parametrize(
    "assignment",
    [
        'runtime_contract=runtime_contract || \'{"facets":["item_id"]}\'::jsonb',
        "baseline_semantic_digest='sha256:' || repeat('0',64)",
    ],
)
def test_database_pins_legacy_semantics_and_digest(indexing, assignment):
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text(f"UPDATE platform.serving_baseline SET {assignment} WHERE tenant_id=:tenant"),
            {"tenant": indexing["tenants"][0]},
        )


def test_foreign_compilation_and_activation_cannot_supply_target(indexing):
    inputs(indexing, index=1)
    assert publish(indexing).status_code == 201
    assert activate(indexing).status_code == 201
    result = serving_analysis(indexing, baseline_id=None)
    assert result.status_code == 404 and result.json()["error"]["code"] == "COMPILATION_NOT_FOUND"
    path = ANALYSES.replace("activation-1", "only-foreign")
    assert (
        activate(
            indexing, {"activation_id": "only-foreign", "registry_revision": 1}, index=1
        ).status_code
        == 201
    )
    result = indexing["client"].post(
        path,
        json={"analysis_id": "x", "baseline_id": None, "compilation_id": "compilation-1"},
        headers=headers(indexing),
    )
    assert (
        result.status_code == 404
        and result.json()["error"]["code"] == "ACTIVATION_INTENT_NOT_FOUND"
    )


def test_direct_stale_insert_guard(indexing):
    identifier = active(indexing)
    assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    retire(indexing["admin"], indexing["tenants"][0], identifier)
    with pytest.raises(DBAPIError), indexing["admin"].begin() as connection:
        connection.execute(
            text("""INSERT INTO platform.serving_baseline
          SELECT tenant_id,'new-id',placement_bucket,generation_id,generation_version,generation_epoch,
            generation_state,generation_activated_at,kind,runtime_contract,baseline_semantic_digest,
            registry_id,registry_revision,registry_semantic_digest,compilation_id,compiler_version,
            artifact_schema_version,compiled_semantic_digest,principal_id,source_id,request_id,created_at
          FROM platform.serving_baseline WHERE tenant_id=:tenant"""),
            {"tenant": indexing["tenants"][0]},
        )


@pytest.mark.parametrize("evidence", ["baseline", "bootstrap_analysis"])
def test_migration_history_guard_in_rollback_transaction(indexing, evidence):
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    if evidence == "baseline":
        identifier = active(indexing)
        assert capture(indexing, baseline_request(indexing, identifier)).status_code == 201
    else:
        inputs(indexing)
        assert serving_analysis(indexing, baseline_id=None).status_code == 201
    spec = importlib.util.spec_from_file_location(
        "provenance_migration",
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0028_serving_baseline_provenance.py",
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    # DDL runs only in the isolated test DB and rolls back even if the guard fails.
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(
                    DBAPIError, match="Retain serving provenance and compatibility history"
                ):
                    migration.downgrade()
        finally:
            transaction.rollback()
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == SCHEMA_REVISION
        )
