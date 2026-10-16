"""Task 18 real-service evidence for the delivered slice; broader P1 gaps stay open."""

import os
import signal
import subprocess
import sys
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_compiled_index_construction import request_index
from test_compiled_index_construction import take as take_construction
from test_generation_construction import construct
from test_generation_planning import create_plan
from test_generation_recovery import converge, create_c, create_d
from test_generation_rollback import finish_rollback, request_rollback, retained_target
from test_indexing import indexing as indexing
from test_lexical_registry import headers
from test_mutation_lifecycle import mutation
from test_plan_generation_activation import pass_validation, request_activation, take_activation
from test_plan_generation_catchup import finish_catchup, get_catchup, request_catchup
from test_plan_generation_rebuild import make_rebuild_due, request_rebuild, take_rebuild
from test_plan_generation_validation import finish_validation, get_validation, request_validation
from test_projection import projection as projection
from test_publication import project_all, publication, publication_body
from test_search import get
from test_serving_baseline import baseline_request, capture, inputs, serving_analysis
from test_snapshot import complete, create, expected, item, put
from test_snapshot import snapshot_setup as snapshot_setup
from test_snapshot_apply import drain as drain_apply
from test_snapshot_apply import ready
from test_snapshot_apply import request as request_apply
from test_visibility_lifecycle import visibility

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import plan_activation, rebuild
from search_platform.indexing.document import identity, index_name
from search_platform.indexing.generations import create as create_generation
from search_platform.indexing.generations import seed
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index
from search_platform.indexing.visibility import (
    claim as claim_visibility,
)
from search_platform.indexing.visibility import (
    process as process_visibility,
)
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim
from search_platform.snapshot.service import manifest_digest, ordered_manifest_digest


def canonical(fixture, index=0):
    response = fixture["client"].get(
        "/v1/canonical/entities/item/same-item", headers=headers(fixture, index)
    )
    assert response.status_code == 200, response.text
    value = response.json()
    return {
        "entity": value["entity"],
        "result": {
            "head_revision": value["head_revision"],
            "domain_revision": value["domains"][0]["revision"],
        },
    }


def accept(fixture, value, index=0):
    response = post(fixture, value, token=fixture["tokens"][index])
    assert response.status_code == 202, response.text
    return response.json()


def converge_item(fixture, generation, index=0):
    tenant = fixture["tenants"][index]
    while work := claim_work(fixture["worker"], tenant, "parity-projection"):
        assert process_claim(fixture["worker"], work, fixture["worker_settings"])
    while work := claim_index(fixture["worker"], tenant, "parity-index"):
        assert process_index(fixture["worker"], fixture["adapter"], work)
    with fixture["admin"].connect() as connection:
        names = (
            connection.execute(
                text(
                    "SELECT physical_index FROM platform.search_generation WHERE tenant_id=:tenant AND state IN ('building','active')"
                ),
                {"tenant": tenant},
            )
            .scalars()
            .all()
        )
    for name in names:
        fixture["adapter"].refresh(name)
    while work := claim_visibility(fixture["worker"], tenant, "parity-visibility"):
        succeeded = process_visibility(fixture["worker"], fixture["adapter"], work)
        if not succeeded:
            # Obsolete intents legitimately wait for a search proof they can no
            # longer acquire. They must never acknowledge stale serving progress.
            with fixture["admin"].connect() as connection:
                current = connection.execute(
                    text(
                        "SELECT head_revision,incarnation FROM platform.canonical_item WHERE tenant_id=:tenant AND item_id=:item"
                    ),
                    {"tenant": tenant, "item": work["item_id"]},
                ).one()
            assert (
                current.head_revision > work["canonical_revision"]
                or current.incarnation != work["incarnation"]
            )


def bootstrap(fixture, index=0):
    from generation_test_support import prepare_legacy_fixture

    tenant = fixture["tenants"][index]
    generation = create_generation(fixture["admin"], tenant)
    prepare_legacy_fixture(fixture["worker"], fixture["adapter"], tenant, generation)
    seed(fixture["worker"], tenant, generation)
    converge_item(fixture, generation, index)
    # Only bootstrap serving uses the existing privileged legacy test helper.
    from generation_test_support import activate_legacy_fixture

    activate_legacy_fixture(fixture["admin"], tenant, generation)
    return generation


