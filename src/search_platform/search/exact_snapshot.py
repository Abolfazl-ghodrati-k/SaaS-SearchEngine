"""Compact cursor evidence and source-scoped, database-fenced reservations."""

import base64
import hashlib
import hmac
import re
import zlib
from time import perf_counter
from typing import Any

from pydantic_core import from_json, to_json
from sqlalchemy import Connection, Engine, text

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json, catalog_index_fields
from search_platform.infrastructure.performance import current, record, timed
from search_platform.search.profile import _candidate_proofs, _same_json, invalid
from search_platform.search.service import _matches_candidate
from search_platform.tenancy.authentication import Claims, authenticated_transaction

BASE = {
    "tenant_id",
    "item_id",
    "incarnation",
    "canonical_revision",
    "projection_revision",
    "projection_hash",
    "title",
    "order",
}


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


MAX_RICH_BYTES = 4096


def compact(
    hit: dict[str, Any],
    *,
    retain_witness: bool = True,
    pack_fields: bool = False,
    compress_fields: bool = True,
) -> dict[str, Any]:
    result = {key: value for key, value in hit.items() if key in BASE}
    if "catalog_dependencies" in hit:
        fields = {k: v for k, v in hit.items() if k not in BASE and k != "_catalog_witness"}
        if retain_witness and "_catalog_witness" in hit:
            payload: dict[str, Any]
            if pack_fields:
                # These private bytes are hashed and checked before decoding;
                # they have no canonical entity/projection byte identity.
                encoded_fields = to_json(fields, inf_nan_mode="constants")
                if b"NaN" in encoded_fields or b"Infinity" in encoded_fields:
                    from_json(encoded_fields, allow_inf_nan=False)
                if len(encoded_fields) > MAX_RICH_BYTES:
                    result["rich_digest"] = digest(fields)
                    return result
                payload = (
                    {
                        "rich_fields_zlib": base64.b64encode(
                            zlib.compress(encoded_fields, 1)
                        ).decode()
                    }
                    if compress_fields
                    else {"rich_fields_json": encoded_fields.decode()}
                )
            else:
                encoded_fields = canonical_json(fields).encode()
                payload = {"rich_fields": fields}
            extended = {
                **result,
                "rich_digest": hashlib.sha256(encoded_fields).hexdigest(),
                "catalog_witness": hit["_catalog_witness"],
                **payload,
            }
            # Optional acceleration only. Preserve the original 8 KiB proof
            # capacity for large catalogs; conservatively bound JSONB expansion.
            if len(canonical_json(extended).encode()) * 2 <= 8192:
                return extended
            if pack_fields and not compress_fields:
                # A larger uncompressed encoding must not lose the bounded
                # compressed acceleration available to existing snapshots.
                return compact(hit, retain_witness=retain_witness, pack_fields=True)
        # A compact proof without its payload keeps the original canonical
        # digest, including when optional acceleration exceeds either bound.
        result["rich_digest"] = digest(fields)
    return result


def unpack_fields(row: dict[str, Any]) -> dict[str, Any]:
    formats = ("rich_fields", "rich_fields_zlib", "rich_fields_json")
    if sum(key in row for key in formats) != 1:
        raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed.")
    if "rich_fields_json" in row:
        try:
            raw = row["rich_fields_json"]
            if not isinstance(raw, str) or len(raw) > MAX_RICH_BYTES:
                raise ValueError("Invalid cached fields")
            encoded = raw.encode()
            if (
                len(encoded) > MAX_RICH_BYTES
                or hashlib.sha256(encoded).hexdigest() != row["rich_digest"]
            ):
                raise ValueError("Invalid cached fields")
            fields = from_json(encoded, allow_inf_nan=False)
            if not isinstance(fields, dict):
                raise ValueError("Invalid cached fields")
            return fields
        except (ValueError, TypeError) as exc:
            raise AcceptanceError(
                409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed."
            ) from exc
    if "rich_fields_zlib" not in row:
        fields = row["rich_fields"]
        if not isinstance(fields, dict) or digest(fields) != row["rich_digest"]:
            raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed.")
        return fields
    try:
        packed = row["rich_fields_zlib"]
        if not isinstance(packed, str) or len(packed) > 8192:
            raise ValueError("Invalid cached fields")
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(base64.b64decode(packed, validate=True), MAX_RICH_BYTES + 1)
        if (
            len(decoded) > MAX_RICH_BYTES
            or not decoder.eof
            or decoder.unconsumed_tail
            or decoder.unused_data
            or hashlib.sha256(decoded).hexdigest() != row["rich_digest"]
        ):
            raise ValueError("Invalid cached fields")
        fields = from_json(decoded, allow_inf_nan=False)
        if not isinstance(fields, dict):
            raise ValueError("Invalid cached fields")
        return fields
    except (ValueError, TypeError, zlib.error) as exc:
        raise AcceptanceError(
            409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed."
        ) from exc


