"""Frozen analyzer compatibility, identity boundaries and optional real-engine evidence."""

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest

from search_platform.configuration.lexical_registry import normalize
from search_platform.configuration.lexical_registry_compilation import (
    compile_registry,
    compiled_digest,
)
from search_platform.contracts.acceptance import ItemMetadata, ItemPatch
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.compiled_index import construction_body, contract_digest
from search_platform.indexing.document import canonical_json, convert, mapping
from search_platform.search.normalization import (
    analyzer_spec,
    compiled_character_filter,
    legacy_analysis,
    normalize_query_text,
)
from search_platform.search.profile import compile_query

COMPATIBILITY = json.loads(
    Path(__file__).with_name("fixtures").joinpath("p2_normalization_compatibility.json").read_text()
)
TOKEN_FILTERS = [
    "lowercase",
    "decimal_digit",
    "arabic_normalization",
    "persian_normalization",
]
TENANT = "p2-normalization-test"


def _digest(value):
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _artifact(*, rich=False, version="1.1"):
    fields = [
        {"name": "title", "path": "title", "type": "text", "searchable": True},
        {
            "name": "identifier",
            "path": "item_id",
            "type": "keyword",
            "searchable": True,
            "filterable": True,
        },
    ]
    if rich:
        fields.extend(
            [
                {"name": "description", "path": "description", "type": "text", "searchable": True},
                {
                    "name": "material",
                    "path": "attributes.text",
                    "attribute_key": "material",
                    "type": "text",
                    "searchable": True,
                },
                {
                    "name": "sku",
                    "path": "identifiers",
                    "type": "keyword",
                    "searchable": True,
                    "filterable": True,
                },
                {
                    "name": "model",
                    "path": "model_id",
                    "type": "keyword",
                    "searchable": True,
                    "filterable": True,
                },
            ]
        )
    candidate = LexicalRegistryCandidate.model_validate(
        {
            "schema_version": "1.0",
            "registry_id": "p2-normalization",
            "revision": 1,
            "fields": fields,
        }
    )
    return compile_registry(normalize(candidate), version)


@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_fixed_index_mapping_and_analysis_are_byte_identical_to_prechange_capture(version):
    expected = COMPATIBILITY["fixed_mappings"][version]
    body = mapping(UUID(COMPATIBILITY["generation"]), version)
    assert canonical_json(body).encode() == canonical_json(expected["body"]).encode()
    assert _digest(body) == expected["body_hash"]
    assert body["mappings"]["_meta"]["mapping_hash"] == expected["mapping_hash_meta"]
    assert legacy_analysis(version) == expected["body"]["settings"]["analysis"]


@pytest.mark.parametrize("fixture_name", sorted(COMPATIBILITY["fixtures"]))
@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_compilation_construction_and_query_fingerprints_preserve_frozen_evidence(
    fixture_name, version
):
    fixture = COMPATIBILITY["fixtures"][fixture_name]
    normalized = normalize(LexicalRegistryCandidate.model_validate(fixture["candidate"]))
    assert normalized.model_dump(mode="json") == fixture["normalized"]
    expected = fixture["versions"][version]
    if "error" in expected:
        with pytest.raises(AcceptanceError) as raised:
            compile_registry(normalized, version)
        assert raised.value.error.model_dump(mode="json") == expected["error"]
        return
    artifact = compile_registry(normalized, version)
    assert (
        canonical_json(artifact.model_dump(mode="json")).encode()
        == canonical_json(expected["artifact"]).encode()
    )
    assert compiled_digest(artifact) == expected["artifact_digest"]
    assert contract_digest(artifact) == expected["index_contract_digest"]
    body = construction_body(artifact, expected["ownership"])
    assert canonical_json(body).encode() == canonical_json(expected["constructed_body"]).encode()
    assert _digest(body) == expected["constructed_mapping_hash"]
    for query in expected["queries"]:
        actual, size, fingerprint = compile_query(
            artifact, ProfileSearchRequest(q=query["q"]), "normalization-baseline-tenant"
        )
        assert canonical_json(actual).encode() == canonical_json(query["body"]).encode()
        assert (size, fingerprint) == (query["size"], query["fingerprint"])


