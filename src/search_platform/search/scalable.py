"""Experimental exact search with bounded proofs, disk spool and compact cursors.

All canonical matches are verified before exposing exact metadata. Continuation
re-verifies the entire compact evidence stream: a changed off-page dependency
invalidates the cursor, just as in the original implementation.
"""

import hashlib
import secrets
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from tempfile import TemporaryFile
from time import perf_counter
from typing import Any, BinaryIO, Callable

from pydantic_core import from_json, to_json
from sqlalchemy import Connection, Engine, text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
    ProfileSearchResponse,
)
from search_platform.contracts.search import SearchItem
from search_platform.indexing.document import canonical_json
from search_platform.indexing.store import lock_resource
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import current, record
from search_platform.search.admission import check_deadline, execution_deadline
from search_platform.search.candidates import CandidatePages, freeze_time
from search_platform.search.catalog_profile import offer_scope_required, qualifying_offers, values
from search_platform.search.exact_snapshot import compact, decode, release, reserve, restore, token
from search_platform.search.profile import _verified, compile_query, invalid
from search_platform.tenancy.authentication import Claims, authenticated_transaction


class Spool:
    def __init__(self, file: BinaryIO, limit: int, row_limit: int) -> None:
        self.file, self.limit, self.row_limit = file, limit, row_limit
        self.used = 0

    def append(self, hit: dict[str, Any]) -> None:
        # This private, transient stream has no canonical-byte identity. Keep
        # persisted hashes and compact-proof encoding on canonical_json.
        encoded = to_json(hit, inf_nan_mode="constants")
        if b"NaN" in encoded or b"Infinity" in encoded:
            # Preserve rejection of non-finite numbers without changing real
            # strings containing those words or parsing every encoded row twice.
            from_json(encoded, allow_inf_nan=False)
        encoded += b"\n"
        if len(encoded) > self.row_limit or self.used + len(encoded) > self.limit:
            raise AcceptanceError(429, "SEARCH_SPOOL_LIMIT", "Exact search spool budget exhausted.")
        self.file.write(encoded)
        self.used += len(encoded)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        self.file.seek(0)
        for line in self.file:
            check_deadline()
            yield from_json(line, allow_inf_nan=False)


def selected_offer(
    hit: dict[str, Any],
    offers: list[dict[str, Any]],
    definition: Any,
    request: ProfileSearchRequest,
) -> str | None:
    if not offers:
        return None
    offers = sorted(offers, key=lambda o: o["offer_id"])
    if definition is not None and definition.path.startswith("offers."):
        assert request.sort is not None
        key = definition.path[7:]
        present = [o for o in offers if o.get(key) is not None and o[key] != []]
        if present:
            boundary = (min if request.sort.direction == "asc" else max)(
                value
                for o in present
                for value in (o[key] if isinstance(o[key], list) else [o[key]])
            )
            offers = [
                o for o in present if boundary in (o[key] if isinstance(o[key], list) else [o[key]])
            ]
    return str(offers[0]["offer_id"])


def store_batch(
    connection: Connection, claims: Claims, token_hash: str, rows: list[dict[str, Any]]
) -> None:
    connection.execute(
        text("""INSERT INTO platform.exact_search_snapshot_item
      (tenant_id,source_id,token_hash,ordinal,item_id,proof)
      SELECT :tenant,:source,:token,ordinal,item_id,proof FROM
      jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(ordinal integer,item_id text,proof jsonb)"""),
        {
            "tenant": claims.tenant_id,
            "source": claims.source_id,
            "token": token_hash,
            "rows": canonical_json(rows),
        },
    )


@contextmanager
def prepared_proofs(spool: Spool, settings: Settings) -> Iterator[Iterator[dict[str, Any]] | None]:
    """Prepare each optional proof once within the original combined spool budget."""
    file = None
    prepared = False
    started = perf_counter()
    try:
        try:
            file = TemporaryFile(mode="w+b")
            accounted = used = 0
            for hit in spool:
                encoded = canonical_json(
                    compact(hit, pack_fields=True, compress_fields=False)
                ).encode()
                accounted += len(encoded) * 2 + 512
                used += len(encoded) + 1
                if (
                    accounted > settings.search_snapshot_bytes
                    or spool.used + used > settings.search_spool_bytes
                    or len(encoded) + 1 > settings.search_batch_bytes
                ):
                    break
                file.write(encoded + b"\n")
            else:
                file.seek(0)
                prepared = True
        except OSError:
            # Optional extra storage cannot reduce the original path's capacity.
            prepared = False
        finally:
            record("snapshot_witness_sizing", started)
        if prepared and file is not None:
            yield (from_json(line, allow_inf_nan=False) for line in file)
        else:
            if file is not None:
                try:
                    file.close()
                except OSError:
                    pass
                file = None
            yield None
    finally:
        if file is not None:
            file.close()


