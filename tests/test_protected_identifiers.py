"""Explicit identifier intent, legacy compatibility and disposable real-engine evidence."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from search_platform.configuration.contextual_facets import compile_policy
from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import (
    compile_registry,
    compiled_digest,
)
from search_platform.contracts.contextual_facets import ContextualFacetPolicy, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate
from search_platform.contracts.profile_search import ProfileSearchRequest, ProtectedIdentifier
from search_platform.indexing.compiled_index import construction_body
from search_platform.indexing.document import canonical_json
from search_platform.search.contextual_facets import resolve, scoped_query
from search_platform.search.profile import compile_query
from search_platform.search.protected_identifiers import identifier_constraints

TENANT = "p2-protected-identifiers-test"


def _artifact():
    fields = [
        {"name": "title", "path": "title", "type": "text", "searchable": True},
        *[
            {
                "name": name,
                "path": path,
                "type": "keyword",
                "searchable": True,
                "filterable": True,
            }
            for name, path in (
                ("identifier", "item_id"),
                ("sku", "identifiers"),
                ("model", "model_id"),
            )
        ],
        {"name": "brand", "path": "brand_id", "type": "keyword", "filterable": True},
        {
            "name": "category",
            "path": "category_direct_ids",
            "type": "keyword",
            "filterable": True,
        },
        {"name": "model_name", "path": "model_name", "type": "text", "searchable": True},
        {
            "name": "seller",
            "path": "offers.seller_id",
            "type": "keyword",
            "searchable": True,
            "filterable": True,
        },
        {
            "name": "capacity",
            "path": "attributes.numeric_scaled",
            "type": "long",
            "attribute_key": "capacity",
            "attribute_unit": "GB",
            "attribute_scale": 0,
            "filterable": True,
        },
        {
            "name": "size",
            "path": "attributes.value_ids",
            "type": "keyword",
            "attribute_key": "size",
            "filterable": True,
        },
    ]
    candidate = LexicalRegistryCandidate.model_validate(
        {"schema_version": "1.0", "registry_id": "p2-identifiers", "revision": 1, "fields": fields}
    )
    return compile_registry(normalize(candidate), "1.1")


def _selection(field="sku", value="SKU-001/A.2"):
    return ProtectedIdentifier(field=field, value=value)


@pytest.mark.parametrize("contract", [ProfileSearchRequest, ContextualFirst])
def test_empty_policy_preserves_prechange_request_serialized_bytes(contract):
    frozen = {
        ProfileSearchRequest: (
            '{"q":"كابل ۰۰۱","filters":[],"facets":[],"sort":null,"size":null,'
            '"cursor":null,"grouping":"none","currency":null,"amount_scale":null}'
        ),
        ContextualFirst: (
            '{"q":"كابل ۰۰۱","filters":[],"sort":null,"size":null,"grouping":"none",'
            '"currency":null,"amount_scale":null,"category_scopes":[],"profile_id":null,'
            '"facet_groups":null,"explore_facets":false}'
        ),
    }
    for kwargs in ({}, {"protected_identifiers": []}):
        request = contract(q="كابل ۰۰۱", **kwargs)
        assert request.protected_identifiers == []
        assert request.model_dump_json().encode() == frozen[contract].encode()
        assert "protected_identifiers" not in request.model_dump(mode="json")


def test_empty_policy_preserves_frozen_query_bodies_sizes_and_cursor_fingerprints():
    fixtures = json.loads(
        Path(__file__)
        .with_name("fixtures")
        .joinpath("p2_normalization_compatibility.json")
        .read_text()
    )
    for fixture in fixtures["fixtures"].values():
        for version, expected in fixture["versions"].items():
            if "error" in expected:
                continue
            artifact = compile_registry(
                normalize(LexicalRegistryCandidate.model_validate(fixture["candidate"])), version
            )
            for query in expected["queries"]:
                for kwargs in ({}, {"protected_identifiers": []}):
                    result = compile_query(
                        artifact,
                        ProfileSearchRequest(q=query["q"], **kwargs),
                        "normalization-baseline-tenant",
                    )
                    assert (
                        canonical_json(result[0]).encode() == canonical_json(query["body"]).encode()
                    )
                    assert result[1:] == (query["size"], query["fingerprint"])


@pytest.mark.parametrize("contract", [ProfileSearchRequest, ContextualFirst])
def test_identifier_count_and_distinct_field_boundaries(contract):
    values = [{"field": "field_" + str(i), "value": "001"} for i in range(8)]
    assert len(contract(q="query", protected_identifiers=values).protected_identifiers) == 8
    for invalid in (
        values + [{"field": "ninth", "value": "001"}],
        [{"field": "sku", "value": "001"}, {"field": "sku", "value": "001"}],
        [{"field": "sku", "value": "001"}, {"field": "sku", "value": "002"}],
        None,
        {"field": "sku", "value": "001"},
    ):
        with pytest.raises(ValidationError):
            contract(q="query", protected_identifiers=invalid)


@pytest.mark.parametrize("value", [None, True, 1, 1.0, [], {}, "", "x" * 129, "\ud800"])
def test_protected_identifier_rejects_nonstring_empty_overlong_and_invalid_unicode(value):
    with pytest.raises(ValidationError):
        _selection(value=value)


def test_protected_identifier_rejects_every_ascii_control_character():
    for codepoint in [*range(32), 127]:
        for raw in (chr(codepoint) + "SKU", "SKU" + chr(codepoint), "SKU" + chr(codepoint) + "001"):
            with pytest.raises(ValidationError):
                _selection(value=raw)


@pytest.mark.parametrize("field", ["", "SKU", "sku.id", "sku-id", "x" * 65, 1, None])
def test_protected_identifier_requires_a_logical_field_name(field):
    with pytest.raises(ValidationError):
        _selection(field=field)


@pytest.mark.parametrize("contract", [ProfileSearchRequest, ContextualFirst])
def test_request_and_selection_shapes_are_closed_and_have_no_mode_override(contract):
    with pytest.raises(ValidationError):
        contract(
            q="query", protected_identifiers=[{"field": "sku", "value": "001", "mode": "fuzzy"}]
        )
    with pytest.raises(ValidationError):
        contract(q="query", protected_identifiers=[{"field": "sku", "value": "001"}], mode="exact")


@pytest.mark.parametrize(
    "value",
    [
        "SKU-001/A.2_+",
        "sku-001/a.2_+",
        "001",
        "1",
        "۰۰۱",
        "٠٠١",
        "كابل-ي",
        "کابل-ی",
        "Café",
        "Cafe\u0301",
        "  SKU-001  ",
        "\u200c",
        "x" * 128,
    ],
)
def test_request_and_term_constraints_preserve_exact_input_bytes(value):
    request = ProfileSearchRequest(q="query", protected_identifiers=[_selection(value=value)])
    selection = request.protected_identifiers[0]
    assert selection.value.encode() == value.encode()
    assert request.model_dump(mode="json")["protected_identifiers"] == [
        {"field": "sku", "value": value}
    ]
    assert identifier_constraints(_artifact(), request.protected_identifiers) == [
        {"term": {"identifiers": value}}
    ]


@pytest.mark.parametrize(
    "name,path", [("identifier", "item_id"), ("sku", "identifiers"), ("model", "model_id")]
)
def test_only_registered_identity_paths_are_selected_by_their_logical_names(name, path):
    artifact = _artifact()
    assert identifier_constraints(artifact, [_selection(name)]) == [{"term": {path: "SKU-001/A.2"}}]
    field = next(f for f in artifact.registry_fields if f.name == name)
    field.name = "merchant_code"
    assert identifier_constraints(artifact, [_selection("merchant_code")]) == [
        {"term": {path: "SKU-001/A.2"}}
    ]
    with pytest.raises(AcceptanceError) as raised:
        identifier_constraints(artifact, [_selection(name)])
    assert raised.value.status == 400
    assert raised.value.error.code == "INVALID_PROTECTED_IDENTIFIER"


@pytest.mark.parametrize("searchable,filterable", [(True, False), (False, True)])
def test_identity_fields_can_be_declared_for_search_or_filter_without_extra_capabilities(
    searchable, filterable
):
    candidate = LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": "identity-capabilities",
            "revision": 1,
            "fields": [
                {"name": "title", "path": "title", "type": "text", "searchable": True},
                {
                    "name": "sku",
                    "path": "identifiers",
                    "type": "keyword",
                    "searchable": searchable,
                    "filterable": filterable,
                },
            ],
        }
    )
    artifact = compile_registry(normalize(candidate), "1.1")
    assert identifier_constraints(artifact, [_selection()]) == [
        {"term": {"identifiers": "SKU-001/A.2"}}
    ]


@pytest.mark.parametrize(
    "name",
    [
        "unknown",
        "identifiers",
        "title",
        "brand",
        "category",
        "model_name",
        "seller",
        "capacity",
        "size",
    ],
)
def test_unknown_analyzed_and_nonidentity_selectors_fail_closed(name):
    with pytest.raises(AcceptanceError) as raised:
        compile_query(
            _artifact(),
            ProfileSearchRequest(q="phone", protected_identifiers=[_selection(name)]),
            TENANT,
        )
    assert raised.value.status == 400
    assert raised.value.error.code == "INVALID_PROTECTED_IDENTIFIER"


@pytest.mark.parametrize(
    "changes",
    [
        {"indexed_type": "text"},
        {"lexical_mode": "analyzed"},
        {"lexical_mode": "disabled", "searchable": False, "filterable": False},
    ],
)
def test_selector_checks_compiled_type_mode_and_capability(changes):
    artifact = _artifact()
    field = next(f for f in artifact.registry_fields if f.name == "sku")
    for name, value in changes.items():
        setattr(field, name, value)
    with pytest.raises(AcceptanceError) as raised:
        identifier_constraints(artifact, [_selection()])
    assert raised.value.error.code == "INVALID_PROTECTED_IDENTIFIER"


def test_explicit_selections_are_conjoined_with_tenant_lifecycle_and_typed_filters():
    request = ProfileSearchRequest(
        q="A15 128 GB M",
        protected_identifiers=[_selection("model", "A15"), _selection("sku", "SKU-001")],
        filters=[
            {"field": "capacity", "operator": "equals", "value": 128},
            {"field": "size", "operator": "equals", "value": "M"},
        ],
    )
    body, _, _ = compile_query(_artifact(), request, TENANT)
    root = body["query"]["bool"]
    assert root["minimum_should_match"] == 0
    for term in (
        {"tenant_id": TENANT},
        {"lifecycle": "active"},
        {"searchable": True},
        {"model_id": "A15"},
        {"identifiers": "SKU-001"},
    ):
        assert {"term": term} in root["filter"]
    nested = [c["nested"] for c in root["filter"] if "nested" in c]
    assert len(nested) == 2
    assert all(c["path"] == "attributes" for c in nested)
    selectors = [c["query"]["bool"]["filter"] for c in nested]
    assert [
        {"term": {"attributes.key": "capacity"}},
        {"term": {"attributes.kind": "numeric"}},
        {"term": {"attributes.unit": "GB"}},
        {"term": {"attributes.numeric_scale": 0}},
        {"term": {"attributes.numeric_scaled": 128}},
    ] in selectors
    assert [
        {"term": {"attributes.key": "size"}},
        {"term": {"attributes.kind": "categorical"}},
        {"term": {"attributes.value_ids": "M"}},
    ] in selectors


def test_no_identifier_or_numeric_intent_is_guessed_from_query_text():
    body, _, _ = compile_query(_artifact(), ProfileSearchRequest(q="A15 128GB M SKU-001"), TENANT)
    assert body["query"]["bool"]["minimum_should_match"] == 1
    assert sorted(body["query"]["bool"]["filter"], key=canonical_json) == sorted(
        [
            {"term": {"tenant_id": TENANT}},
            {"term": {"lifecycle": "active"}},
            {"term": {"searchable": True}},
        ],
        key=canonical_json,
    )


def test_protection_does_not_bypass_invalid_blank_queries_or_other_profile_filters():
    for kwargs in (
        {"q": " \t\n"},
        {"q": "phone", "filters": [{"field": "unknown", "operator": "equals", "value": "x"}]},
        {"q": "phone", "filters": [{"field": "capacity", "operator": "equals", "value": "128"}]},
    ):
        with pytest.raises(AcceptanceError) as raised:
            compile_query(
                _artifact(),
                ProfileSearchRequest(**kwargs, protected_identifiers=[_selection()]),
                TENANT,
            )
        assert raised.value.error.code == "INVALID_SEARCH_REQUEST"


def test_fingerprints_bind_raw_identifier_values_and_ignore_selection_order():
    artifact = _artifact()
    base = {
        "q": "phone",
        "protected_identifiers": [_selection("model", "A15"), _selection("sku", "001")],
    }
    first = compile_query(artifact, ProfileSearchRequest(**base), TENANT)
    reversed_policy = {
        **base,
        "protected_identifiers": list(reversed(base["protected_identifiers"])),
    }
    assert compile_query(artifact, ProfileSearchRequest(**reversed_policy), TENANT) == first
    fingerprints = {first[2]}
    for value in ("1", "۰۰۱", "٠٠١", " 001 ", "002"):
        changed = {
            **base,
            "protected_identifiers": [_selection("model", "A15"), _selection("sku", value)],
        }
        fingerprints.add(compile_query(artifact, ProfileSearchRequest(**changed), TENANT)[2])
    assert len(fingerprints) == 6
    assert compile_query(artifact, ProfileSearchRequest(q="phone"), TENANT)[2] not in fingerprints


def test_contextual_resolution_preserves_policy_for_scoped_search_and_saved_requests():
    artifact = _artifact()
    policy = ContextualFacetPolicy.model_validate(
        {
            "schema_version": "1.0",
            "compilation_id": "p2-identifiers",
            "compiled_semantic_digest": compiled_digest(artifact),
            "revision": 1,
            "global_facets": [],
            "scopes": [],
            "default_global_facets": [],
        }
    )
    bundle = compile_policy(policy, artifact)
    request = ContextualFirst(
        q="Cafe\u0301", protected_identifiers=[_selection(value="  Cafe\u0301  ")]
    )
    profile, normalized, _, _ = resolve(artifact, bundle, request)
    assert profile.protected_identifiers == request.protected_identifiers
    assert normalized["protected_identifiers"] == [{"field": "sku", "value": "  Cafe\u0301  "}]
    restored = ContextualFirst.model_validate(normalized)
    restored_profile, restored_normalized, _, _ = resolve(artifact, bundle, restored)
    body = scoped_query(artifact, profile, TENANT, bundle, normalized)
    assert scoped_query(artifact, restored_profile, TENANT, bundle, restored_normalized) == body
    assert body["query"]["bool"]["minimum_should_match"] == 0
    assert {"term": {"identifiers": "  Cafe\u0301  "}} in body["query"]["bool"]["filter"]


@pytest.fixture(scope="module")
def live_identifier_index():
    """Create and remove only this fixture's marked loopback index."""
    url = os.environ.get("PERSIAN_NORMALIZATION_OPENSEARCH_URL")
    if not url:
        pytest.skip("Set PERSIAN_NORMALIZATION_OPENSEARCH_URL for real identifier engine tests")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("http", "https")
        or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        pytest.fail("Identifier integration tests require a credential-free loopback engine origin")
    password = os.environ.get("OPENSEARCH_PASSWORD")
    if not password:
        pytest.fail("OPENSEARCH_PASSWORD is required when identifier integration tests are enabled")
    verify = os.environ.get("PERSIAN_NORMALIZATION_VERIFY_CERTS", "true").lower()
    if verify not in ("true", "false"):
        pytest.fail("PERSIAN_NORMALIZATION_VERIFY_CERTS must be true or false")
    artifact = _artifact()
    owner = uuid4().hex
    name = "sp-p2-protected-identifiers-" + owner
    with httpx.Client(
        base_url=url.rstrip("/"),
        auth=(os.environ.get("OPENSEARCH_USERNAME", "admin"), password),
        verify=verify == "true",
        timeout=5,
        trust_env=False,
    ) as client:
        try:
            response = client.put(
                "/" + name, json=construction_body(artifact, {"p2_identifier_owner": owner})
            )
            response.raise_for_status()
            assert response.json().get("acknowledged") is True
            yield client, name, artifact
        finally:
            ownership = client.get(f"/{name}/_mapping")
            if ownership.status_code != 404:
                ownership.raise_for_status()
                assert (
                    ownership.json()[name]["mappings"]["_meta"].get("p2_identifier_owner") == owner
                )
                deleted = client.delete("/" + name)
                deleted.raise_for_status()
                assert deleted.json().get("acknowledged") is True
                assert client.head("/" + name).status_code == 404


