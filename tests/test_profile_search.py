"""Real compiled-profile execution, canonical counts and durable continuation."""

import base64
import os
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from test_acceptance import body, post
from test_acceptance import setup as setup
from test_capability_parity import activate_managed, bootstrap, converge_item
from test_compiled_index_construction import request_index
from test_compiled_index_construction import take as take_construction
from test_generation_construction import construct
from test_generation_planning import create_plan
from test_generation_rollback import finish_rollback, request_rollback
from test_indexing import delete_fixture_indexes, finish_fixture_construction
from test_indexing import indexing as indexing
from test_lexical_registry import field, headers
from test_lexical_registry_activation import activate
from test_lexical_registry_compilation import compilation, compile_revision
from test_lexical_registry_persistence import publication as registry_publication
from test_lexical_registry_persistence import publish
from test_mutation_lifecycle import mutation
from test_plan_generation_activation import take_activation
from test_plan_generation_catchup import finish_catchup
from test_plan_generation_rebuild import make_rebuild_due, request_rebuild, take_rebuild
from test_plan_generation_validation import take_validation
from test_projection import projection as projection
from test_publication import publication, publication_body
from test_serving_baseline import baseline_request, capture, serving_analysis

from search_platform.configuration import compiled_index_construction
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing import plan_activation, rebuild, validation
from search_platform.indexing.document import identity
from search_platform.search.profile import _token, execute
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def search(fixture, value=None, index=0, token=None):
    return fixture["client"].post(
        "/v1/search",
        json=value or {"q": "shared", "size": 4, "facets": ["identifier"]},
        headers={"Authorization": "Bearer " + (token or fixture["tokens"][index])},
    )


def profile_fields(identifier_weight=10):
    return [
        field(weight=2),
        field(
            name="identifier",
            path="item_id",
            type="keyword",
            searchable=True,
            weight=identifier_weight,
            filterable=True,
            facetable=True,
            facet_bucket_limit=4,
            sortable=True,
        ),
    ]


def populated(fixture, *, identifier_weight=10, compiler_version="1.1"):
    for identifier, title in (("a", "shared item"), ("b", "shared item"), ("shared", "other")):
        response = post(
            fixture,
            body(
                event_id="create-" + identifier,
                entity={"type": "item", "id": identifier},
                payload={"title": title},
            ),
        )
        assert response.status_code == 202, response.text
    assert publication(fixture, 0, ["a", "b", "shared"]).status_code == 202
    previous = bootstrap(fixture)
    assert capture(fixture, baseline_request(fixture, previous)).status_code == 201
    value = registry_publication(
        fields=profile_fields(identifier_weight), pagination={"default_size": 2, "maximum_size": 4}
    )
    assert publish(fixture, value).status_code == 201
    assert activate(fixture).status_code == 201
    assert (
        compile_revision(fixture, compilation(compiler_version=compiler_version)).status_code == 201
    )
    assert serving_analysis(fixture).status_code == 201
    assert create_plan(fixture).status_code == 201
    target = construct(fixture).json()
    assert request_index(fixture).status_code == 202
    assert finish_fixture_construction(fixture, take_construction(fixture))
    assert request_rebuild(fixture).status_code == 202
    for _ in range(8):
        state = rebuild.process(
            fixture["worker"], take_rebuild(fixture), adapter=fixture["adapter"]
        )
        converge_item(fixture, UUID(target["generation_id"]))
        if state == "rebuilt":
            break
        make_rebuild_due(fixture)
    assert state == "rebuilt"
    activate_managed(fixture)
    return target