def assert_results(fixture, query, title, index=0):
    response = get(fixture, index, query)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "items": [] if title is None else [{"item_id": "same-item", "title": title}]
    }


def managed_rebuild(fixture, previous):
    assert capture(fixture, baseline_request(fixture, previous)).status_code == 201
    inputs(fixture)
    assert serving_analysis(fixture).status_code == 201
    assert create_plan(fixture).status_code == 201
    generation = construct(fixture).json()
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
    raise AssertionError("Managed rebuild did not converge")


def activate_managed(fixture):
    assert request_catchup(fixture).status_code == 202
    assert finish_catchup(fixture) == "caught_up"
    assert request_validation(fixture).status_code == 202
    result = finish_validation(fixture)
    assert result["readiness_result"] == "passed", result
    assert request_activation(fixture).status_code == 202
    assert (
        plan_activation.process(fixture["worker"], fixture["adapter"], take_activation(fixture))
        == "active"
    )


def test_public_lifecycle_incremental_and_compiled_rebuild_search_equivalence(indexing):
    generation = bootstrap(indexing)
    created = accept(indexing, body(payload={"title": "obsolete catalog"}))
    converge_item(indexing, generation)
    assert_results(indexing, "obsolete", None)
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    converge_item(indexing, generation)
    assert_results(indexing, "obsolete", "obsolete catalog")
    replaced = accept(
        indexing,
        mutation("replace", canonical(indexing), event="replace", title="replacement catalog"),
    )
    assert_results(indexing, "obsolete", None)
    converge_item(indexing, generation)
    assert_results(indexing, "replacement", "replacement catalog")
    assert_results(indexing, "obsolete", None)
    patched = accept(indexing, mutation("patch", replaced, event="patch", title="patched catalog"))
    converge_item(indexing, generation)
    assert_results(indexing, "replacement", None)
    assert_results(indexing, "patched", "patched catalog")
    hidden = accept(indexing, visibility(patched, False, "hide"))
    assert_results(indexing, "patched", None)
    converge_item(indexing, generation)
    shown = accept(indexing, visibility(hidden, True, "show"))
    converge_item(indexing, generation)
    deleted = accept(indexing, mutation("delete", shown, event="delete"))
    assert_results(indexing, "patched", None)
    converge_item(indexing, generation)
    tombstone = indexing["adapter"].get(generation, indexing["tenants"][0], "same-item")["_source"]
    assert "title" not in tombstone and not tombstone["searchable"]
    recreated = accept(
        indexing, mutation("recreate", deleted, event="recreate", title="fresh catalog")
    )
    assert recreated["entity"]["incarnation"] != created["entity"]["incarnation"]
    converge_item(indexing, generation)
    assert_results(indexing, "fresh", None)
    assert (
        publication(
            indexing,
            0,
            ["same-item"],
            publication_body(["same-item"], publication_id="republication"),
        ).status_code
        == 202
    )
    converge_item(indexing, generation)
    assert_results(indexing, "fresh", "fresh catalog")
    queries = ["obsolete", "replacement", "patched", "fresh", "catalog", "nonmatching"]
    before = [get(indexing, 0, query).json() for query in queries]
    rebuilt = managed_rebuild(indexing, generation)
    # Same canonical boundary, same real conversion, independently populated index.
    old_doc = indexing["adapter"].get(generation, indexing["tenants"][0], "same-item")["_source"]
    new_doc = indexing["adapter"].get(
        UUID(rebuilt["generation_id"]), indexing["tenants"][0], "same-item"
    )["_source"]
    assert new_doc == old_doc
    activate_managed(indexing)
    assert [get(indexing, 0, query).json() for query in queries] == before
    # Incremental mutations continue on the newly activated compiled generation.
    accept(
        indexing, mutation("patch", canonical(indexing), event="after-B", title="catchup catalog")
    )
    converge_item(indexing, UUID(rebuilt["generation_id"]))
    assert_results(indexing, "fresh", None)
    assert_results(indexing, "catchup", "catchup catalog")


