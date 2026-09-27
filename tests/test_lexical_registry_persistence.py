from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup_fixture
from test_lexical_registry import candidate, field, headers, preview

setup = setup_fixture


def publication(revision=1, expected=None, publication_id=None, **candidate_changes):
    return {
        "publication_id": publication_id or f"registry-publication-{revision}",
        "expected_head_revision": expected,
        "candidate": candidate(revision=revision, **candidate_changes),
    }


def publish(fixture, value=None, index=0, registry_id="catalog-default"):
    body = publication() if value is None else value
    return fixture["client"].post(
        f"/v1/lexical-registries/{registry_id}/revisions",
        json=body,
        headers={
            **headers(fixture, index),
            "Idempotency-Key": body["publication_id"],
        },
    )


def read_revision(fixture, revision, index=0, registry_id="catalog-default"):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/revisions/{revision}",
        headers=headers(fixture, index),
    )


def read_head(fixture, index=0, registry_id="catalog-default"):
    return fixture["client"].get(
        f"/v1/lexical-registries/{registry_id}/head",
        headers=headers(fixture, index),
    )


def changed_fields(weight=2.0):
    return [field(weight=weight)]


def test_first_publication_is_normalized_durable_and_matches_preview(setup):
    value = publication(
        fields=[
            field(weight=2),
            field(
                name="identifier",
                path="item_id",
                type="keyword",
                searchable=False,
                weight=None,
                filterable=True,
                facetable=True,
                sortable=True,
            ),
        ],
        pagination={},
    )
    expected_preview = preview(setup, value["candidate"])
    response = publish(setup, value)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["duplicate"] is False
    assert result["semantic_digest"] == expected_preview.json()["registry_digest"]
    assert result["normalized_configuration"]["fields"][0]["name"] == "identifier"
    assert result["normalized_configuration"]["pagination"]["maximum_size"] == 100
    assert result["schema_version"] == "1.0"
    assert result["principal_id"] and result["source_id"] == "source"

    recovered = read_revision(setup, 1)
    assert recovered.status_code == 200
    assert recovered.json() == {key: value for key, value in result.items() if key != "duplicate"}
    assert read_head(setup).json()["semantic_digest"] == result["semantic_digest"]
    with setup["admin"].connect() as connection:
        row = connection.execute(
            text("""SELECT semantic_digest,normalized_configuration->>'schema_version'
              FROM platform.lexical_registry_revision
              WHERE tenant_id=:tenant AND registry_id='catalog-default' AND revision=1"""),
            {"tenant": setup["tenants"][0]},
        ).one()
    assert row == (result["semantic_digest"], "1.0")


def test_second_revision_advances_head_and_prior_revision_is_immutable(setup):
    first = publish(setup).json()
    second = publish(
        setup,
        publication(2, 1, fields=changed_fields(), publication_id="registry-publication-2"),
    )
    assert second.status_code == 201, second.text
    assert read_head(setup).json()["revision"] == 2
    assert read_revision(setup, 1).json()["semantic_digest"] == first["semantic_digest"]
    assert read_revision(setup, 2).json()["semantic_digest"] == second.json()["semantic_digest"]
    with pytest.raises(DBAPIError):
        with setup["runtime"].begin() as connection:
            connection.execute(
                text("SELECT set_config('app.tenant_id',:tenant,true)"),
                {"tenant": setup["tenants"][0]},
            )
            connection.execute(
                text("""UPDATE platform.lexical_registry_revision SET revision=9
                  WHERE registry_id='catalog-default' AND revision=1""")
            )


def test_exact_retry_is_idempotent_but_identity_reuse_is_not(setup):
    value = publication()
    first = publish(setup, value)
    retry = publish(setup, value)
    assert first.status_code == 201 and retry.status_code == 200
    assert retry.json()["duplicate"] is True
    assert retry.json()["semantic_digest"] == first.json()["semantic_digest"]
    conflict = publish(
        setup, publication(fields=changed_fields(), publication_id=value["publication_id"])
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.lexical_registry_revision WHERE tenant_id=:tenant"
                ),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("value", [publication(1, 1), publication(2, None)])
