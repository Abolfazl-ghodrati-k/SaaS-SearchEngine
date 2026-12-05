"""Task 18 remediation: analyzer provenance and bounded tenant serving authority."""

import importlib.util
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from generation_test_support import prepare_legacy_fixture as prepare
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from test_acceptance import body
from test_acceptance import setup as setup
from test_capability_parity import (
    accept,
    activate_managed,
    assert_results,
    bootstrap,
    canonical,
    converge_item,
)
from test_compiled_index_construction import request_index
from test_compiled_index_construction import take as take_construction
from test_generation_construction import construct
from test_generation_planning import create_plan
from test_generation_rollback import finish_rollback, request_rollback, retained_target
from test_indexing import create_fixture_index
from test_indexing import indexing as indexing
from test_lexical_registry_activation import activate
from test_lexical_registry_compilation import compilation, compile_revision, read_compilation
from test_lexical_registry_persistence import publish
from test_mutation_lifecycle import mutation
from test_plan_generation_rebuild import make_rebuild_due, request_rebuild, take_rebuild
from test_projection import projection as projection
from test_publication import publication
from test_search import get
from test_serving_baseline import baseline_request, capture, serving_analysis

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import rebuild
from search_platform.indexing.document import index_name, mapping
from search_platform.indexing.generations import create
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


@pytest.mark.parametrize(
    "title,queries",
    [
        ("می\u200cرود", ["می رود", "می\u200cرود", "می  \u200c\tرود", " می\nرود "]),
        ("می رود", ["می\u200cرود", "می رود", "می\u200c\u200cرود"]),
        ("می \u200c\tرود", ["می رود", "می\u200cرود"]),
        ("Café ۱۲۳", ["cafe\u0301 123", "Café\t123"]),
    ],
)
def test_normalization_compatible_at_index_and_query_time(indexing, title, queries):
    accept(indexing, body(payload={"title": title}))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    bootstrap(indexing)
    for query in queries:
        assert_results(indexing, query, title)


def build_v2(fixture):
    assert publish(fixture).status_code == 201
    assert activate(fixture).status_code == 201
    result = compile_revision(fixture, compilation(compiler_version="1.1"))
    assert result.status_code == 201, result.text
    assert serving_analysis(fixture).status_code == 201
    assert create_plan(fixture).status_code == 201
    generation = construct(fixture).json()
    assert generation["compiler_version"] == "1.1"
    assert request_index(fixture).status_code == 202
    assert compiled_index_construction.process(
        fixture["worker"], fixture["adapter"], take_construction(fixture)
    )
    assert request_rebuild(fixture).status_code == 202
    for _ in range(8):
        state = rebuild.process(
            fixture["worker"], take_rebuild(fixture), adapter=fixture["adapter"]
        )
        converge_item(fixture, UUID(generation["generation_id"]))
        if state == "rebuilt":
            return generation
        make_rebuild_due(fixture)
    raise AssertionError("Versioned rebuild did not converge")


def test_versioned_managed_rebuild_and_incremental_normalization_parity(indexing):
    title = "می\u200cرود Café ۱۲۳"
    accept(indexing, body(payload={"title": title}))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    previous = bootstrap(indexing)
    queries = ["می رود", "می \u200c رود", "cafe\u0301", "123", "absent"]
    before = [get(indexing, 0, q).json() for q in queries]
    assert capture(indexing, baseline_request(indexing, previous)).status_code == 201
    target = build_v2(indexing)
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT analyzer_version FROM platform.search_generation WHERE generation_id=:g"
                ),
                {"g": target["generation_id"]},
            ).scalar_one()
            == "1.1"
        )
    artifact = read_compilation(indexing).json()["compiled_artifact"]
    analyzer = artifact["index_contract"]["settings"]["analyzers"][0]
    assert analyzer["name"] == "catalog_text_v2"
    assert analyzer["char_filters"] == ["zwnj_space_v2"]
    activate_managed(indexing)
    assert [get(indexing, 0, q).json() for q in queries] == before
    accept(
        indexing, mutation("patch", canonical(indexing), event="new-unicode", title="می\u200cماند")
    )
    converge_item(indexing, UUID(target["generation_id"]))
    assert_results(indexing, "می ماند", "می\u200cماند")
    assert_results(indexing, "رود", None)


