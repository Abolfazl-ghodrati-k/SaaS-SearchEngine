"""Explicit spelling evidence does not change historical empty-brand request bytes."""

import hashlib

import pytest
from pydantic import ValidationError

from search_platform.catalog.service import body_from_row
from search_platform.contracts.catalog import Brand, CatalogMutation
from search_platform.indexing.document import canonical_json

LEGACY_HASH = "sha256:49d6895f0962a4ff778a50b63ec8496969c2f38c25b3408dd80274240c7fb624"


def legacy_request(**payload_changes):
    return CatalogMutation.model_validate(
        {
            "event_id": "legacy-brand",
            "source_id": "source",
            "entity_type": "brand",
            "entity_id": "brand",
            "operation": "create",
            "expected_head_revision": 0,
            "authority_generation": 1,
            "scope_epoch": 1,
            "payload": {"type": "brand", "name": "Brand", **payload_changes},
        }
    )


def test_legacy_brand_receipt_hash_and_empty_payload_bytes_remain_frozen():
    for request in (legacy_request(), legacy_request(aliases=[])):
        normalized = canonical_json(request.model_dump(mode="json"))
        assert "sha256:" + hashlib.sha256(normalized.encode()).hexdigest() == LEGACY_HASH
        assert request.payload.model_dump(mode="json") == {"type": "brand", "name": "Brand"}
    assert body_from_row("brand", {"name": "Brand", "aliases": []}) == {
        "type": "brand",
        "name": "Brand",
    }


def test_explicit_brand_aliases_round_trip_without_normalizing_evidence():
    aliases = [" Acme ", "اکمه", "Model-A15"]
    brand = Brand(name="Acme", aliases=aliases)
    assert brand.model_dump(mode="json") == {
        "type": "brand",
        "name": "Acme",
        "aliases": aliases,
    }
    assert body_from_row("brand", {"name": "Acme", "aliases": aliases}) == brand.model_dump()


@pytest.mark.parametrize(
    "aliases",
    [
        None,
        [""],
        ["a" * 129],
        ["same", "same"],
        ["a\x00b"],
        ["a\x7fb"],
        ["\ud800"],
        [1],
        ["alias " + str(i) for i in range(17)],
    ],
)
def test_invalid_or_unbounded_explicit_alias_evidence_is_rejected(aliases):
    with pytest.raises(ValidationError):
        Brand(name="Acme", aliases=aliases)