def restore(
    connection: Connection,
    tenant: str,
    generation: Any,
    rows: list[dict[str, Any]],
    schema: str,
    grouping: dict[str, Any] | None,
    batch_size: int,
    *,
    max_payload_bytes: int | None = None,
) -> list[dict[str, Any]]:
    def restore_batch(
        batch: list[dict[str, Any]], *, use_witness: bool = True
    ) -> list[dict[str, Any]]:
        accelerated = use_witness and all(
            "catalog_witness" in row
            and any(key in row for key in ("rich_fields", "rich_fields_zlib", "rich_fields_json"))
            for row in batch
        )
        started = perf_counter()
        proofs = _candidate_proofs(
            connection,
            tenant,
            generation,
            batch,
            batch_size,
            max_payload_bytes=max_payload_bytes,
            catalog_digest_only=accelerated,
        )
        record("cursor_proofs", started)
        started = perf_counter()
        hits = []
        for row in batch:
            proof = proofs.get(row["item_id"])
            if row["tenant_id"] != tenant or proof is None or not _matches_candidate(proof, row):
                raise AcceptanceError(
                    409, "SEARCH_CURSOR_STALE", "Canonical serving evidence changed."
                )
            hit = {key: value for key, value in row.items() if key in BASE}
            if schema.startswith("catalog-index-"):
                if (
                    "rich_digest" not in row
                    or proof["source_id"] is None
                    or not proof["dependencies_current"]
                ):
                    raise AcceptanceError(
                        409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed."
                    )
                if "catalog_witness" in row and (
                    not isinstance(row["catalog_witness"], dict)
                    or row["catalog_witness"].get("source") != proof["source_id"]
                ):
                    raise AcceptanceError(
                        409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed."
                    )
                if accelerated:
                    cached_fields = unpack_fields(row)
                    witness = row["catalog_witness"]
                    if witness.get("digest") != proof["catalog_digest"]:
                        # Older schemas can ignore newer canonical fields. A
                        # changed raw witness is insufficient to invalidate an
                        # otherwise unchanged indexed envelope: use the original
                        # full proof/digest path in this same database snapshot.
                        record("cursor_reconstruction", started)
                        phases = current.get()
                        if phases is not None:
                            phases["cursor_witness_fallback_rows"] = phases.get(
                                "cursor_witness_fallback_rows", 0
                            ) + len(batch)
                        return restore_batch(batch, use_witness=False)
                    expected = cached_fields
                else:
                    expected = catalog_index_fields(
                        proof["catalog"],
                        tenant,
                        row["item_id"],
                        proof["source_id"],
                        schema,
                        grouping,
                    )
                if not accelerated:
                    # A changed raw witness or a mixed proof batch still reads
                    # full current authority. Compare packed values strictly,
                    # independently of old/new private encoding byte choices.
                    matches = (
                        _same_json(expected, unpack_fields(row))
                        if "rich_fields_zlib" in row or "rich_fields_json" in row
                        else digest(expected) == row["rich_digest"]
                    )
                    if not matches:
                        raise AcceptanceError(
                            409, "SEARCH_CURSOR_STALE", "Canonical catalog evidence changed."
                        )
                hit.update(expected)
                if "catalog_witness" in row:
                    hit["_catalog_witness"] = row["catalog_witness"]
            hits.append(hit)
        record("cursor_reconstruction", started)
        phases = current.get()
        if phases is not None:
            key = "cursor_witness_rows" if accelerated else "cursor_reconstructed_rows"
            phases[key] = phases.get(key, 0) + len(batch)
        return hits

    hits = []
    pending = [rows]
    while pending:
        batch = pending.pop()
        try:
            hits.extend(restore_batch(batch))
        except AcceptanceError as exc:
            if exc.error.code != "SEARCH_MEMORY_LIMIT" or len(batch) <= 1:
                raise
            # The server rejected this group's payload before JSON decoding.
            # Keep the same transaction, full evidence checks and row order;
            # an individually oversized catalog still fails explicitly.
            middle = len(batch) // 2
            pending.extend((batch[middle:], batch[:middle]))
            phases = current.get()
            if phases is not None:
                phases["proof_byte_retries"] = phases.get("proof_byte_retries", 0) + 1
    return hits