def replacement_profile(
    fixture,
    previous,
    weight,
    *,
    rebuild_batches=8,
    catchup_batches=16,
    validation_batches=20,
    converge=None,
    on_rebuilt=None,
    baseline_retry=False,
    resume_constructed=False,
):
    prefix = "/v1/lexical-registries/catalog-default/activation-intents/activation-2"
    path = prefix + "/generation-plans/plan-2/generation"
    if resume_constructed:
        response = fixture["client"].get(path, headers=headers(fixture))
        assert response.status_code == 200, response.text
        target = response.json()
        assert target["generation_plan_id"] == "plan-2" and target["state"] == "building"
        response = fixture["client"].get(path + "/compiled-index", headers=headers(fixture))
        assert response.status_code == 200 and response.json()["status"] == "completed", (
            response.text
        )
    else:
        # Baseline admission describes the still-supported fixed GET runtime. The
        # conservative planner requires a new physical generation for every change.
        baseline = capture(
            fixture,
            baseline_request(fixture, UUID(previous["generation_id"]), baseline_id="baseline-2"),
        )
        assert baseline.status_code == 201 or (
            baseline_retry and baseline.status_code == 200 and baseline.json()["duplicate"]
        ), baseline.text
        assert (
            publish(
                fixture,
                registry_publication(
                    revision=2,
                    expected=1,
                    fields=profile_fields(weight),
                    pagination={"default_size": 1 if weight == 10 else 2, "maximum_size": 4},
                ),
            ).status_code
            == 201
        )
        assert (
            activate(fixture, {"activation_id": "activation-2", "registry_revision": 2}).status_code
            == 201
        )
        assert (
            compile_revision(
                fixture, compilation("compilation-2", compiler_version="1.1"), revision=2
            ).status_code
            == 201
        )
        prefix = "/v1/lexical-registries/catalog-default/activation-intents/activation-2"
        analysis = fixture["client"].post(
            prefix + "/serving-compatibility-analyses",
            json={
                "analysis_id": "serving-analysis-2",
                "baseline_id": "baseline-2",
                "compilation_id": "compilation-2",
            },
            headers=headers(fixture),
        )
        assert analysis.status_code == 201, analysis.text
        assert (
            create_plan(
                fixture, "plan-2", "serving-analysis-2", activation_id="activation-2"
            ).status_code
            == 201
        )
        target = construct(fixture, activation_id="activation-2", plan_id="plan-2").json()

    def request(operation):
        response = fixture["client"].post(
            path + "/" + operation,
            json={},
            headers={**headers(fixture), "Idempotency-Key": "plan-2"},
        )
        assert response.status_code == 202 or (
            resume_constructed and response.status_code == 200 and response.json()["duplicate"]
        ), response.text

    if not resume_constructed:
        request("compiled-index")
        assert compiled_index_construction.process(
            fixture["worker"], fixture["adapter"], take_construction(fixture)
        )
    request("rebuild")
    state = "pending"
    if resume_constructed:
        response = fixture["client"].get(path + "/rebuild", headers=headers(fixture))
        assert response.status_code == 200, response.text
        state = response.json()["status"]
        if state != "rebuilt":
            make_rebuild_due(fixture)
    if state != "rebuilt":
        for _ in range(rebuild_batches):
            state = rebuild.process(
                fixture["worker"], take_rebuild(fixture), adapter=fixture["adapter"]
            )
            (converge or converge_item)(fixture, UUID(target["generation_id"]))
            if state == "rebuilt":
                break
            make_rebuild_due(fixture)
    assert state == "rebuilt"
    if on_rebuilt is not None:
        on_rebuilt()
    request("catch-up")
    assert finish_catchup(fixture, limit=catchup_batches) == "caught_up"
    request("validation")
    for _ in range(validation_batches):
        state = validation.process(fixture["worker"], fixture["adapter"], take_validation(fixture))
        result = fixture["client"].get(path + "/validation", headers=headers(fixture)).json()
        if result["status"] == "validated":
            break
    assert result["readiness_result"] == "passed", result
    return target, lambda: request("activation")