@pytest.mark.parametrize(
    ("version", "name", "char_filter"),
    [("1.0", "catalog_text_v1", "zwnj_space"), ("1.1", "catalog_text_v2", "zwnj_space_v2")],
)
def test_versioned_analysis_has_frozen_filter_order_and_fresh_mutable_values(
    version, name, char_filter
):
    expected = {
        "name": name,
        "char_filters": [char_filter],
        "tokenizer": "standard",
        "token_filters": TOKEN_FILTERS,
    }
    first = analyzer_spec(version)
    assert first.model_dump() == expected
    first.name = "changed"
    first.char_filters.append("changed")
    first.token_filters.reverse()
    assert analyzer_spec(version).model_dump() == expected

    legacy = legacy_analysis(version)
    frozen_legacy = canonical_json(legacy)
    legacy["analyzer"][name]["filter"].append("changed")
    legacy["char_filter"]["zwnj_space"]["mappings"].clear()
    assert canonical_json(legacy_analysis(version)) == frozen_legacy

    char_definition = compiled_character_filter(char_filter)
    expected_rule = "\u200c=>\u0020" if version == "1.0" else r"\u200c=>\u0020"
    assert char_definition == {"type": "mapping", "mappings": [expected_rule]}
    char_definition["mappings"].append("changed")
    assert compiled_character_filter(char_filter)["mappings"] == [expected_rule]


@pytest.mark.parametrize("version", ["", "1.2", "2.0", "future"])
def test_unknown_policy_versions_are_rejected(version):
    with pytest.raises(ValueError, match="Unsupported analyzer version"):
        analyzer_spec(version)
    with pytest.raises(ValueError, match="Unsupported analyzer version"):
        legacy_analysis(version)
    with pytest.raises(ValueError, match="Unsupported analyzer version"):
        mapping(uuid4(), version)
    with pytest.raises(AcceptanceError) as raised:
        _artifact(version=version)
    assert raised.value.error.code == "COMPILER_INPUT_UNSUPPORTED"


def test_unknown_character_filter_is_rejected():
    with pytest.raises(ValueError, match="Unsupported normalization character filter"):
        compiled_character_filter("future")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  كابل ي  ", "كابل ي"),
        ("\tکابل\u200cکشی  داخلی\n", "کابل\u200cکشی  داخلی"),
        ("  SKU-۰۰۱/١٢.03_A+  ", "SKU-۰۰۱/١٢.03_A+"),
        ("  SM-A05/DS.001  ", "SM-A05/DS.001"),
        ("  ۰۰۱ ٠٠١ 001  ", "۰۰۱ ٠٠١ 001"),
        ("  Cafe\u0301  ", "Café"),
        ("\u200c", "\u200c"),
        ("", ""),
        (" \t\r\n\u00a0", ""),
    ],
)
def test_request_preprocessing_only_composes_unicode_and_trims_edges(raw, expected):
    assert normalize_query_text(raw) == expected
    assert normalize_query_text(expected) == expected


@pytest.mark.parametrize("version", ["1.0", "1.1"])
@pytest.mark.parametrize("raw", ["  كابل\u200c۱۲٣  ", "  SM-A05/DS.۰۰۱  ", "  Cafe\u0301  "])
def test_profile_passes_same_identity_safe_text_to_analyzed_and_exact_fields(version, raw):
    expected_query = normalize_query_text(raw)
    exact_filter = "  كابل\u200c۰۰۱/١٢.03_A+  "
    request = ProfileSearchRequest(
        q=raw, filters=[{"field": "identifier", "operator": "equals", "value": exact_filter}]
    )
    body, _, _ = compile_query(_artifact(version=version), request, TENANT)
    lexical = body["query"]["bool"]["should"]
    assert {"match": {"title": {"query": expected_query, "boost": 1.0}}} in lexical
    assert {"term": {"item_id": {"value": expected_query, "boost": 1.0}}} in lexical
    assert {"term": {"item_id": exact_filter}} in body["query"]["bool"]["filter"]


@pytest.mark.parametrize("version", ["1.0", "1.1"])
def test_blank_queries_remain_invalid_at_profile_boundary(version):
    assert normalize_query_text(" \t\n") == ""
    with pytest.raises(AcceptanceError) as raised:
        compile_query(_artifact(version=version), ProfileSearchRequest(q=" \t\n"), TENANT)
    assert raised.value.error.code == "INVALID_SEARCH_REQUEST"


def test_nested_text_and_keyword_clauses_keep_their_distinct_roles():
    query = "SM-A05/DS.۰۰۱"
    body, _, _ = compile_query(_artifact(rich=True), ProfileSearchRequest(q=query), TENANT)
    lexical = body["query"]["bool"]["should"]
    assert {"term": {"identifiers": {"value": query, "boost": 1.0}}} in lexical
    assert {"term": {"model_id": {"value": query, "boost": 1.0}}} in lexical
    nested = next(clause["nested"] for clause in lexical if "nested" in clause)
    assert nested["path"] == "attributes"
    assert nested["query"]["bool"] == {
        "must": [{"match": {"attributes.text": {"query": query, "boost": 1.0}}}],
        "filter": [
            {"term": {"attributes.key": "material"}},
            {"term": {"attributes.kind": "text"}},
        ],
    }


