import math

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from test_acceptance import setup as setup_fixture

from search_platform.contracts.lexical_registry import LexicalRegistryCandidate

setup = setup_fixture


def headers(fixture, index=0):
    return {"Authorization": f"Bearer {fixture['tokens'][index]}"}


def field(**changes):
    value = {
        "name": "title",
        "path": "title",
        "type": "text",
        "searchable": True,
        "weight": 1.0,
    }
    value.update(changes)
    return value


def candidate(**changes):
    value = {
        "schema_version": "1.0",
        "registry_id": "catalog-default",
        "revision": 1,
        "surface": "catalog",
        "fields": [field()],
        "pagination": {"mode": "cursor", "default_size": 20, "maximum_size": 100},
    }
    value.update(changes)
    return value


def preview(fixture, value=None, index=0):
    return fixture["client"].post(
        "/v1/lexical-registries/preview",
        json=candidate() if value is None else value,
        headers=headers(fixture, index),
    )


def test_minimal_registry_normalizes_defaults_and_returns_digest(setup):
    value = candidate(fields=[field(weight=None)], pagination={})
    response = preview(setup, value)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["fields"][0]["weight"] == 1.0
    assert result["fields"][0]["lexical_mode"] == "analyzed"
    assert result["pagination"] == {
        "mode": "cursor",
        "default_size": 20,
        "maximum_size": 100,
    }
    assert result["registry_digest"].startswith("sha256:")
    assert result["persistent"] is False


def test_multiple_searchable_fields_and_valid_bounded_weights(setup):
    response = preview(
        setup,
        candidate(
            fields=[
                field(weight=3.5),
                field(
                    name="identifier",
                    path="item_id",
                    type="keyword",
                    searchable=True,
                    weight=0.25,
                    filterable=True,
                ),
            ]
        ),
    )
    assert response.status_code == 200, response.text
    fields = {entry["name"]: entry for entry in response.json()["fields"]}
    assert fields["title"]["weight"] == 3.5
    assert fields["identifier"]["weight"] == 0.25
    assert fields["identifier"]["lexical_mode"] == "exact"


@pytest.mark.parametrize("weight", [-1, 0, 10.1])
def test_invalid_weight_is_rejected(setup, weight):
    response = preview(setup, candidate(fields=[field(weight=weight)]))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "SCHEMA_VALIDATION_FAILED"


@pytest.mark.parametrize("weight", [math.inf, -math.inf, math.nan])
def test_non_finite_weight_is_rejected_by_the_public_contract(weight):
    with pytest.raises(ValidationError):
        LexicalRegistryCandidate.model_validate(candidate(fields=[field(weight=weight)]))


@pytest.mark.parametrize(
    "fields",
    [
        [field(), field()],
        [field(), field(name="alias")],
    ],
)
def test_duplicate_logical_name_or_path_is_rejected(setup, fields):
    assert preview(setup, candidate(fields=fields)).status_code == 400


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "boolean"},
        {"path": "tenant_id"},
        {"path": "item_id", "type": "text"},
        {"path": "title", "type": "text", "filterable": True},
        {"path": "title", "type": "text", "facetable": True},
        {"path": "title", "type": "text", "sortable": True},
        {"searchable": False, "weight": 1.0},
    ],
)
def test_unknown_path_type_and_unsupported_capability_combinations_are_rejected(setup, changes):
    assert preview(setup, candidate(fields=[field(**changes)])).status_code == 400


def test_keyword_filter_facet_and_sort_capabilities_are_explicit_and_bounded(setup):
    value = field(
        name="identifier",
        path="item_id",
        type="keyword",
        searchable=False,
        weight=None,
        filterable=True,
        facetable=True,
        facet_bucket_limit=25,
        sortable=True,
    )
    result = preview(setup, candidate(fields=[field(), value])).json()["fields"][0]
    assert result == {
        "name": "identifier",
        "path": "item_id",
        "type": "keyword",
        "searchable": False,
        "lexical_mode": "disabled",
        "weight": None,
        "filterable": True,
        "filter_operators": ["equals", "in", "exists"],
        "facetable": True,
        "facet_bucket_limit": 25,
        "sortable": True,
        "sort_directions": ["asc", "desc"],
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"facet_bucket_limit": 1},
        {"facetable": True, "facet_bucket_limit": 51},
    ],
)
def test_invalid_facet_configuration_is_rejected(setup, changes):
    value = field(
        name="identifier",
        path="item_id",
        type="keyword",
        searchable=False,
        weight=None,
        **changes,
    )
    assert preview(setup, candidate(fields=[field(), value])).status_code == 400


