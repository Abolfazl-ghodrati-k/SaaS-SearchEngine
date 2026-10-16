"""Exact rich evidence comparisons preserve canonical JSON primitive types."""

import pytest

from search_platform.infrastructure.performance import measuring
from search_platform.search.profile import _same_json, _verified


@pytest.mark.parametrize(
    "actual,expected",
    [
        ({"offers": [{"eligible": 1}]}, {"offers": [{"eligible": True}]}),
        ({"offers": [{"price_amount": 1200.0}]}, {"offers": [{"price_amount": 1200}]}),
        ({"source_priority": False}, {"source_priority": 0}),
        ({"number": -0.0}, {"number": 0.0}),
        ({"number": float("nan")}, {"number": float("nan")}),
        ({"number": float("inf")}, {"number": float("inf")}),
        ({"offers": []}, {"offers": [None]}),
        ({"a": None}, {"b": None}),
        ({"offers": [{"id": "a"}, {"id": "b"}]}, {"offers": [{"id": "b"}, {"id": "a"}]}),
    ],
)
def test_changed_json_evidence_is_rejected(actual, expected):
    assert not _same_json(actual, expected)
    assert not _same_json(expected, actual)


def test_dictionary_order_unicode_and_large_integers_preserve_evidence():
    assert _same_json(
        {"title": "کالا 😀", "offers": [{"price": 2**80, "eligible": True}], "group": None},
        {"group": None, "offers": [{"eligible": True, "price": 2**80}], "title": "کالا 😀"},
    )


def test_diagnostics_time_the_verification_batch_once():
    with measuring(True) as phases:
        for _ in range(5):
            assert _same_json({"eligible": True}, {"eligible": True})
        assert _verified(None, "tenant", None, []) == []
    assert phases["canonical_verification_count"] == 1