def cleanup_second_profile(fixture):
    # The new fixture has a second plan whose baseline references the first
    # managed generation. Remove this owned dependent before the shared fixture
    # removes its predecessor. Audit foreign keys remain enforced throughout.
    with fixture["admin"].begin() as connection:
        params = {"tenant": fixture["tenants"][0]}
        for table in ("indexed_search_session", "search_request_lease"):
            connection.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"), params
            )
        for table in (
            "generation_cleanup",
            "generation_abandonment",
            "generation_retirement",
            "generation_rollback",
        ):
            connection.execute(
                text(f"DELETE FROM platform.{table} WHERE tenant_id=:tenant"), params
            )
        for table in (
            "plan_generation_activation_attempt",
            "generation_activation",
            "generation_validation_attempt",
            "generation_catchup_attempt",
            "visibility_transition",
            "visibility_progress",
            "visibility_work",
            "index_transition",
            "index_progress",
            "index_work",
            "generation_rebuild_item",
            "generation_rebuild",
            "generation_index_construction",
            "generation_transition",
        ):
            connection.execute(
                text(f"""DELETE FROM platform.{table} t USING platform.search_generation g
              WHERE (t.placement_bucket,t.tenant_id,t.generation_id)=(g.placement_bucket,g.tenant_id,g.generation_id)
                AND g.tenant_id=:tenant AND g.generation_plan_id='plan-2'"""),
                params,
            )
        connection.execute(
            text(
                "DELETE FROM platform.search_generation WHERE tenant_id=:tenant AND generation_plan_id='plan-2'"
            ),
            params,
        )
        for table, column, identifier in (
            ("generation_plan", "plan_id", "plan-2"),
            ("serving_compatibility_analysis", "analysis_id", "serving-analysis-2"),
            ("serving_baseline", "baseline_id", "baseline-2"),
        ):
            connection.execute(
                text(
                    f"DELETE FROM platform.{table} WHERE tenant_id=:tenant AND {column}=:identifier"
                ),
                {**params, "identifier": identifier},
            )


@pytest.fixture
def transitioning_profile(indexing):
    try:
        yield indexing
    finally:
        with indexing["admin"].connect() as connection:
            generations = (
                connection.execute(
                    text(
                        "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND generation_plan_id='plan-2'"
                    ),
                    {"tenant": indexing["tenants"][0]},
                )
                .scalars()
                .all()
            )
        try:
            cleanup_second_profile(indexing)
        finally:
            delete_fixture_indexes(indexing["adapter"], generations)


@pytest.mark.parametrize("new_weight", [10, 0.1])
def test_incremental_rebuild_configuration_boundary_and_rollback(transitioning_profile, new_weight):
    indexing = transitioning_profile
    previous = populated(indexing)
    created = post(
        indexing,
        body(
            event_id="incremental-c",
            entity={"type": "item", "id": "c"},
            payload={"title": "shared item"},
        ),
    )
    assert created.status_code == 202
    assert (
        publication(
            indexing, 0, ["c"], value=publication_body(["c"], publication_id="publication-2")
        ).status_code
        == 202
    )
    converge_item(indexing, UUID(previous["generation_id"]))
    requests = [
        {"q": "shared", "size": 4, "facets": ["identifier"]},
    ] + [
        {
            "q": "shared",
            "size": 4,
            "facets": ["identifier"],
            "sort": {"field": "identifier", "direction": direction},
            "filters": [{"field": "identifier", "operator": "in", "value": ["a", "c"]}],
        }
        for direction in ("asc", "desc")
    ]
    before = [search(indexing, request).json() for request in requests]
    cursor_request = {"q": "shared", "size": 1}
    cursor = search(indexing, cursor_request).json()["next_cursor"]
    target, request_activation = replacement_profile(indexing, previous, new_weight)
    assert [search(indexing, request).json() for request in requests] == before
    request_activation()
    assert (
        plan_activation.process(indexing["worker"], indexing["adapter"], take_activation(indexing))
        == "active"
    )
    after = [search(indexing, request).json() for request in requests]
    for original, rebuilt in zip(before, after, strict=True):
        assert (
            original["facets"] == rebuilt["facets"]
            and original["item_total"] == rebuilt["item_total"]
        )
        if new_weight == 10 or original is not before[0]:
            assert original["items"] == rebuilt["items"]
        assert rebuilt["generation_id"] == target["generation_id"]
    assert after[0]["items"][0]["item_id"] == ("shared" if new_weight == 10 else "a")
    assert search(indexing, {**cursor_request, "cursor": cursor}).status_code == (
        200 if indexing["client"].app.state.settings.search_indexed_enabled else 409
    )
    rollback_request, identifier = request_rollback(indexing, previous["generation_id"])
    assert rollback_request.status_code == 202, rollback_request.text
    assert finish_rollback(indexing, identifier)["status"] == "rolled_back"
    assert [search(indexing, request).json() for request in requests] == before
    assert search(indexing, {**cursor_request, "cursor": cursor}).status_code == (
        200 if indexing["client"].app.state.settings.search_indexed_enabled else 409
    )