def _index(live, item_id, **fields):
    client, name, _ = live
    document = {
        "schema_version": "catalog-index-v2",
        "tenant_id": TENANT,
        "item_id": item_id,
        "incarnation": str(uuid4()),
        "canonical_revision": 1,
        "projection_revision": 1,
        "projection_hash": "sha256:" + "0" * 64,
        "lifecycle": "active",
        "searchable": True,
        "title": "گوشی common",
        **fields,
    }
    response = client.post(f"/{name}/_doc", params={"refresh": "true"}, json=document)
    response.raise_for_status()


def _search(live, q, protected=(), filters=()):
    client, name, artifact = live
    request = ProfileSearchRequest(
        q=q, protected_identifiers=list(protected), filters=list(filters)
    )
    body, _, _ = compile_query(artifact, request, TENANT)
    response = client.post(f"/{name}/_search", json={**body, "size": 100})
    response.raise_for_status()
    payload = response.json()
    assert payload.get("timed_out") is False
    assert payload["_shards"]["failed"] == 0
    return {hit["_source"]["item_id"] for hit in payload["hits"]["hits"]}


def test_live_exact_model_and_sku_do_not_fall_back_to_similar_text(live_identifier_index):
    live = live_identifier_index
    _index(live, "phone-a15", model_id="A15", identifiers=["PHONE-001"], title="گوشی A15 A15s")
    _index(live, "phone-a15s", model_id="A15s", identifiers=["PHONE-001S"], title="گوشی A15 A15s")
    assert {"phone-a15", "phone-a15s"} <= _search(live, "A15")
    assert _search(live, "A15s", [_selection("model", "A15")]) == {"phone-a15"}
    assert _search(live, "A15", [_selection("model", "A15s")]) == {"phone-a15s"}
    assert _search(live, "گوشی A15", [_selection("sku", "PHONE-00")]) == set()
    assert (
        _search(live, "A15", [_selection("model", "A15"), _selection("sku", "PHONE-001S")]) == set()
    )
    assert _search(live, "no lexical matching words", [_selection("identifier", "phone-a15")]) == {
        "phone-a15"
    }