def test_projection_keeps_original_persian_catalog_and_hash_evidence():
    incarnation = uuid4()
    title = "كابل ي ۰۰۱\u200cUSB-A"
    catalog = {
        "description": "Cafe\u0301 كابل\u200cكشي",
        "model_id": "SM-A05/DS.۰۰۱",
        "identifiers": ["۰۰۱", "٠٠١", "001"],
        "attributes": [{"key": "material", "kind": "text", "text": "كابل\u200cي"}],
    }
    source = {
        "schema_version": "item-title-v1",
        "tenant_id": TENANT,
        "item_id": "۰۰۱/sku-A",
        "incarnation": str(incarnation),
        "lifecycle": "active",
        "metadata": {"title": title},
        "catalog": catalog,
    }
    original = canonical_json(source)
    content_hash = "sha256:" + hashlib.sha256(original.encode()).hexdigest()
    indexed = convert(
        source,
        TENANT,
        source["item_id"],
        incarnation,
        1,
        1,
        content_hash,
        include_catalog=True,
        catalog_schema="catalog-index-v2",
    )
    assert indexed["title"] == title
    assert indexed["item_id"] == source["item_id"]
    for key, value in catalog.items():
        assert indexed[key] == value
    assert indexed["projection_hash"] == content_hash
    assert canonical_json(source) == original


@pytest.mark.parametrize("contract", [ItemMetadata, ItemPatch])
def test_title_ingress_composes_unicode_before_indexing(contract):
    assert contract.model_validate({"title": "Cafe\u0301"}).title == "Café"


@pytest.fixture(scope="module")
def live_normalization_index():
    """Use one disposable local index, never a shared index or cluster setting."""
    url = os.environ.get("PERSIAN_NORMALIZATION_OPENSEARCH_URL")
    if not url:
        pytest.skip(
            "Set PERSIAN_NORMALIZATION_OPENSEARCH_URL for real OpenSearch normalization tests"
        )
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
        pytest.fail(
            "Normalization integration tests require a loopback engine origin without credentials"
        )
    password = os.environ.get("OPENSEARCH_PASSWORD")
    if not password:
        pytest.fail(
            "OPENSEARCH_PASSWORD is required when normalization integration tests are enabled"
        )
    verify_setting = os.environ.get("PERSIAN_NORMALIZATION_VERIFY_CERTS", "true").lower()
    if verify_setting not in ("true", "false"):
        pytest.fail("PERSIAN_NORMALIZATION_VERIFY_CERTS must be true or false")
    artifact = _artifact(rich=True)
    token = uuid4().hex
    name = "sp-p2-normalization-" + token
    marker = {"p2_normalization_test_owner": token}
    with httpx.Client(
        base_url=url.rstrip("/"),
        auth=(os.environ.get("OPENSEARCH_USERNAME", "admin"), password),
        verify=verify_setting == "true",
        timeout=5,
        trust_env=False,
    ) as client:
        attempted = False
        try:
            attempted = True
            response = client.put("/" + name, json=construction_body(artifact, marker))
            response.raise_for_status()
            assert response.json().get("acknowledged") is True
            yield client, name, artifact
        finally:
            if attempted:
                ownership = client.get(f"/{name}/_mapping")
                if ownership.status_code != 404:
                    ownership.raise_for_status()
                    actual = ownership.json()[name]["mappings"].get("_meta", {})
                    assert actual.get("p2_normalization_test_owner") == token, (
                        "Refusing cleanup of an index without this fixture's ownership marker"
                    )
                    deleted = client.delete("/" + name)
                    deleted.raise_for_status()
                    assert deleted.json().get("acknowledged") is True
                    assert client.head("/" + name).status_code == 404


def _tokens(live, field, value):
    client, name, _ = live
    response = client.post(f"/{name}/_analyze", json={"field": field, "text": value})
    response.raise_for_status()
    return [token["token"] for token in response.json()["tokens"]]


@pytest.mark.parametrize("field", ["title", "description", "attributes.text"])
@pytest.mark.parametrize(
    ("variants", "expected"),
    [
        (("کابل ی", "كابل ي"), ["كابل", "ي"]),
        (("001 123", "۰۰۱ ۱۲۳", "٠٠١ ١٢٣"), ["001", "123"]),
        (("کابل\u200cکشی", "کابل کشی", "کابل \t\n کشی"), ["كابل", "كشي"]),
        (("USB Cable", "usb cable", "UsB CABLE"), ["usb", "cable"]),
        (("کتاب", "كِتاب"), ["كتاب"]),
        (("آباد", "اباد"), ["اباد"]),
    ],
)
def test_live_text_fields_produce_equivalent_nonempty_tokens(
    live_normalization_index, field, variants, expected
):
    evidence = {value: _tokens(live_normalization_index, field, value) for value in variants}
    assert all(tokens == expected for tokens in evidence.values()), (field, evidence)