def aggregate(
    connection: Connection,
    spool: Spool,
    artifact: Any,
    request: ProfileSearchRequest,
    generation: Any,
    settings: Settings,
    claims: Claims,
    token_hash: str,
    nonce: str,
    position: int,
    *,
    building: bool,
) -> ProfileSearchResponse:
    started = perf_counter()
    try:
        with prepared_proofs(spool, settings) if building else nullcontext(None) as prepared:
            return _aggregate(
                connection,
                spool,
                artifact,
                request,
                generation,
                settings,
                claims,
                token_hash,
                nonce,
                position,
                building=building,
                prepared=prepared,
            )
    finally:
        record("global_aggregation", started)


def _aggregate(
    connection: Connection,
    spool: Spool,
    artifact: Any,
    request: ProfileSearchRequest,
    generation: Any,
    settings: Settings,
    claims: Claims,
    token_hash: str,
    nonce: str,
    position: int,
    *,
    building: bool,
    prepared: Iterator[dict[str, Any]] | None,
) -> ProfileSearchResponse:
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    scoped = offer_scope_required(artifact, request)
    definitions = {f.name: f for f in artifact.facet_contract}
    counters: dict[str, Counter[str]] = {name: Counter() for name in request.facets}
    groups: set[str] = set()
    total = presented = memory = stored_bytes = 0
    page: list[SearchItem] = []
    selected: dict[str, str] = {}
    batch: list[dict[str, Any]] = []
    definition = next(
        (
            f
            for f in artifact.sort_contract.fields
            if request.sort is not None and f.name == request.sort.field
        ),
        None,
    )
    for hit in spool:
        # Consume all prepared rows, including candidates subsequently excluded
        # by current-time offer eligibility, so proof identity/order stays exact.
        prepared_row = next(prepared) if prepared is not None else None
        offers = qualifying_offers(hit, artifact, request, now)
        if scoped and not offers:
            if not building:
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Offer eligibility changed.")
            continue
        if building:
            proof = prepared_row if prepared_row is not None else compact(hit, retain_witness=False)
            # Account for PostgreSQL JSONB's rendered representation as well as
            # row/index overhead. Reserve conservatively; never under-count it.
            stored_bytes += len(canonical_json(proof).encode()) * 2 + 512
            if stored_bytes > settings.search_snapshot_bytes:
                raise AcceptanceError(
                    429, "SEARCH_SNAPSHOT_LIMIT", "Search snapshot byte budget exhausted."
                )
            batch.append({"ordinal": total, "item_id": hit["item_id"], "proof": proof})
            if len(batch) >= settings.search_verification_batch_size:
                store_batch(connection, claims, token_hash, batch)
                batch.clear()
        total += 1
        for name, counter in counters.items():
            for value in values(hit, definitions[name].path, offers, definitions[name]):
                if value not in counter:
                    memory += 256 + len(value.encode()) * 4
                counter[value] += 1
        key = (
            hit.get("group_key", hit["item_id"])
            if request.grouping == "canonical_group"
            else hit["item_id"]
        )
        include = True
        if request.grouping == "canonical_group":
            include = key not in groups
            if include:
                groups.add(key)
                memory += 128 + len(key.encode()) * 4
        if memory > settings.search_aggregate_bytes:
            raise AcceptanceError(
                429, "SEARCH_MEMORY_LIMIT", "Exact aggregation memory budget exhausted."
            )
        if include:
            if position <= presented < position + size_for(artifact, request):
                page.append(SearchItem(item_id=hit["item_id"], title=hit["title"]))
                chosen = selected_offer(hit, offers, definition, request)
                if chosen is not None:
                    selected[hit["item_id"]] = chosen
            presented += 1
    if batch:
        store_batch(connection, claims, token_hash, batch)
    size = size_for(artifact, request)
    if position and (position >= presented or position % size):
        raise invalid("INVALID_SEARCH_CURSOR")
    result = ProfileSearchResponse(
        items=page,
        item_total=total,
        group_total=presented if request.grouping == "canonical_group" else None,
        selected_offers=selected,
        facets={
            name: [
                FacetBucket(value=v, count=c)
                for v, c in sorted(counts.items(), key=lambda p: (-p[1], p[0]))[
                    : definitions[name].bucket_limit
                ]
            ]
            for name, counts in sorted(counters.items())
        },
        facet_metadata={
            name: FacetMetadata(complete=len(counts) <= definitions[name].bucket_limit)
            for name, counts in sorted(counters.items())
        },
        next_cursor=token(nonce, position + size, settings)
        if position + size < presented
        else None,
        compiled_semantic_digest=generation["compiled_semantic_digest"],
        generation_id=str(generation["generation_id"]),
    )
    if building:
        finished = connection.execute(
            text("""UPDATE platform.exact_search_snapshot SET ready=true,
          reserved_bytes=:bytes,generation_id=:generation,generation_version=:version,
          generation_epoch=:epoch,compiled_semantic_digest=:digest,request_hash=:request
          WHERE token_hash=:token AND NOT ready AND expires_at>clock_timestamp() RETURNING token_hash"""),
            {
                "bytes": max(1, stored_bytes),
                "generation": generation["generation_id"],
                "version": generation["version"],
                "epoch": generation["epoch"],
                "digest": generation["compiled_semantic_digest"],
                "request": compile_query(artifact, request, claims.tenant_id)[2],
                "token": token_hash,
            },
        ).scalar_one_or_none()
        if finished is None:
            raise AcceptanceError(
                503,
                "SEARCH_DEADLINE_EXCEEDED",
                "Search snapshot expired while building.",
                retryable=True,
            )
    phases = current.get()
    if phases is not None:
        phases.update(
            returned_count=len(page),
            exact_item_total=total,
            spool_bytes=spool.used,
            snapshot_accounted_bytes=stored_bytes,
            aggregate_accounted_bytes=memory,
        )
        phases["candidates_per_result"] = phases.get("candidate_count", 0) / max(1, len(page))
        phases["verification_input_rows_per_result"] = phases.get(
            "verification_input_count", 0
        ) / max(1, len(page))
        phases["proof_input_rows_per_result"] = phases.get("proof_input_count", 0) / max(
            1, len(page)
        )
    return result