@pytest.mark.parametrize(
    "pagination",
    [
        {"mode": "offset", "default_size": 20, "maximum_size": 100},
        {"mode": "cursor", "default_size": 101, "maximum_size": 100},
        {"mode": "cursor", "default_size": 20, "maximum_size": 101},
        {"mode": "cursor", "default_size": 50, "maximum_size": 25},
    ],
)
def test_invalid_or_excessive_pagination_is_rejected(setup, pagination):
    assert preview(setup, candidate(pagination=pagination)).status_code == 400


def test_equivalent_field_order_normalizes_to_identical_output_and_digest(setup):
    title = field(weight=2)
    identifier = field(
        name="identifier",
        path="item_id",
        type="keyword",
        searchable=True,
        weight=1,
        filterable=True,
    )
    first = preview(setup, candidate(fields=[title, identifier])).json()
    second = preview(setup, candidate(fields=[identifier, title])).json()
    assert first == second
    assert [entry["name"] for entry in first["fields"]] == ["identifier", "title"]


def test_arbitrary_opensearch_fragments_and_undeclared_references_are_rejected(setup):
    for extra in (
        {"query": {"script": "danger"}},
        {"mappings": {"dynamic": True}},
        {"sort_fields": ["private_revision"]},
        {"analyzer": "arbitrary"},
    ):
        assert preview(setup, candidate(**extra)).status_code == 400


def test_preview_has_no_persistent_side_effects(setup):
    with setup["admin"].connect() as connection:
        before = connection.execute(
            text("SELECT count(*) FROM platform.mutation_journal WHERE tenant_id=:tenant"),
            {"tenant": setup["tenants"][0]},
        ).scalar_one()
    assert preview(setup).status_code == 200
    with setup["admin"].connect() as connection:
        after = connection.execute(
            text("SELECT count(*) FROM platform.mutation_journal WHERE tenant_id=:tenant"),
            {"tenant": setup["tenants"][0]},
        ).scalar_one()
    assert after == before


def test_overlapping_registry_identity_is_tenant_scoped_and_caller_cannot_override(setup):
    first = preview(setup).json()
    second = preview(setup, index=1).json()
    assert first["registry_id"] == second["registry_id"]
    assert first["registry_digest"] == second["registry_digest"]
    assert first["tenant_id"] == setup["tenants"][0]
    assert second["tenant_id"] == setup["tenants"][1]
    assert preview(setup, candidate(tenant_id=setup["tenants"][1])).status_code == 400


def test_revoked_source_and_missing_authentication_are_rejected(setup):
    with setup["admin"].begin() as connection:
        connection.execute(
            text("UPDATE platform.source_registration SET active=false WHERE tenant_id=:tenant"),
            {"tenant": setup["tenants"][0]},
        )
    assert preview(setup).status_code == 401
    assert (
        setup["client"].post("/v1/lexical-registries/preview", json=candidate()).status_code == 401
    )


def test_invalid_preview_returns_bounded_structured_errors(setup):
    response = preview(setup, candidate(fields=[field(weight=-1), field(weight=-2)]))
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "SCHEMA_VALIDATION_FAILED"
    assert 1 <= len(error["field_errors"]) <= 16


def test_openapi_exposes_closed_versioned_preview_contract(setup):
    schema = setup["client"].get("/openapi.json").json()
    operation = schema["paths"]["/v1/lexical-registries/preview"]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LexicalRegistryCandidate"
    }
    candidate_schema = schema["components"]["schemas"]["LexicalRegistryCandidate"]
    assert candidate_schema["additionalProperties"] is False
    pagination = schema["components"]["schemas"]["PaginationPolicy"]
    assert pagination["properties"]["maximum_size"]["maximum"] == 100
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LexicalRegistryPreview"
    }