@pytest.mark.parametrize("weight,first", [(10, "shared"), (0.1, "a")])
@pytest.mark.parametrize("compiler_version", ["1.0", "1.1"])
def test_durable_weighted_fields_ranking_and_legacy_get_compatibility(
    indexing, weight, first, compiler_version
):
    target = populated(indexing, identifier_weight=weight, compiler_version=compiler_version)
    result = search(indexing)
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["items"][0]["item_id"] == first
    assert value["item_total"] == 3 and value["total_relation"] == "exact"
    assert value["compiled_semantic_digest"] == target["compiled_semantic_digest"]
    assert (
        value["total_scope"] == "canonical_verified_pit_matches" and value["total_unit"] == "item"
    )
    assert value["facet_metadata"]["identifier"] == {
        "scope": "canonical_verified_pit_matches",
        "unit": "item",
        "relation": "eq",
        "complete": True,
    }
    assert value["facets"]["identifier"] == [
        {"value": name, "count": 1} for name in ("a", "b", "shared")
    ]
    legacy = indexing["client"].get("/v1/search", params={"q": "shared"}, headers=headers(indexing))
    assert [item["item_id"] for item in legacy.json()["items"]] == ["a", "b"]


@pytest.mark.parametrize(
    "operator,value,expected",
    [
        ("equals", "a", ["a"]),
        ("in", ["a", "b", "a"], ["a", "b"]),
        ("exists", True, ["a", "b", "shared"]),
        ("exists", False, []),
    ],
)
def test_configured_filters_sort_and_facet_counts(indexing, operator, value, expected):
    populated(indexing)
    request = {
        "q": "shared",
        "size": 4,
        "filters": [{"field": "identifier", "operator": operator, "value": value}],
        "sort": {"field": "identifier", "direction": "asc"},
        "facets": ["identifier"],
    }
    result = search(indexing, request)
    assert result.status_code == 200, result.text
    assert [item["item_id"] for item in result.json()["items"]] == expected
    assert result.json()["item_total"] == len(expected)
    assert result.json()["facets"]["identifier"] == [
        {"value": name, "count": 1} for name in expected
    ]
    request["sort"]["direction"] = "desc"
    assert [item["item_id"] for item in search(indexing, request).json()["items"]] == list(
        reversed(expected)
    )


@pytest.mark.parametrize(
    "change",
    [
        {"filters": [{"field": "tenant_id", "operator": "equals", "value": "x"}]},
        {"filters": [{"field": "identifier", "operator": "range", "value": 1}]},
        {"filters": [{"field": "identifier", "operator": "exists", "value": 1}]},
        {"filters": [{"field": "identifier", "operator": "equals", "value": True}]},
        {"facets": ["title"]},
        {"sort": {"field": "title", "direction": "asc"}},
        {"size": 5},
        {"query": {"match_all": {}}},
    ],
)
def test_unknown_fields_operators_types_and_profile_limits_reject(indexing, change):
    populated(indexing)
    response = search(indexing, {"q": "shared", **change})
    assert response.status_code == 400, response.text