def test_recovery_attempts_preserve_public_search_without_stale_or_duplicate_hits(indexing):
    generation, created = pass_validation(indexing)
    previous_c, previous_d = get_catchup(indexing).json(), get_validation(indexing).json()
    accept(indexing, mutation("replace", created, event="drift", title="recovered catalog"))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    project_all(indexing, indexing["tenants"][0])
    fresh_c = create_c(indexing, previous_c["catchup_id"])
    assert fresh_c.status_code == 202, fresh_c.text
    converge(indexing, generation)
    fresh_d = create_d(indexing, fresh_c.json()["catchup_id"], previous_d["validation_id"])
    assert fresh_d.status_code == 202, fresh_d.text
    assert finish_validation(indexing)["readiness_result"] == "passed"
    assert request_activation(indexing).status_code == 202
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    converge_item(indexing, UUID(generation["generation_id"]))
    assert_results(indexing, "recovered", "recovered catalog")
    assert_results(indexing, "canonical", None)


def test_legal_rollback_search_recreated_incarnation_parity(indexing):
    target, created, source = retained_target(indexing)
    deleted = accept(indexing, mutation("delete", created, event="retained-delete"))
    accept(
        indexing, mutation("recreate", deleted, event="retained-recreate", title="rollback catalog")
    )
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    converge_item(indexing, source)
    assert_results(indexing, "rollback", "rollback catalog")
    response, identifier = request_rollback(indexing, target["generation_id"])
    assert response.status_code == 202, response.text
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    converge_item(indexing, UUID(target["generation_id"]))
    assert_results(indexing, "rollback", "rollback catalog")
    assert_results(indexing, "canonical", None)


def test_identical_ids_and_text_are_tenant_isolated_and_search_is_tenant_wide(indexing):
    for index in (0, 1):
        accept(indexing, body(payload={"title": "identical catalog"}), index)
        assert publication(indexing, index, ["same-item"]).status_code == 202
        project_all(indexing, indexing["tenants"][index])
        bootstrap(indexing, index)
        assert_results(indexing, "identical", "identical catalog", index)
    tenant_wide = indexing["client"].get(
        "/v1/search?q=identical", headers={"Authorization": "Bearer " + indexing["other"]}
    )
    assert tenant_wide.status_code == 200 and len(tenant_wide.json()["items"]) == 1
    inaccessible = indexing["client"].get(
        "/v1/canonical/entities/item/same-item",
        headers={"Authorization": "Bearer " + indexing["other"]},
    )
    assert inaccessible.status_code == 404
    accept(indexing, mutation("delete", canonical(indexing), event="tenant-delete"))
    assert_results(indexing, "identical", None)
    assert_results(indexing, "identical", "identical catalog", 1)
    response = indexing["client"].get(
        "/v1/search?q=identical", headers={"Authorization": "Bearer " + indexing["other"]}
    )
    assert response.status_code == 200 and response.json() == {"items": []}


@pytest.mark.parametrize(
    "query,title",
    [("cafe\u0301", "Café"), ("كالا", "کالا"), ("۱۲۳", "123"), ("می رود", "می\u200cرود")],
)
def test_real_analyzer_unicode_behavior(indexing, query, title):
    accept(indexing, body(payload={"title": title}))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    project_all(indexing, indexing["tenants"][0])
    bootstrap(indexing)
    assert_results(indexing, query, title)


@pytest.mark.parametrize(
    "params",
    [
        [],
        [("q", "")],
        [("q", " ")],
        [("q", "x" * 257)],
        [("q", "x"), ("q", "y")],
        [("q", "x"), ("filter", "item_id:y")],
        [("q", "x"), ("cursor", "foreign")],
        [("q", "x"), ("tenant_id", "foreign")],
        [("q", "x"), ("generation", "foreign")],
        [("q", "x"), ("size", "100")],
    ],
)
def test_search_rejects_invalid_or_unsupported_contract(setup, params):
    response = setup["client"].get("/v1/search", params=params, headers=headers(setup))
    assert response.status_code == 400, response.text