def size_for(artifact: Any, request: ProfileSearchRequest) -> int:
    return int(request.size or artifact.pagination_contract.default_size)


def run(
    engine: Engine | Connection,
    adapter: OpenSearch,
    settings: Settings,
    claims: Claims,
    request: ProfileSearchRequest,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> ProfileSearchResponse:
    cursor = decode(request.cursor, settings) if request.cursor is not None else None
    position = cursor[1] if cursor else 0
    nonce = cursor[2] if cursor else secrets.token_urlsafe(32)
    token_hash = cursor[0] if cursor else hashlib.sha256(nonce.encode()).hexdigest()
    retained = False
    reserved = False
    try:
        with execution_deadline(settings.search_execution_seconds):
            proof_bytes = min(settings.search_batch_bytes, settings.search_memory_bytes // 128)
            if cursor is None:
                reserve(engine, settings, claims, token_hash)
                reserved = True
            with TemporaryFile(mode="w+b") as file:
                spool = Spool(file, settings.search_spool_bytes, settings.search_batch_bytes)
                with authenticated_transaction(
                    engine.execution_options(isolation_level="REPEATABLE READ"),
                    claims,
                    compact=True,
                ) as (connection, context):
                    generation = (
                        connection.execute(
                            text(
                                "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                            ),
                            {"tenant": context.tenant_id},
                        )
                        .mappings()
                        .one_or_none()
                    )
                    if generation is None or generation["generation_plan_id"] is None:
                        raise AcceptanceError(
                            409,
                            "SEARCH_CURSOR_STALE" if cursor else "COMPILED_PROFILE_REQUIRED",
                            "A managed compiled serving generation is required.",
                        )
                    lock_resource(connection, generation["generation_id"], shared=True)
                    compiled_index_construction._verify_plan_binding(connection, generation)
                    artifact = compiled_index_construction._load_artifact(connection, generation)
                    body, size, fingerprint = compile_query(artifact, request, context.tenant_id)
                    grouping = (
                        artifact.grouping.model_dump(mode="json")
                        if artifact.grouping is not None
                        else None
                    )
                    schema = artifact.index_contract.schema_version
                    if cursor:
                        row = (
                            connection.execute(
                                text(
                                    "SELECT *,expires_at>clock_timestamp() AS live FROM platform.exact_search_snapshot WHERE token_hash=:token"
                                ),
                                {"token": token_hash},
                            )
                            .mappings()
                            .one_or_none()
                        )
                        if (
                            row is None
                            or row["principal_id"] != claims.sub
                            or row["credential_version"] != claims.credential_version
                            or not row["ready"]
                        ):
                            raise invalid("INVALID_SEARCH_CURSOR")
                        if not row["live"]:
                            raise AcceptanceError(
                                410, "SEARCH_CURSOR_EXPIRED", "Search cursor expired."
                            )
                        if any(
                            row[key] != generation[gkey]
                            for key, gkey in (
                                ("generation_id", "generation_id"),
                                ("generation_version", "version"),
                                ("generation_epoch", "epoch"),
                                ("compiled_semantic_digest", "compiled_semantic_digest"),
                            )
                        ):
                            raise AcceptanceError(
                                409, "SEARCH_CURSOR_STALE", "Serving generation changed."
                            )
                        if row["request_hash"] != fingerprint:
                            raise invalid("SEARCH_CURSOR_MISMATCH")
                        started = perf_counter()
                        # Apply yield_per to this SELECT only. Subsequent proof
                        # queries and writes must not inherit server-side cursors.
                        # PostgreSQL bounds every stored proof at 8 KiB. Reserve
                        # a conservative fraction of the processing envelope
                        # for raw/decoded compact rows; canonical payload guards
                        # and <=100-ID authority functions remain independent.
                        fetch_size = min(
                            settings.search_cursor_fetch_batch_max,
                            max(1, settings.search_memory_bytes // (64 * 8192)),
                        )
                        statement = text(
                            "SELECT proof FROM platform.exact_search_snapshot_item WHERE token_hash=:token ORDER BY ordinal"
                        ).execution_options(yield_per=fetch_size)
                        with connection.execute(statement, {"token": token_hash}).yield_per(
                            fetch_size
                        ) as rows:
                            for partition in rows.partitions(fetch_size):
                                check_deadline()
                                proofs = [r[0] for r in partition]
                                for hit in restore(
                                    connection,
                                    context.tenant_id,
                                    generation["generation_id"],
                                    proofs,
                                    schema,
                                    grouping,
                                    settings.search_verification_batch_size,
                                    max_payload_bytes=proof_bytes,
                                ):
                                    spool.append(hit)
                                phases = current.get()
                                if phases is not None:
                                    phases["verification_input_count"] = phases.get(
                                        "verification_input_count", 0
                                    ) + len(proofs)
                        record("cursor_canonical_verification", started)
                    else:
                        preview_now = connection.execute(
                            text("SELECT clock_timestamp()")
                        ).scalar_one()
                        pages = CandidatePages(
                            adapter,
                            generation["physical_index"],
                            freeze_time(body, preview_now.isoformat()),
                            context.tenant_id,
                            settings,
                            size,
                            rich=schema.startswith("catalog-index-"),
                        )
                        preview_groups: set[str] = set()
                        # closing guarantees PIT deletion even when a proof,
                        # disk, memory or execution budget aborts the consumer.
                        with closing(iter(pages)) as batches:
                            for candidates in batches:
                                verified = _verified(
                                    connection,
                                    context.tenant_id,
                                    generation["generation_id"],
                                    candidates,
                                    schema,
                                    grouping,
                                    batch_size=settings.search_verification_batch_size,
                                    max_payload_bytes=proof_bytes,
                                    retain_catalog_witness=True,
                                )
                                eligible = presented = 0
                                for hit in verified:
                                    spool.append(hit)
                                    if offer_scope_required(
                                        artifact, request
                                    ) and not qualifying_offers(
                                        hit, artifact, request, preview_now
                                    ):
                                        continue
                                    eligible += 1
                                    key = (
                                        hit.get("group_key", hit["item_id"])
                                        if request.grouping == "canonical_group"
                                        else hit["item_id"]
                                    )
                                    # Once page filling completes, no preview
                                    # state grows; global grouping is done later.
                                    if (
                                        pages.presented + presented < size
                                        and key not in preview_groups
                                    ):
                                        preview_groups.add(key)
                                        presented += 1
                                pages.observe(eligible, presented)
                    result = aggregate(
                        connection,
                        spool,
                        artifact,
                        request,
                        generation,
                        settings,
                        claims,
                        token_hash,
                        nonce,
                        position,
                        building=cursor is None,
                    )
                    if checkpoint:
                        checkpoint("before_session_commit")
                if checkpoint:
                    checkpoint("after_session_commit")
        # A committed snapshot has not been handed to the caller until the
        # execution context's final deadline check also succeeds.
        retained = result.next_cursor is not None
        return result
    except EngineFailure as exc:
        if exc.code == "ENGINE_RESPONSE_BYTE_LIMIT":
            raise AcceptanceError(
                429, "SEARCH_MEMORY_LIMIT", "Candidate response byte budget exhausted."
            ) from exc
        raise AcceptanceError(
            503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
        ) from exc
    except OSError as exc:
        raise AcceptanceError(
            503,
            "SEARCH_STORAGE_UNAVAILABLE",
            "Search snapshot storage is unavailable.",
            retryable=True,
        ) from exc
    finally:
        if reserved and not retained:
            # A failed/one-page build cannot consume the source quota. Process
            # death remains conservatively reserved until bounded DB expiry.
            release(engine, claims, token_hash)