@pytest.mark.parametrize("field", ["title", "description", "attributes.text"])
def test_live_raw_analyzer_does_not_compose_unicode(live_normalization_index, field):
    # Initial equivalence probes failed on all three fields. This is a documented
    # existing boundary, not support for NFC equivalence in unnormalized catalog text.
    assert _tokens(live_normalization_index, field, "Café") == ["café"]
    assert _tokens(live_normalization_index, field, "Cafe\u0301") == ["cafe\u0301"]


def test_live_joined_compounds_remain_an_investigation_boundary(live_normalization_index):
    for field in ("title", "description", "attributes.text"):
        assert _tokens(live_normalization_index, field, "می\u200cرود") == ["مي", "رود"]
        assert _tokens(live_normalization_index, field, "می رود") == ["مي", "رود"]
        assert _tokens(live_normalization_index, field, "میرود") == ["ميرود"]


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
        "title": "common",
        **fields,
    }
    response = client.post(f"/{name}/_doc", params={"refresh": "true"}, json=document)
    response.raise_for_status()


def _search(live, query, filters=None):
    client, name, artifact = live
    request = ProfileSearchRequest(q=query, filters=filters or [])
    body, _, _ = compile_query(artifact, request, TENANT)
    response = client.post(f"/{name}/_search", json={**body, "size": 100})
    response.raise_for_status()
    payload = response.json()
    assert payload.get("timed_out") is False
    assert payload["_shards"]["failed"] == 0
    return {hit["_source"]["item_id"] for hit in payload["hits"]["hits"]}


def test_live_compiled_search_matches_persian_across_root_and_nested_text(live_normalization_index):
    live = live_normalization_index
    text = "كابل\u200cكشي ۱۲۳ USB"
    _index(live, "text-title", title=text)
    _index(live, "text-description", description=text)
    _index(live, "text-attribute", attributes=[{"key": "material", "kind": "text", "text": text}])
    _index(live, "text-other-key", attributes=[{"key": "other", "kind": "text", "text": text}])
    expected = {"text-title", "text-description", "text-attribute"}
    for query in ("کابل کشی", "كابل\u200cكشي", "۱۲۳", "١٢٣", "123", "usb"):
        assert _search(live, query) == expected, query


def test_live_title_ingress_nfc_and_rich_text_composition_gap(live_normalization_index):
    live = live_normalization_index
    decomposed = "Cafe\u0301"
    _index(live, "unicode-title", title=ItemMetadata(title=decomposed).title)
    _index(live, "unicode-description", description=decomposed)
    _index(
        live,
        "unicode-attribute",
        attributes=[{"key": "material", "kind": "text", "text": decomposed}],
    )
    for query in ("Café", decomposed):
        # Requests are NFC but these rich catalog fields retain their input, so
        # the existing analyzer cannot recover decomposed catalog spellings.
        assert _search(live, query) == {"unicode-title"}


@pytest.mark.parametrize(
    "values",
    [
        ("SKU-001/A.2", "SKU-۰۰۱/A.2", "SKU-٠٠١/A.2"),
        ("SM-A05/DS.001", "SM-A05DS001", "SM-A5/DS.1"),
        ("id-001", "id-1", "id-0001"),
        ("كابل-ي", "کابل-ی", "کابل-ي"),
    ],
)
def test_live_keyword_search_and_filters_keep_identifier_distinctions(
    live_normalization_index, values
):
    live = live_normalization_index
    for value in values:
        _index(live, value, identifiers=[value], model_id=value)
    for value in values:
        # The profile combines exact clauses with analyzed text clauses; text
        # matches may also appear. Exact-intent routing/ranking belongs to Step 3.
        assert _search(live, value) & set(values) == {value}
        for field in ("identifier", "sku", "model"):
            filters = [{"field": field, "operator": "equals", "value": value}]
            assert _search(live, "common", filters) == {value}, (field, value)
    for changed in (values[0].lower(), values[0].replace("-", "")):
        if changed not in values:
            for field in ("identifier", "sku", "model"):
                filters = [{"field": field, "operator": "equals", "value": changed}]
                assert _search(live, "common", filters) == set(), (field, changed)