def test_first_publication_requires_explicit_absent_head_and_revision_one(setup, value):
    response = publish(setup, value)
    assert response.status_code == 409
    assert read_head(setup).status_code == 404


@pytest.mark.parametrize(
    ("value", "code"),
    [
        (publication(2, None, fields=changed_fields()), "REGISTRY_HEAD_CONFLICT"),
        (publication(3, 1, fields=changed_fields()), "REVISION_SEQUENCE_CONFLICT"),
        (
            publication(1, 1, publication_id="lower-revision", fields=changed_fields()),
            "REVISION_SEQUENCE_CONFLICT",
        ),
        (publication(2, 1), "NO_SEMANTIC_CHANGE"),
    ],
)
def test_stale_gap_lower_and_semantic_noop_publications_are_rejected(setup, value, code):
    assert publish(setup).status_code == 201
    response = publish(setup, value)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == code
    assert read_head(setup).json()["revision"] == 1
    assert read_revision(setup, 2).status_code == 404


def test_invalid_candidate_and_path_mismatch_leave_no_partial_state(setup):
    invalid = publication(fields=[field(weight=-1)])
    assert publish(setup, invalid).status_code == 400
    mismatch = publish(setup, publication(), registry_id="other-registry")
    assert mismatch.status_code == 400
    assert read_head(setup).status_code == 404
    with setup["admin"].connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM platform.lexical_registry_revision WHERE tenant_id=:tenant"
                ),
                {"tenant": setup["tenants"][0]},
            ).scalar_one()
            == 0
        )