def test_pages_are_durable_opaque_replayable_and_context_bound(indexing):
    populated(indexing)
    request = {
        "q": "shared",
        "size": 1,
        "facets": ["identifier"],
        "sort": {"field": "identifier", "direction": "asc"},
    }
    first = search(indexing, request)
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert cursor and "pit" not in cursor and "shared" not in cursor
    second = search(indexing, {**request, "cursor": cursor})
    assert second.status_code == 200, second.text
    assert search(indexing, {**request, "cursor": cursor}).json() == second.json()
    third = search(indexing, {**request, "cursor": second.json()["next_cursor"]})
    assert third.status_code == 200 and third.json()["next_cursor"] is None
    assert [response.json()["items"][0]["item_id"] for response in (first, second, third)] == [
        "a",
        "b",
        "shared",
    ]
    for change in (
        {"q": "other"},
        {"facets": []},
        {"size": 2},
        {"filters": [{"field": "identifier", "operator": "equals", "value": "a"}]},
        {"sort": {"field": "identifier", "direction": "desc"}},
    ):
        assert search(indexing, {**request, **change, "cursor": cursor}).status_code == 400
    assert search(indexing, {**request, "cursor": cursor}, index=1).status_code in (400, 409)
    assert (
        search(indexing, {**request, "cursor": cursor}, token=indexing["other"]).status_code == 400
    )
    assert (
        search(
            indexing, {**request, "cursor": cursor[:-1] + ("a" if cursor[-1] != "a" else "b")}
        ).status_code
        == 400
    )
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(text("SELECT count(*) FROM platform.search_cursor")).scalar_one()
            == 1
        )
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.search_cursor SET expires_at=created_at+interval '1 microsecond' WHERE tenant_id=:t"
            ),
            {"t": indexing["tenants"][0]},
        )
    assert search(indexing, {**request, "cursor": cursor}).status_code == 410