def test_live_identifiers_retain_script_case_punctuation_zeros_and_raw_unicode(
    live_identifier_index,
):
    live = live_identifier_index
    values = [
        "EXACT-001/A.2",
        "exact-001/a.2",
        "EXACT-1/A.2",
        "EXACT001A2",
        "EXACT-۰۰۱/A.2",
        "EXACT-٠٠١/A.2",
        "EXACT-كابل-ي",
        "EXACT-کابل-ی",
        "EXACT-Café",
        "EXACT-Cafe\u0301",
        "  EXACT-001/A.2  ",
    ]
    for i, value in enumerate(values):
        _index(live, "raw-identifier-" + str(i), identifiers=[value])
    for i, value in enumerate(values):
        assert _search(live, value, [_selection(value=value)]) == {"raw-identifier-" + str(i)}, (
            value
        )
    for absent in ("EXACT-0001/A.2", "EXACT-001/A2", "EXACT-کابل-ي"):
        assert _search(live, "common", [_selection(value=absent)]) == set(), absent


def test_live_protected_identity_cannot_bypass_tenant_lifecycle_or_eligibility(
    live_identifier_index,
):
    live = live_identifier_index
    for suffix, overrides in (
        ("eligible", {}),
        ("other-tenant", {"tenant_id": "other-tenant"}),
        ("inactive", {"lifecycle": "inactive"}),
        ("unsearchable", {"searchable": False}),
    ):
        _index(live, "isolation-" + suffix, identifiers=["ISOLATION-001"], **overrides)
    assert _search(live, "unmatched words", [_selection(value="ISOLATION-001")]) == {
        "isolation-eligible"
    }