def test_old_and_new_generation_settings_remain_distinct_and_immutable(indexing):
    tenant = indexing["tenants"][0]
    old = create(indexing["admin"], tenant, analyzer_version="1.0")
    new = create(indexing["admin"], tenant)
    for generation in (old, new):
        prepare(indexing["worker"], indexing["adapter"], tenant, generation)
    for generation, version, expected in ((old, "1.0", ["ميرود"]), (new, "1.1", ["مي", "رود"])):
        indexing["adapter"].verify_validation_structure(generation, version)
        response = indexing["adapter"].request(
            "POST",
            f"/{index_name(generation)}/_analyze",
            json={
                "analyzer": "catalog_text_v1" if version == "1.0" else "catalog_text_v2",
                "text": "می\u200cرود",
            },
        )
        assert response.status_code == 200
        assert [value["token"] for value in response.json()["tokens"]] == expected
    with pytest.raises(EngineFailure, match="GENERATION_MAPPING_MISMATCH"):
        indexing["adapter"].verify(old, "1.1")
    with pytest.raises(DBAPIError, match="immutable"):
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.search_generation SET analyzer_version='1.1' WHERE generation_id=:g"
                ),
                {"g": old},
            )
    assert mapping(old, "1.0")["settings"]["analysis"]["char_filter"]["zwnj_space"]["mappings"] == [
        "\u200c=>\u0020"
    ]
    assert mapping(new, "1.1")["settings"]["analysis"]["char_filter"]["zwnj_space"]["mappings"] == [
        r"\u200c=>\u0020"
    ]


def test_rollback_does_not_reinterpret_old_compiled_analyzer(indexing):
    target, created, current = retained_target(indexing)
    assert target["compiler_version"] == "1.0"
    accept(indexing, mutation("replace", created, event="rollback-unicode", title="می\u200cرود"))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    converge_item(indexing, current)
    assert_results(indexing, "می رود", "می\u200cرود")
    request, identifier = request_rollback(indexing, target["generation_id"])
    assert request.status_code == 202, request.text
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    converge_item(indexing, UUID(target["generation_id"]))
    assert_results(indexing, "می رود", None)
    assert_results(indexing, "می\u200cرود", "می\u200cرود")


def test_compiler_version_is_an_idempotent_semantic_input_and_concurrent_choice(setup):
    assert publish(setup).status_code == 201
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda v: compile_revision(setup, compilation(compiler_version=v)), ("1.0", "1.1")
            )
        )
    assert sorted(r.status_code for r in results) == [201, 409]
    winner = next(r.json() for r in results if r.status_code == 201)
    retry = compile_revision(setup, compilation(compiler_version=winner["compiler_version"]))
    assert retry.status_code == 200 and retry.json()["duplicate"]
    assert retry.json()["compiled_semantic_digest"] == winner["compiled_semantic_digest"]
    assert compile_revision(setup, compilation("other", compiler_version="7.0")).status_code == 400