def test_corrupt_engine_title_cannot_pass_current_canonical_visibility_proof(indexing):
    accept(indexing, body(payload={"title": "truth catalog"}))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    project_all(indexing, indexing["tenants"][0])
    generation = bootstrap(indexing)
    indexing["adapter"].request(
        "POST",
        f"/{index_name(generation)}/_update/{identity(indexing['tenants'][0], 'same-item')}",
        json={"doc": {"title": "corrupt catalog"}},
        params={"refresh": "true"},
    ).raise_for_status()
    assert_results(indexing, "corrupt", None)


@pytest.mark.parametrize("operation", ["replace", "patch"])
def test_concurrent_metadata_and_delete_serialize_with_one_cas_winner(setup, operation):
    created = accept(setup, body())
    values = [
        mutation(operation, created, event="metadata", title="new"),
        mutation("delete", created, event="delete"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: post(setup, value), values))
    assert sorted(response.status_code for response in responses) == [202, 409]
    assert canonical(setup)["result"]["head_revision"] == 2


def test_concurrent_distinct_creates_have_one_identity_winner(setup):
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda i: post(setup, body(event_id=f"create-{i}")), range(4)))
    assert sorted(response.status_code for response in responses) == [202, 409, 409, 409]
    assert canonical(setup)["result"]["head_revision"] == 1


def test_streamed_manifest_keeps_frozen_bytes_and_bounded_python_memory():
    records = [item("é", "Café"), item("آ", "کالا"), item("a", "x"), item("😀", "emoji")]
    assert ordered_manifest_digest(iter(sorted(records, key=lambda value: value["item_id"]))) == (
        len(records),
        manifest_digest(records),
    )
    tracemalloc.start()
    try:
        count, _ = ordered_manifest_digest(item(f"{i:06}", "x" * 1024) for i in range(100000))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count == 100000
    assert peak < 1024 * 1024, peak


def test_snapshot_streamed_completion_unicode_multibatch_retry_and_terminal_upload(snapshot_setup):
    values = [
        item(f"{prefix}-{i:03}", f"Café کالا {i}")
        for i in range(64)
        for prefix in ("é", "آ", "a", "😀")
    ]
    assert create(snapshot_setup).status_code == 202
    chunks = [values[i : i + 100] for i in range(0, len(values), 100)]
    for number in reversed(range(len(chunks))):
        assert put(snapshot_setup, number, chunks[number]).status_code == 202
    response = complete(snapshot_setup, len(chunks), len(values), expected(values))
    assert response.status_code == 202, response.text
    assert complete(snapshot_setup, len(chunks), len(values), expected(values)).status_code == 200
    assert put(snapshot_setup, len(chunks), [item("late")]).status_code == 409


def test_snapshot_completion_racing_late_upload_has_one_consistent_manifest(snapshot_setup):
    values = [item("first")]
    assert create(snapshot_setup).status_code == 202
    assert put(snapshot_setup, 0, values).status_code == 202
    with ThreadPoolExecutor(max_workers=2) as pool:
        completion = pool.submit(complete, snapshot_setup, 1, 1, expected(values))
        upload = pool.submit(put, snapshot_setup, 1, [item("late")])
        statuses = completion.result().status_code, upload.result().status_code
    assert statuses in ((202, 409), (409, 202)), statuses


def test_snapshot_apply_publication_search_converges_without_staging_leak(indexing):
    # Install only the existing snapshot fixture cleanup around the indexing fixture.
    try:
        generation = bootstrap(indexing)
        values = [item("same-item", "snapshot catalog")]
        ready(indexing, values)
        assert_results(indexing, "snapshot", None)
        assert request_apply(indexing).status_code == 202
        drain_apply(indexing)
        converge_item(indexing, generation)
        assert_results(indexing, "snapshot", None)
        checkpoint = (
            indexing["client"]
            .get("/v1/canonical/scopes/items/checkpoint", headers=headers(indexing))
            .json()
        )
        assert (
            publication(
                indexing,
                0,
                ["same-item"],
                publication_body(["same-item"], scope_epoch=checkpoint["scope_epoch"]),
            ).status_code
            == 202
        )
        converge_item(indexing, generation)
        assert_results(indexing, "snapshot", "snapshot catalog")
    finally:
        with indexing["admin"].begin() as connection:
            for table in ("snapshot_apply", "snapshot_item", "snapshot_chunk", "snapshot"):
                connection.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"),
                    {"tenant": indexing["tenants"][0]},
                )


