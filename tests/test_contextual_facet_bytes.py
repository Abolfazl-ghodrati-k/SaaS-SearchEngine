"""Finite JSON/public byte boundaries and conservative SQL-format allocation."""

import json

import pytest
from test_contextual_facets_live import compiled, policy

from search_platform.configuration.contextual_facets import compile_policy, jsonb_bound
from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.search.contextual import serialize
from search_platform.search.contextual_facets import bound, resolve


@pytest.mark.parametrize("maximum", [2048, 8192, 16384, 65536, 262144])
def test_jsonb_bound_exact_plus_minus_one(maximum):
    empty = jsonb_bound({"x": ""})
    for delta in (-1, 0, 1):
        value = {"x": "a" * (maximum - empty + delta)}
        if delta > 0:
            with pytest.raises(AcceptanceError) as e:
                bound(value, maximum, "session_state")
            assert e.value.status == 422 and not e.value.error.retryable
        else:
            bound(value, maximum, "session_state")


def test_public_guard_is_effective_engine_cap_and_includes_escaping():
    settings = Settings(
        search_batch_bytes=65536,
        search_memory_bytes=16777216,
        database_url="postgresql+psycopg://unused",
        auth_signing_key="x" * 32,
    )
    value = {"x": 'é\\"' * 100}
    raw = serialize(value, settings)
    assert raw == json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    overhead = len(serialize({"x": ""}, settings))
    assert len(serialize({"x": "a" * (65536 - overhead)}, settings)) == 65536
    with pytest.raises(AcceptanceError) as e:
        serialize({"x": "a" * (65537 - overhead)}, settings)
    assert e.value.error.code == "SEARCH_RESPONSE_LIMIT" and e.value.error.details == {
        "stage": "public",
        "limit": 65536,
    }


def test_selected_values_limit_and_complete_request_preflight():
    a = compiled()
    raw = policy(a).model_dump(mode="json")
    raw["global_facets"][1]["initial_limit"] = 20
    bundle = compile_policy(type(policy(a)).model_validate(raw), a)
    r = ContextualFirst(
        q="shared",
        category_scopes=["devices"],
        facet_groups=[{"id": "brand"}],
        filters=[{"field": "brand", "operator": "in", "value": ["b" + str(i) for i in range(32)]}],
    )
    _, normalized, binding, groups = resolve(a, bundle, r)
    assert len(groups[0]["selected"]) == 32
    assert jsonb_bound(normalized) <= 16384 and jsonb_bound(binding) <= 8192
    r.filters[0].value.append("extra")
    with pytest.raises(AcceptanceError):
        resolve(a, bundle, r)