def test_tenant_serving_proofs_are_bounded_private_and_do_not_broaden_canonical_rls(indexing):
    accept(indexing, body())
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    generation = bootstrap(indexing)
    claims = verify_bearer("Bearer " + indexing["other"], indexing["settings"])
    statement = text(
        "SELECT * FROM platform.search_candidate_proofs(:tenant,:generation,CAST(:items AS text[]))"
    )
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        params = {"tenant": claims.tenant_id, "generation": generation, "items": ["same-item"]}
        assert len(connection.execute(statement, params).all()) == 1
        assert (
            connection.execute(text("SELECT count(*) FROM platform.canonical_item")).scalar_one()
            == 0
        )
        for items in ([], ["same-item"] * 101, [None], ["x" * 129]):
            assert connection.execute(statement, {**params, "items": items}).all() == []
        assert (
            connection.execute(statement, {**params, "tenant": indexing["tenants"][1]}).all() == []
        )
        connection.execute(text("SELECT set_config('app.credential_version','0',true)"))
        assert connection.execute(statement, params).all() == []
    with indexing["runtime"].begin() as connection:
        assert connection.execute(statement, params).all() == []
    with indexing["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT p.prosecdef,p.proconfig,
          has_function_privilege('search_app',p.oid,'EXECUTE'),
          has_function_privilege('search_worker',p.oid,'EXECUTE'),
          EXISTS (SELECT FROM aclexplode(p.proacl) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
          FROM pg_proc p WHERE p.oid='platform.search_candidate_proofs(text,uuid,text[])'::regprocedure""")
        ).one()
        assert row[0] and row[1] == ["search_path=pg_catalog, platform"]
        assert row[2] and not row[3] and not row[4]
        assert connection.execute(
            text(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='platform.canonical_item'::regclass"
            )
        ).scalar_one()


def migration_module():
    path = (
        Path(__file__).resolve().parents[1]
        / "migrations/versions/0040_search_authority_and_analyzer_versions.py"
    )
    spec = importlib.util.spec_from_file_location("search_semantics_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_downgrade_refuses_new_generation_provenance(indexing):
    create(indexing["admin"], indexing["tenants"][0])
    with indexing["admin"].connect() as connection:
        transaction = connection.begin()
        try:
            with Operations.context(MigrationContext.configure(connection)):
                with pytest.raises(DBAPIError, match="Retain analyzer 1.1 provenance"):
                    migration_module().downgrade()
        finally:
            transaction.rollback()


def test_populated_0039_upgrade_preserves_generation_and_safe_downgrade(monkeypatch):
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "search_semantics_" + uuid4().hex
    scratch = create_engine(admin.url.set(database=name))
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        monkeypatch.setenv("DATABASE_URL", scratch.url.render_as_string(hide_password=False))
        command.upgrade(config, "0039")
        tenant = "upgrade-probe"
        generation = uuid4()
        with scratch.begin() as connection:
            connection.execute(
                text("INSERT INTO platform.tenant(tenant_id,placement_bucket) VALUES (:t,0)"),
                {"t": tenant},
            )
            connection.execute(
                text(
                    "INSERT INTO platform.search_generation(tenant_id,placement_bucket,generation_id,physical_index) VALUES (:t,0,:g,:name)"
                ),
                {"t": tenant, "g": generation, "name": index_name(generation)},
            )
            before = dict(
                connection.execute(
                    text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                    {"g": generation},
                )
                .mappings()
                .one()
            )
        command.upgrade(config, "0040")
        with scratch.connect() as connection:
            after = dict(
                connection.execute(
                    text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                    {"g": generation},
                )
                .mappings()
                .one()
            )
            assert {key: after[key] for key in before} == before
            assert after["analyzer_version"] == "1.0"
        command.downgrade(config, "0039")
        with scratch.connect() as connection:
            assert (
                dict(
                    connection.execute(
                        text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                        {"g": generation},
                    )
                    .mappings()
                    .one()
                )
                == before
            )
            for constraint, expected in migration_module().OLD_BASELINE_CHECKS.items():
                assert (
                    connection.execute(
                        text(
                            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid='platform.serving_baseline'::regclass AND conname=:name"
                        ),
                        {"name": constraint},
                    ).scalar_one()
                    == expected
                )
        command.upgrade(config, "0040")
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_new_compilation_rejects_an_old_analyzer_under_new_ownership(indexing):
    from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
    from search_platform.indexing.compiled_index import construction_body, contract_digest

    assert publish(indexing).status_code == 201
    assert activate(indexing).status_code == 201
    new = compile_revision(indexing, compilation(compiler_version="1.1"))
    old = compile_revision(indexing, compilation("historical", compiler_version="1.0"))
    assert new.status_code == old.status_code == 201
    assert serving_analysis(indexing, baseline_id=None).status_code == 201
    assert create_plan(indexing).status_code == 201
    target = construct(indexing).json()
    artifact = CompiledLexicalRegistry.model_validate(new.json()["compiled_artifact"])
    with indexing["admin"].connect() as connection:
        generation = (
            connection.execute(
                text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                {"g": target["generation_id"]},
            )
            .mappings()
            .one()
        )
    wrong_body = construction_body(
        CompiledLexicalRegistry.model_validate(old.json()["compiled_artifact"]),
        compiled_index_construction._ownership(generation, contract_digest(artifact)),
    )
    create_fixture_index(indexing["adapter"], target["physical_index"], wrong_body)
    assert request_index(indexing).status_code == 202
    assert not compiled_index_construction.process(
        indexing["worker"], indexing["adapter"], take_construction(indexing)
    )
    with indexing["admin"].connect() as connection:
        row = connection.execute(
            text(
                "SELECT status,last_error_code FROM platform.generation_index_construction WHERE generation_id=:g"
            ),
            {"g": target["generation_id"]},
        ).one()
        assert row.status == "failed"
        assert row.last_error_code in (
            "GENERATION_MAPPING_MISMATCH",
            "GENERATION_SETTINGS_MISMATCH",
        )
        assert (
            connection.execute(
                text("SELECT state FROM platform.search_generation WHERE generation_id=:g"),
                {"g": target["generation_id"]},
            ).scalar_one()
            == "creating"
        )


def test_upgrade_preserves_pending_historical_abandonment_and_cleanup(monkeypatch):
    from contextlib import ExitStack, contextmanager

    from test_generation_abandonment import abandon
    from test_generation_cleanup import request_cleanup, take
    from test_plan_generation_catchup import complete_plan_rebuild

    from search_platform.indexing import cleanup

    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    name = "search_cleanup_upgrade_" + uuid4().hex
    scratch_url = admin.url.set(database=name)
    scratch = create_engine(scratch_url)
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    urls = {
        key: create_engine(os.environ[key])
        .url.set(database=name)
        .render_as_string(hide_password=False)
        for key in ("DATABASE_URL", "TEST_ADMIN_URL", "TEST_WORKER_URL")
    }
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        for key, value in urls.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("DATABASE_URL", scratch_url.render_as_string(hide_password=False))
        command.upgrade(config, "0039")
        monkeypatch.setenv("DATABASE_URL", urls["DATABASE_URL"])
        with ExitStack() as resources:
            local = resources.enter_context(contextmanager(setup.__wrapped__)())
            local = resources.enter_context(contextmanager(projection.__wrapped__)(local))
            local = resources.enter_context(contextmanager(indexing.__wrapped__)(local))
            target = complete_plan_rebuild(local)
            assert abandon(local, target["generation_id"]).status_code == 201
            assert request_cleanup(local, target["generation_id"])[0].status_code == 202
            with scratch.connect() as connection:
                before = dict(
                    connection.execute(
                        text("SELECT * FROM platform.generation_cleanup WHERE generation_id=:g"),
                        {"g": target["generation_id"]},
                    )
                    .mappings()
                    .one()
                )
                assert "analyzer_version" not in before["generation_snapshot"]
            monkeypatch.setenv("DATABASE_URL", scratch_url.render_as_string(hide_password=False))
            command.upgrade(config, "head")
            with scratch.connect() as connection:
                after = dict(
                    connection.execute(
                        text("SELECT * FROM platform.generation_cleanup WHERE generation_id=:g"),
                        {"g": target["generation_id"]},
                    )
                    .mappings()
                    .one()
                )
                assert after == before
            assert cleanup.process(local["worker"], local["adapter"], take(local))
            with scratch.connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT status FROM platform.generation_cleanup WHERE generation_id=:g"
                        ),
                        {"g": target["generation_id"]},
                    ).scalar_one()
                    == "cleaned"
                )
    finally:
        scratch.dispose()
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_default_compilation_uses_new_semantics_and_retry_preserves_historical_identity(setup):
    assert publish(setup).status_code == 201
    old = compile_revision(setup, compilation("old-default", compiler_version="1.0"))
    assert old.status_code == 201
    retry = compile_revision(setup, {"compilation_id": "old-default"})
    assert retry.status_code == 200 and retry.json()["compiler_version"] == "1.0"
    assert retry.json()["compiled_semantic_digest"] == old.json()["compiled_semantic_digest"]
    new = compile_revision(setup, {"compilation_id": "new-default"})
    assert new.status_code == 201 and new.json()["compiler_version"] == "1.1"
    assert new.json()["compiled_semantic_digest"] != old.json()["compiled_semantic_digest"]
    assert (
        compile_revision(setup, compilation("old-default", compiler_version="1.1")).status_code
        == 409
    )


def test_analyzer_evolution_does_not_rewrite_logical_field_names(setup):
    from test_lexical_registry import field
    from test_lexical_registry_persistence import publication as registry_publication

    value = registry_publication(
        fields=[
            field(name="catalog_text_v1"),
            field(name="zwnj_space", path="item_id", type="keyword", filterable=True),
        ]
    )
    assert publish(setup, value).status_code == 201
    result = compile_revision(setup, compilation(compiler_version="1.1"))
    assert result.status_code == 201, result.text
    artifact = result.json()["compiled_artifact"]
    assert [f["name"] for f in artifact["registry_fields"]] == ["catalog_text_v1", "zwnj_space"]
    assert artifact["search_contract"]["fields"][0]["name"] == "catalog_text_v1"
    assert artifact["filter_contract"][0]["name"] == "zwnj_space"
    assert read_compilation(setup).status_code == 200