@pytest.mark.parametrize("stage", ["before_commit", "after_commit", "after_engine_write"])
def test_sigkill_canonical_and_index_boundaries_converge(indexing, stage):
    generation = bootstrap(indexing)
    if stage == "after_engine_write":
        accept(indexing, body(payload={"title": "crash catalog"}))
        assert publication(indexing, 0, ["same-item"]).status_code == 202
        project_all(indexing, indexing["tenants"][0])
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("capability_parity_crash_probe.py"))],
        env={
            **os.environ,
            "PARITY_STAGE": stage,
            "PARITY_TOKEN": indexing["tokens"][0],
            "PARITY_TENANT": indexing["tenants"][0],
        },
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert process.returncode == -signal.SIGKILL, process.stderr
    if stage != "after_engine_write":
        response = post(indexing, body(payload={"title": "crash catalog"}))
        assert response.status_code == (202 if stage == "before_commit" else 200)
        assert publication(indexing, 0, ["same-item"]).status_code == 202
    else:
        with indexing["admin"].begin() as connection:
            connection.execute(
                text(
                    "UPDATE platform.index_work SET lease_until=clock_timestamp()-interval '1 second' WHERE tenant_id=:tenant AND state='processing'"
                ),
                {"tenant": indexing["tenants"][0]},
            )
    converge_item(indexing, generation)
    assert_results(indexing, "crash", "crash catalog")


@pytest.mark.parametrize(
    "corruption",
    ["title_array", "item_array", "boolean_revision", "duplicate", "wrong_id", "excess_hits"],
)
def test_invalid_engine_candidate_is_explicit_service_failure(indexing, monkeypatch, corruption):
    import httpx

    accept(indexing, body(payload={"title": "candidate catalog"}))
    assert publication(indexing, 0, ["same-item"]).status_code == 202
    project_all(indexing, indexing["tenants"][0])
    bootstrap(indexing)
    adapter = indexing["client"].app.state.search_engine
    request = adapter.request

    def corrupted(method, path, **kwargs):
        response = request(method, path, **kwargs)
        if path.endswith("/_search"):
            payload = response.json()
            hit = payload["hits"]["hits"][0]
            if corruption == "title_array":
                hit["_source"]["title"] = ["candidate catalog"]
            elif corruption == "item_array":
                hit["_source"]["item_id"] = ["same-item"]
            elif corruption == "boolean_revision":
                hit["_source"]["canonical_revision"] = True
            elif corruption == "wrong_id":
                hit["_id"] = "foreign"
            else:
                payload["hits"]["hits"] *= 2 if corruption == "duplicate" else 21
            return httpx.Response(200, json=payload)
        return response

    monkeypatch.setattr(adapter, "request", corrupted)
    response = get(indexing, 0, "candidate")
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "SEARCH_UNAVAILABLE"


def test_twenty_candidate_limit_and_equal_score_order_are_explicit(indexing):
    identifiers = [f"item-{i:02}" for i in reversed(range(25))]
    for identifier in identifiers:
        accept(
            indexing,
            body(
                event_id=identifier,
                entity={"type": "item", "id": identifier},
                payload={"title": "equal catalog"},
            ),
        )
    assert publication(indexing, 0, identifiers).status_code == 202
    project_all(indexing, indexing["tenants"][0])
    bootstrap(indexing)
    first = get(indexing, 0, "equal").json()
    assert [result["item_id"] for result in first["items"]] == sorted(identifiers)[:20]
    assert get(indexing, 0, "equal").json() == first
    assert set(first) == {"items"}