def _capacity(value=128, **overrides):
    return {
        "key": "capacity",
        "kind": "numeric",
        "numeric_scaled": value,
        "unit": "GB",
        "numeric_scale": 0,
        **overrides,
    }


def test_live_capacity_matches_one_attribute_with_the_declared_key_kind_unit_and_scale(
    live_identifier_index,
):
    live = live_identifier_index
    examples = {
        "correct": [_capacity()],
        "wrong-value": [_capacity(256)],
        "wrong-unit": [_capacity(unit="GiB")],
        "wrong-scale": [_capacity(numeric_scale=1)],
        "wrong-key": [_capacity(key="memory")],
        "wrong-kind": [_capacity(kind="text")],
        "cross-attribute": [_capacity(256), _capacity(key="memory")],
        "cross-unit": [_capacity(256), _capacity(unit="GiB")],
    }
    for suffix, attributes in examples.items():
        _index(live, "capacity-" + suffix, model_id="CAPACITY-A15", attributes=attributes)
    filters = [{"field": "capacity", "operator": "equals", "value": 128}]
    assert _search(live, "A15 128 GB", [_selection("model", "CAPACITY-A15")], filters) == {
        "capacity-correct"
    }
    filters = [{"field": "capacity", "operator": "range", "value": {"gte": 128, "lte": 128}}]
    assert _search(live, "unmatched words", [_selection("model", "CAPACITY-A15")], filters) == {
        "capacity-correct"
    }


def test_live_categorical_size_is_conjoined_with_identifier_and_capacity(live_identifier_index):
    live = live_identifier_index
    for suffix, size, capacity in (
        ("correct", {"key": "size", "kind": "categorical", "value_ids": ["M"]}, 128),
        ("wrong-size", {"key": "size", "kind": "categorical", "value_ids": ["L"]}, 128),
        ("wrong-key", {"key": "garment_size", "kind": "categorical", "value_ids": ["M"]}, 128),
        ("wrong-kind", {"key": "size", "kind": "text", "value_ids": ["M"]}, 128),
        ("wrong-capacity", {"key": "size", "kind": "categorical", "value_ids": ["M"]}, 256),
    ):
        _index(live, "size-" + suffix, model_id="SIZE-A15", attributes=[_capacity(capacity), size])
    filters = [
        {"field": "size", "operator": "equals", "value": "M"},
        {"field": "capacity", "operator": "equals", "value": 128},
    ]
    assert _search(live, "A15 128GB M", [_selection("model", "SIZE-A15")], filters) == {
        "size-correct"
    }
