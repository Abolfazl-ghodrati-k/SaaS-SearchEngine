"""Cached proof encoding preserves evidence and bounded optional storage."""

import base64
import hashlib
import zlib
from io import BytesIO

import pytest

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.search import scalable
from search_platform.search.exact_snapshot import BASE, MAX_RICH_BYTES, compact, unpack_fields


def hit():
    return {
        "tenant_id": "tenant",
        "item_id": "item",
        "title": "کالای نمونه",
        "order": [1e-8, "item"],
        "catalog_dependencies": [],
        "description": "کالای نمونه " * 80,
        "attributes": {"integer": 2**80, "float": -0.0, "bool": True, "null": None},
        "_catalog_witness": {"source": "source", "digest": "sha256:original"},
    }


def settings():
    return Settings(
        database_url="postgresql+psycopg://unused:unused@localhost/unit_only",
        auth_signing_key="unit-only-signing-key-" * 3,
    )


def test_packed_fields_preserve_integrity_unicode_and_json_types():
    raw = hit()
    old, packed = compact(raw), compact(raw, pack_fields=True)
    assert unpack_fields(packed) == old["rich_fields"]
    encoded = zlib.decompress(base64.b64decode(packed["rich_fields_zlib"]))
    assert packed["rich_digest"] == hashlib.sha256(encoded).hexdigest()
    assert (
        old["rich_digest"]
        == hashlib.sha256(canonical_json(old["rich_fields"]).encode()).hexdigest()
    )
    assert type(unpack_fields(packed)["attributes"]["integer"]) is int
    assert len(canonical_json(packed)) < len(canonical_json(old))
    assert "_catalog_witness" not in unpack_fields(packed)


def test_original_packed_encoding_remains_readable_and_large_fields_keep_original_digest():
    raw = hit()
    old = compact(raw)
    encoded = canonical_json(old["rich_fields"]).encode()
    legacy = {k: v for k, v in old.items() if k != "rich_fields"}
    legacy["rich_fields_zlib"] = base64.b64encode(zlib.compress(encoded, 1)).decode()
    assert unpack_fields(legacy) == old["rich_fields"]
    large = {**raw, "description": "x" * (MAX_RICH_BYTES + 1)}
    assert compact(large, pack_fields=True) == compact(large, retain_witness=False)


@pytest.mark.parametrize("number", [float("nan"), float("inf"), -float("inf")])
def test_private_codec_keeps_nonfinite_number_rejection(number):
    with pytest.raises(ValueError):
        compact({**hit(), "invalid": number}, pack_fields=True)


@pytest.mark.parametrize("fault", ["base64", "truncated", "trailing", "digest", "bomb", "array"])
def test_corrupted_or_oversized_cached_fields_are_rejected(fault):
    row = compact(hit(), pack_fields=True)
    compressed = base64.b64decode(row["rich_fields_zlib"])
    if fault == "base64":
        row["rich_fields_zlib"] = "!not base64!"
    elif fault == "truncated":
        row["rich_fields_zlib"] = base64.b64encode(compressed[:-2]).decode()
    elif fault == "trailing":
        row["rich_fields_zlib"] = base64.b64encode(compressed + b"extra").decode()
    elif fault == "digest":
        row["rich_digest"] = "0" * 64
    else:
        payload = b'"' + b"x" * (MAX_RICH_BYTES + 1) + b'"' if fault == "bomb" else b"[]"
        row["rich_fields_zlib"] = base64.b64encode(zlib.compress(payload)).decode()
        row["rich_digest"] = hashlib.sha256(payload).hexdigest()
    with pytest.raises(AcceptanceError) as failure:
        unpack_fields(row)
    assert failure.value.error.code == "SEARCH_CURSOR_STALE"