def test_stale_canonical_hits_cannot_contribute_to_facets_or_cursors(indexing):
    target = populated(indexing)
    first = search(indexing, {"q": "shared", "size": 1}).json()
    current = (
        indexing["client"].get("/v1/canonical/entities/item/b", headers=headers(indexing)).json()
    )
    revision = {
        "entity": current["entity"],
        "result": {
            "head_revision": current["head_revision"],
            "domain_revision": current["domains"][0]["revision"],
        },
    }
    deleted = mutation("delete", revision, event="delete-b")
    deleted["entity"] = {"type": "item", "id": "b"}
    assert post(indexing, deleted).status_code == 202
    stale = search(indexing, {"q": "shared", "size": 1, "cursor": first["next_cursor"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "SEARCH_CURSOR_STALE"
    result = search(indexing)
    assert result.status_code == 200, result.text
    assert result.json()["item_total"] == 2
    assert result.json()["facets"]["identifier"] == [
        {"value": name, "count": 1} for name in ("a", "shared")
    ]
    # The stale engine record remains present; canonical authority excluded it.
    hit = indexing["adapter"].mget(
        UUID(target["generation_id"]), [identity(indexing["tenants"][0], "b")]
    )[0]
    assert hit["found"] and hit["_source"]["lifecycle"] == "active"


def test_uncompiled_generation_rejects_profile_execution(indexing):
    bootstrap(indexing)
    assert search(indexing).status_code == 409


def test_publishing_a_new_registry_does_not_mutate_serving_weights(indexing):
    populated(indexing)
    before = search(indexing).json()
    assert (
        publish(indexing, registry_publication(2, 1, fields=profile_fields(0.1))).status_code == 201
    )
    assert search(indexing).json() == before


def test_same_tenant_other_source_search_and_private_cursor_rls(indexing):
    populated(indexing)
    response = search(indexing, token=indexing["other"])
    assert response.status_code == 200 and response.json()["item_total"] == 3
    search(indexing, {"q": "shared", "size": 1})
    claims = verify_bearer("Bearer " + indexing["other"], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        assert (
            connection.execute(text("SELECT count(*) FROM platform.search_cursor")).scalar_one()
            == 0
        )
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("""SELECT relrowsecurity AND relforcerowsecurity
          FROM pg_class WHERE oid='platform.search_cursor'::regclass""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT has_table_privilege('search_worker',
          'platform.search_cursor','SELECT')""")
        ).scalar_one()
        assert not connection.execute(
            text("""SELECT EXISTS(SELECT FROM pg_class c,
          LATERAL aclexplode(c.relacl) a WHERE c.oid='platform.search_cursor'::regclass
          AND a.grantee=0)""")
        ).scalar_one()


def test_cursor_rejects_serving_authority_change(indexing):
    populated(indexing)
    request = {"q": "shared", "size": 1}
    cursor = search(indexing, request).json()["next_cursor"]
    with indexing["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.search_generation SET state='retained',version=version+1,
              retained_at=clock_timestamp()
          WHERE tenant_id=:t AND state='active'"""),
            {"t": indexing["tenants"][0]},
        )
    result = search(indexing, {**request, "cursor": cursor})
    assert result.status_code == 409 and result.json()["error"]["code"] == "SEARCH_CURSOR_STALE"


def test_request_bytes_are_bounded_before_parsing(setup):
    response = setup["client"].post("/v1/search", content=b" " * 16385, headers=headers(setup))
    assert response.status_code == 413


def test_parallel_cursor_replay_keeps_one_session(indexing):
    populated(indexing)
    request = {"q": "shared", "size": 1}
    cursor = search(indexing, request).json()["next_cursor"]
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda _: execute(
                    indexing["runtime"],
                    indexing["adapter"],
                    indexing["settings"],
                    claims,
                    ProfileSearchRequest(**request, cursor=cursor),
                ).model_dump(),
                range(4),
            )
        )
    assert all(result == results[0] for result in results)
    with indexing["admin"].connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM platform.search_cursor WHERE tenant_id=:t"),
                {"t": indexing["tenants"][0]},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("stage", ["before_session_commit", "after_session_commit"])
def test_sigkill_session_commit_boundary(indexing, stage):
    populated(indexing)
    nonce = base64.urlsafe_b64encode(b"\x01" * 32).decode().rstrip("=")
    process = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("profile_search_crash_probe.py"))],
        env={
            **os.environ,
            "PROFILE_TOKEN": indexing["tokens"][0],
            "PROFILE_CRASH_STAGE": stage,
            "PROFILE_NONCE": nonce,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == -signal.SIGKILL, process.stderr
    with indexing["admin"].connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM platform.search_cursor WHERE tenant_id=:t"),
            {"t": indexing["tenants"][0]},
        ).scalar_one() == (stage == "after_session_commit")
    assert search(indexing).status_code == 200
    resumed = search(
        indexing, {"q": "shared", "size": 1, "cursor": _token(nonce, 1, indexing["settings"])}
    )
    assert resumed.status_code == (200 if stage == "after_session_commit" else 400)


def test_cursor_release_is_owner_fenced_and_preserves_replay_until_closed(indexing):
    populated(indexing)
    request = {"q": "shared", "size": 1}
    cursor = search(indexing, request).json()["next_cursor"]
    path = "/v1/search/cursors/release"

    def close(token, value=cursor):
        return indexing["client"].post(
            path, json={"cursor": value}, headers={"Authorization": "Bearer " + token}
        )

    assert indexing["client"].post(path, json={"cursor": cursor}).status_code == 401
    assert close(indexing["tokens"][1]).status_code == 404
    assert close(indexing["other"]).status_code == 404
    assert close(indexing["tokens"][0], "invalid").status_code == 400
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])
    with authenticated_transaction(indexing["runtime"], claims) as (connection, _):
        # The existing expiry policy still prevents broad early deletion.
        assert (
            connection.execute(
                text("DELETE FROM platform.search_cursor RETURNING token_hash")
            ).all()
            == []
        )
    second = search(indexing, {**request, "cursor": cursor})
    assert second.status_code == 200
    assert search(indexing, {**request, "cursor": cursor}).json() == second.json()
    assert close(indexing["tokens"][0], second.json()["next_cursor"]).status_code == 204
    assert close(indexing["tokens"][0]).status_code == 404
    with indexing["runtime"].connect() as connection:
        assert connection.execute(
            text("SELECT current_setting('app.release_cursor_hash',true)")
        ).scalar_one() in (None, "")
    assert search(indexing, {**request, "cursor": cursor}).status_code == 400
    # Release reclaimed the private session; subsequent searches work normally.
    assert search(indexing, request).status_code == 200


def test_cursor_release_reclaims_capacity_without_raising_the_quota(indexing):
    populated(indexing)
    request = {"q": "shared", "size": 1}
    cursors = [search(indexing, request).json()["next_cursor"] for _ in range(16)]
    assert search(indexing, request).status_code == 429
    assert (
        indexing["client"]
        .post(
            "/v1/search/cursors/release",
            json={"cursor": cursors[0]},
            headers={"Authorization": "Bearer " + indexing["tokens"][0]},
        )
        .status_code
        == 204
    )
    assert search(indexing, request).status_code == 200
    assert search(indexing, request).status_code == 429


def test_concurrent_session_quota_is_bounded(indexing):
    from search_platform.contracts.errors import AcceptanceError

    populated(indexing)
    for _ in range(15):
        assert search(indexing, {"q": "shared", "size": 1}).status_code == 200
    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])

    def attempt(_):
        try:
            execute(
                indexing["runtime"],
                indexing["adapter"],
                indexing["settings"],
                claims,
                ProfileSearchRequest(q="shared", size=1),
            )
            return 200
        except AcceptanceError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(attempt, range(4)))
    assert sorted(statuses) == [200, 429, 429, 429]


def test_concurrent_expired_cursor_cleanup_on_budget_held_connections(indexing):
    from threading import Barrier

    from sqlalchemy import event

    from search_platform.search.admission import budget

    populated(indexing)
    assert search(indexing, {"q": "shared", "size": 1}).json()["next_cursor"]
    with indexing["admin"].begin() as connection:
        connection.execute(
            text(
                "UPDATE platform.search_cursor SET created_at=clock_timestamp()-interval '3 seconds', expires_at=clock_timestamp()-interval '1 second' "
                "WHERE tenant_id=:tenant"
            ),
            {"tenant": indexing["tenants"][0]},
        )
    barrier = Barrier(2)
    isolation_levels = []

    def before_lock(connection, cursor, statement, parameters, context, executemany):
        if (
            "pg_advisory_xact_lock(hashtextextended" in statement
            and isinstance(parameters, dict)
            and str(parameters.get("key", "")).startswith("search-cursor:")
        ):
            isolation_levels.append(
                connection.execute(text("SHOW transaction_isolation")).scalar_one()
            )
            barrier.wait(timeout=10)

    claims = verify_bearer("Bearer " + indexing["tokens"][0], indexing["settings"])

    def attempt(_):
        with budget(indexing["runtime"], claims) as connection:
            return execute(
                connection,
                indexing["adapter"],
                indexing["settings"],
                claims,
                ProfileSearchRequest(q="shared", size=1),
            )

    event.listen(indexing["runtime"], "before_cursor_execute", before_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, range(2)))
    finally:
        event.remove(indexing["runtime"], "before_cursor_execute", before_lock)
    assert isolation_levels == ["read committed", "read committed"]
    assert all(result.next_cursor and result.item_total == 3 for result in results)
    assert results[0].next_cursor != results[1].next_cursor


def test_candidate_overflow_is_explicit_and_reclaims_the_owned_pit(indexing, monkeypatch):
    import json

    target = populated(indexing)
    tenant = indexing["tenants"][0]
    document = indexing["adapter"].mget(UUID(target["generation_id"]), [identity(tenant, "a")])[0][
        "_source"
    ]
    for offset in range(0, 1001, 100):
        lines = []
        for number in range(offset, min(1001, offset + 100)):
            item_id = "overflow-" + str(number)
            lines.append(
                json.dumps(
                    {
                        "index": {
                            "_index": target["physical_index"],
                            "_id": identity(tenant, item_id),
                        }
                    }
                )
            )
            lines.append(json.dumps({**document, "item_id": item_id}))
        response = indexing["adapter"].request(
            "POST",
            "/_bulk",
            content="\n".join(lines) + "\n",
            headers={"Content-Type": "application/x-ndjson"},
        )
        assert response.status_code == 200 and not response.json()["errors"]
    indexing["adapter"].refresh(target["physical_index"])
    serving_adapter = indexing["client"].app.state.search_engine
    original = serving_adapter.request
    closed = []

    def observe(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "DELETE" and path == "/_search/point_in_time":
            closed.append(response.json())
        return response

    monkeypatch.setattr(serving_adapter, "request", observe)
    result = search(indexing)
    assert result.status_code == 429 and result.json()["error"]["code"] == "SEARCH_ADMISSION_LIMIT"
    assert len(closed) == 1 and all(pit["successful"] for pit in closed[0]["pits"])


@pytest.mark.parametrize("corruption", ["timeout", "shard_loss", "bad_order", "foreign_hit"])
def test_engine_corruption_fails_closed_and_reclaims_owned_pit(indexing, monkeypatch, corruption):
    import httpx

    populated(indexing)
    adapter = indexing["client"].app.state.search_engine
    original = adapter.request
    closed = []

    def corrupt(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "DELETE" and path == "/_search/point_in_time":
            closed.append(response.json())
        if method == "POST" and path == "/_search":
            payload = response.json()
            if corruption == "timeout":
                payload["timed_out"] = True
            elif corruption == "shard_loss":
                payload["_shards"]["successful"] = 0
            elif corruption == "bad_order":
                payload["hits"]["hits"][0]["sort"][-1] = "wrong"
            else:
                payload["hits"]["hits"][0]["_source"]["tenant_id"] = indexing["tenants"][1]
            return httpx.Response(200, json=payload)
        return response

    monkeypatch.setattr(adapter, "request", corrupt)
    response = search(indexing)
    assert response.status_code == 503 and response.json()["error"]["code"] == "SEARCH_UNAVAILABLE"
    assert len(closed) == 1 and all(pit["successful"] for pit in closed[0]["pits"])


def test_facet_value_window_labels_incomplete_enumeration(indexing):
    target = populated(indexing)
    for identifier in ("c", "d"):
        assert (
            post(
                indexing,
                body(
                    event_id="facet-" + identifier,
                    entity={"type": "item", "id": identifier},
                    payload={"title": "shared item"},
                ),
            ).status_code
            == 202
        )
    assert (
        publication(
            indexing,
            0,
            ["c", "d"],
            value=publication_body(["c", "d"], publication_id="publication-2"),
        ).status_code
        == 202
    )
    converge_item(indexing, UUID(target["generation_id"]))
    response = search(indexing).json()
    assert response["item_total"] == 5 and len(response["facets"]["identifier"]) == 4
    assert response["facet_metadata"]["identifier"]["complete"] is False
    assert all(bucket["count"] == 1 for bucket in response["facets"]["identifier"])


def test_complete_page_traversal_across_engine_batches(indexing):
    target = populated(indexing)
    identifiers = ["batch-" + str(number).zfill(3) for number in range(100)]
    for identifier in identifiers:
        response = post(
            indexing,
            body(
                event_id="create-" + identifier,
                entity={"type": "item", "id": identifier},
                payload={"title": "shared item"},
            ),
        )
        assert response.status_code == 202, response.text
    assert (
        publication(
            indexing,
            0,
            identifiers,
            value=publication_body(identifiers, publication_id="publication-2"),
        ).status_code
        == 202
    )
    converge_item(indexing, UUID(target["generation_id"]))
    request = {
        "q": "shared",
        "size": 4,
        "sort": {"field": "identifier", "direction": "asc"},
        "facets": ["identifier"],
    }
    seen = []
    for _ in range(26):
        response = search(indexing, request)
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["item_total"] == 103
        assert value["facet_metadata"]["identifier"]["complete"] is False
        seen.extend(item["item_id"] for item in value["items"])
        if value["next_cursor"] is None:
            break
        request["cursor"] = value["next_cursor"]
    assert seen == sorted(["a", "b", "shared", *identifiers]) and len(set(seen)) == 103
