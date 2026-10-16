"""Transient encoding preserves proven JSON values and actual byte limits."""

from io import BytesIO

import pytest

from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.search.scalable import Spool


def test_spool_preserves_unicode_integers_order_types_and_canonical_hash_input():
    original = {
        "title": "کالای نمونه\nNaN Infinity",
        "order": [1e-8, -0.0, "PRD-0001"],
        "revision": 2**80,
        "nested": [{"eligible": True, "value": None, "amount": -(2**63)}],
    }
    canonical = canonical_json(original)
    file = BytesIO()
    spool = Spool(file, 8192, 8192)
    spool.append(original)
    restored = list(spool)
    assert restored == [original]
    assert canonical_json(restored[0]) == canonical
    assert type(restored[0]["revision"]) is int
    assert type(restored[0]["order"][0]) is float
    assert spool.used == len(file.getvalue())
    assert list(spool) == restored


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_spool_rejects_nonfinite_values_before_write(value):
    file = BytesIO()
    spool = Spool(file, 8192, 8192)
    with pytest.raises(ValueError):
        spool.append({"nested": [{"value": value}]})
    assert spool.used == 0 and file.getvalue() == b""


def test_spool_byte_failure_retains_previous_complete_rows():
    file = BytesIO()
    row = {"title": "کالا"}
    reference = BytesIO()
    Spool(reference, 8192, 8192).append(row)
    length = len(reference.getvalue())
    spool = Spool(file, length, length)
    spool.append(row)
    with pytest.raises(AcceptanceError) as failure:
        spool.append(row)
    assert failure.value.error.code == "SEARCH_SPOOL_LIMIT"
    assert list(spool) == [row]
    assert spool.used == length