def token(nonce: str, position: int, settings: Settings) -> str:
    raw = base64.urlsafe_b64decode(nonce + "=") + position.to_bytes(4, "big")
    payload = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    signature = hmac.new(
        settings.auth_signing_key.get_secret_value().encode(),
        ("profile-search-v2:" + payload).encode(),
        hashlib.sha256,
    ).hexdigest()
    return "v2." + payload + "." + signature


def decode(value: str, settings: Settings) -> tuple[str, int, str]:
    if re.fullmatch(r"v2\.[A-Za-z0-9_-]{48}\.[0-9a-f]{64}", value) is None:
        raise invalid("INVALID_SEARCH_CURSOR")
    raw = base64.urlsafe_b64decode(value.split(".")[1])
    nonce = base64.urlsafe_b64encode(raw[:32]).decode().rstrip("=")
    position = int.from_bytes(raw[32:], "big")
    if not 1 <= position <= 999999 or not hmac.compare_digest(
        value, token(nonce, position, settings)
    ):
        raise invalid("INVALID_SEARCH_CURSOR")
    return hashlib.sha256(nonce.encode()).hexdigest(), position, nonce


def release(engine: Engine | Connection, claims: Claims, token_hash: str) -> bool:
    with authenticated_transaction(
        engine.execution_options(isolation_level="READ COMMITTED"),
        claims,
        compact=True,
    ) as (connection, _):
        connection.execute(
            text("SELECT set_config('app.release_cursor_hash',:token,true)"), {"token": token_hash}
        )
        return (
            connection.execute(
                text(
                    "DELETE FROM platform.exact_search_snapshot WHERE token_hash=:token RETURNING token_hash"
                ),
                {"token": token_hash},
            ).scalar_one_or_none()
            is not None
        )


@timed("snapshot_admission")
def reserve(
    engine: Engine | Connection, settings: Settings, claims: Claims, token_hash: str
) -> None:
    with authenticated_transaction(
        engine.execution_options(isolation_level="READ COMMITTED"),
        claims,
        compact=True,
    ) as (connection, _):
        admitted = connection.execute(
            text(
                "SELECT platform.reserve_exact_snapshot(:token,:cursors,:builds,:bytes,:source_bytes,:seconds)"
            ),
            {
                "token": token_hash,
                "cursors": settings.search_cursor_limit,
                "builds": settings.search_build_concurrency,
                "bytes": settings.search_snapshot_bytes,
                "source_bytes": settings.search_source_snapshot_bytes,
                "seconds": settings.search_cursor_seconds,
            },
        ).scalar_one()
        if not admitted:
            raise AcceptanceError(
                429,
                "SEARCH_CURSOR_LIMIT",
                "Global or source snapshot storage, concurrency or lifetime budget exhausted.",
                retryable=True,
            )