@pytest.mark.parametrize("boundary", ["snapshot", "spool", "storage"])
def test_optional_preparation_falls_back_without_consuming_original_capacity(monkeypatch, boundary):
    source = BytesIO()
    spool = scalable.Spool(source, 100000, 10000)
    spool.append(hit())
    configuration = settings()
    if boundary == "snapshot":
        configuration = configuration.model_copy(update={"search_snapshot_bytes": 1})
    elif boundary == "spool":
        configuration = configuration.model_copy(update={"search_spool_bytes": spool.used})
    else:

        def unavailable(*args, **kwargs):
            raise OSError("optional temporary file unavailable")

        monkeypatch.setattr(scalable, "TemporaryFile", unavailable)
    with scalable.prepared_proofs(spool, configuration) as prepared:
        assert prepared is None
        assert list(spool) == [hit()]


def test_preparation_compacts_each_row_once_and_preserves_order(monkeypatch):
    spool = scalable.Spool(BytesIO(), 100000, 10000)
    rows = [dict(hit(), item_id=str(i)) for i in range(3)]
    for row in rows:
        spool.append(row)
    calls = []
    original = scalable.compact

    def capture(row, **kwargs):
        calls.append(row["item_id"])
        return original(row, **kwargs)

    monkeypatch.setattr(scalable, "compact", capture)
    with scalable.prepared_proofs(spool, settings()) as prepared:
        assert prepared is not None
        cached = list(prepared)
    assert calls == ["0", "1", "2"]
    assert [row["item_id"] for row in cached] == calls


def test_raw_fields_keep_exact_encoded_bytes_and_all_previous_formats():
    from search_platform.search.profile import _same_json

    original = hit()
    row = compact(original, pack_fields=True, compress_fields=False)
    assert "rich_fields_json" in row and "rich_fields_zlib" not in row
    encoded = row["rich_fields_json"].encode()
    assert row["rich_digest"] == hashlib.sha256(encoded).hexdigest()
    fields = {
        key: value
        for key, value in original.items()
        if key not in BASE and key != "_catalog_witness"
    }
    for proof in (compact(original), compact(original, pack_fields=True), row):
        assert _same_json(unpack_fields(proof), fields)


@pytest.mark.parametrize(
    "fault", ["digest", "utf8_bytes", "oversize", "nonfinite", "array", "malformed", "ambiguous"]
)
def test_raw_cached_payload_rejects_invalid_or_oversized_data(fault):
    row = compact(hit(), pack_fields=True, compress_fields=False)
    if fault == "digest":
        row["rich_digest"] = "0" * 64
    elif fault == "ambiguous":
        row["rich_fields_zlib"] = compact(hit(), pack_fields=True)["rich_fields_zlib"]
    else:
        row["rich_fields_json"] = {
            "utf8_bytes": '{"a":"' + "ک" * (MAX_RICH_BYTES // 2) + '"}',
            "oversize": "x" * (MAX_RICH_BYTES + 1),
            "nonfinite": '{"a":NaN}',
            "array": "[]",
            "malformed": '{"a":',
        }[fault]
        row["rich_digest"] = hashlib.sha256(row["rich_fields_json"].encode()).hexdigest()
    with pytest.raises(AcceptanceError) as failure:
        unpack_fields(row)
    assert failure.value.error.code == "SEARCH_CURSOR_STALE"


@pytest.mark.parametrize("number", [float("nan"), float("inf"), -float("inf")])
def test_raw_encoding_rejects_nonfinite_before_persistence(number):
    with pytest.raises(ValueError):
        compact({**hit(), "number": number}, pack_fields=True, compress_fields=False)


def test_raw_encoding_keeps_compressed_capacity_at_proof_size_boundary():
    original = {**hit(), "description": "x" * 3800}
    row = compact(original, pack_fields=True, compress_fields=False)
    assert "rich_fields_zlib" in row
    assert unpack_fields(row)["description"] == original["description"]
    assert len(canonical_json(row).encode()) * 2 <= 8192
    oversized = {**hit(), "description": "x" * (MAX_RICH_BYTES + 1)}
    assert compact(oversized, pack_fields=True, compress_fields=False) == compact(
        oversized, retain_witness=False
    )