def test_concurrent_writers_get_one_success_and_public_cas_recovery(setup):
    assert publish(setup).status_code == 201
    candidates = [
        publication(2, 1, publication_id="writer-a", fields=changed_fields(2)),
        publication(2, 1, publication_id="writer-b", fields=changed_fields(3)),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: publish(setup, value), candidates))
    assert sorted(response.status_code for response in responses) == [201, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert loser.json()["error"]["code"] == "REGISTRY_HEAD_CONFLICT"
    recovered = read_head(setup).json()
    assert recovered["revision"] == 2
    third = publish(
        setup,
        publication(3, 2, publication_id="writer-b-rebased", fields=changed_fields(4)),
    )
    assert third.status_code == 201
    assert read_head(setup).json()["revision"] == 3


def test_concurrent_first_publication_is_race_safe(setup):
    candidates = [
        publication(1, None, publication_id="first-a", fields=changed_fields(2)),
        publication(1, None, publication_id="first-b", fields=changed_fields(3)),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: publish(setup, value), candidates))
    assert sorted(response.status_code for response in responses) == [201, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert loser.json()["error"]["code"] == "REGISTRY_HEAD_CONFLICT"
    assert read_head(setup).json()["revision"] == 1
    with setup["admin"].connect() as connection:
        counts = connection.execute(
            text("""SELECT
              (SELECT count(*) FROM platform.lexical_registry_revision WHERE tenant_id=:tenant),
              (SELECT count(*) FROM platform.lexical_registry_head WHERE tenant_id=:tenant)"""),
            {"tenant": setup["tenants"][0]},
        ).one()
    assert counts == (1, 1)


def test_tenant_namespaces_overlap_and_foreign_reads_are_nondisclosing(setup):
    first = publish(setup)
    second = publish(setup, index=1)
    assert first.status_code == second.status_code == 201
    assert first.json()["tenant_id"] != second.json()["tenant_id"]
    assert first.json()["registry_id"] == second.json()["registry_id"]
    assert first.json()["revision"] == second.json()["revision"] == 1
    assert read_revision(setup, 1, index=0).json()["tenant_id"] == setup["tenants"][0]
    assert read_revision(setup, 1, index=1).json()["tenant_id"] == setup["tenants"][1]

    foreign_registry = "tenant-a-only"
    assert publish(setup, publication(), registry_id=foreign_registry).status_code == 400
    foreign_value = publication()
    foreign_value["candidate"]["registry_id"] = foreign_registry
    assert publish(setup, foreign_value, registry_id=foreign_registry).status_code == 201
    assert read_revision(setup, 1, index=1, registry_id=foreign_registry).status_code == 404
    assert read_head(setup, index=1, registry_id=foreign_registry).status_code == 404


def test_forced_rls_and_non_bypass_roles(setup):
    assert publish(setup, index=1).status_code == 201
    with setup["runtime"].begin() as connection:
        connection.execute(
            text("SELECT set_config('app.tenant_id',:tenant,true)"),
            {"tenant": setup["tenants"][0]},
        )
        foreign_updates = connection.execute(
            text("""UPDATE platform.lexical_registry_head SET published_at=clock_timestamp()
              WHERE tenant_id=:foreign AND registry_id='catalog-default'"""),
            {"foreign": setup["tenants"][1]},
        ).rowcount
    assert foreign_updates == 0
    with setup["admin"].connect() as connection:
        forced = connection.execute(
            text("""SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
              FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='platform'
                AND c.relname IN ('lexical_registry_revision','lexical_registry_head')
              ORDER BY c.relname""")
        ).all()
        roles = connection.execute(
            text("""SELECT rolname,rolsuper,rolbypassrls FROM pg_roles
              WHERE rolname IN ('search_app','search_worker') ORDER BY rolname""")
        ).all()
    assert forced == [
        ("lexical_registry_head", True, True),
        ("lexical_registry_revision", True, True),
    ]
    assert [role.rolname for role in roles] == ["search_app", "search_worker"]
    assert all(not role.rolsuper and not role.rolbypassrls for role in roles)


def test_publication_has_no_generation_opensearch_or_search_side_effect(setup):
    tenant = setup["tenants"][0]
    with setup["admin"].connect() as connection:
        before = connection.execute(
            text("SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        ).scalar_one()
    indices_before = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_before = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert publish(setup).status_code == 201
    with setup["admin"].connect() as connection:
        after = connection.execute(
            text("SELECT count(*) FROM platform.search_generation WHERE tenant_id=:tenant"),
            {"tenant": tenant},
        ).scalar_one()
    indices_after = (
        setup["client"]
        .app.state.search_engine.request("GET", "/_cat/indices", params={"format": "json"})
        .json()
    )
    search_after = setup["client"].get(
        "/v1/search", params={"q": "anything"}, headers=headers(setup)
    )
    assert before == after == 0
    assert indices_after == indices_before
    assert search_after.status_code == search_before.status_code
    assert search_after.json() == search_before.json()


def test_future_schema_authentication_and_tenant_override_are_rejected(setup):
    future = publication()
    future["candidate"]["schema_version"] = "2.0"
    assert publish(setup, future).status_code == 400
    override = publication()
    override["candidate"]["tenant_id"] = setup["tenants"][1]
    assert publish(setup, override).status_code == 400
    assert (
        setup["client"]
        .post("/v1/lexical-registries/catalog-default/revisions", json=publication())
        .status_code
        == 401
    )


def test_openapi_exposes_publication_revision_head_and_cas_contract(setup):
    schema = setup["client"].get("/openapi.json").json()
    paths = schema["paths"]
    publication_path = paths["/v1/lexical-registries/{registry_id}/revisions"]["post"]
    assert "409" in publication_path["responses"]
    assert paths["/v1/lexical-registries/{registry_id}/revisions/{revision}"]["get"]
    assert paths["/v1/lexical-registries/{registry_id}/head"]["get"]
    components = schema["components"]["schemas"]
    assert components["LexicalRegistryCandidate"]["additionalProperties"] is False
    request = components["LexicalRegistryPublicationRequest"]
    assert request["additionalProperties"] is False
    assert "tenant_id" not in request["properties"]
    assert "normalized_configuration" in components["LexicalRegistryRevisionResponse"]["properties"]
