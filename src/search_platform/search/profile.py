"""Execute one verified immutable compiled profile; admit only complete bounded results."""

import base64
import hashlib
import hmac
import math
import re
import secrets
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Connection, Engine, text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import (
    FacetBucket,
    FacetMetadata,
    ProfileSearchRequest,
    ProfileSearchResponse,
)
from search_platform.contracts.search import SearchItem
from search_platform.contracts.text_matching import TextMode, validate_text_mode
from search_platform.indexing.document import canonical_json
from search_platform.indexing.store import lock_resource
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import current, timed
from search_platform.search.admission import check_deadline
from search_platform.search.normalization import normalize_query_text
from search_platform.search.protected_identifiers import identifier_constraints
from search_platform.search.service import _matches_candidate
from search_platform.search.text_matching import clause as text_clause
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def invalid(code: str = "INVALID_SEARCH_REQUEST") -> AcceptanceError:
    return AcceptanceError(400, code, "Search request does not match its compiled profile.")


@timed("query_construction")
def compile_query(
    artifact: CompiledLexicalRegistry,
    request: ProfileSearchRequest,
    tenant: str,
    *,
    analyzed_alternatives: Sequence[str] = (),
    text_mode: TextMode = "any_words",
    minimum_text_terms: int = 1,
) -> tuple[dict[str, Any], int, str]:
    query = normalize_query_text(request.q)
    if not query:
        raise invalid()
    try:
        validate_text_mode(query, text_mode, bool(request.protected_identifiers))
    except ValueError as exc:
        raise invalid() from exc
    if text_mode not in ("any_words", "all_words") and analyzed_alternatives:
        raise invalid()
    from search_platform.search.catalog_profile import clauses, offer_scope_required

    root, offer = clauses(artifact, request)
    root.extend(identifier_constraints(artifact, request.protected_identifiers))
    rich = artifact.index_contract.schema_version.startswith("catalog-index-")
    if (
        request.grouping != "none"
        and artifact.grouping is not None
        and artifact.grouping.mode == "none"
    ):
        raise invalid()
    if request.grouping != "none" and (
        not rich or not any(f.path == "group_id" for f in artifact.registry_fields)
    ):
        raise invalid()
    configured_facets = {field.name for field in artifact.facet_contract}
    if any(name not in configured_facets for name in request.facets):
        raise invalid()
    if offer_scope_required(artifact, request):
        root.append({"nested": {"path": "offers", "query": {"bool": {"filter": offer}}}})
    sorting: list[dict[str, Any]] = [{"_score": "desc"}, {"item_id": "asc"}]
    if request.sort is not None:
        definition = next(
            (field for field in artifact.sort_contract.fields if field.name == request.sort.field),
            None,
        )
        if definition is None or request.sort.direction not in definition.directions:
            raise invalid()
        if definition.path == "item_id":
            sorting = [{"item_id": request.sort.direction}]
        else:
            rule: dict[str, Any] = {"order": request.sort.direction, "missing": "_last"}
            if definition.path.startswith("offers."):
                rule.update(
                    mode="min" if request.sort.direction == "asc" else "max",
                    nested={"path": "offers", "filter": {"bool": {"filter": offer}}},
                )
            if definition.path.startswith("attributes."):
                from search_platform.search.catalog_profile import attribute_selector

                rule.update(
                    mode="min" if request.sort.direction == "asc" else "max",
                    nested={
                        "path": "attributes",
                        "filter": {"bool": {"filter": attribute_selector(definition)}},
                    },
                )
            sorting = [{definition.path: rule}, {"item_id": "asc"}]
    size = request.size or artifact.pagination_contract.default_size
    if size > artifact.pagination_contract.maximum_size:
        raise invalid()
    analyzed_queries = tuple(dict.fromkeys((query, *analyzed_alternatives)))
    if len(analyzed_queries) > 3 or any(
        not value or len(value) > 256 or normalize_query_text(value) != value
        for value in analyzed_queries
    ):
        raise invalid()
    lexical_fields = [
        (field, value)
        for field in artifact.search_contract.fields
        for value in (analyzed_queries if field.query_mode == "match" else (query,))
    ]
    lexical = [
        text_clause(field, value, text_mode, minimum_terms=minimum_text_terms)
        for field, value in lexical_fields
    ]
    lexical = [
        {
            "nested": {
                "path": "offers",
                "score_mode": "max",
                "query": {"bool": {"must": [clause], "filter": offer}},
            }
        }
        if field.path.startswith("offers.")
        else clause
        for (field, _), clause in zip(lexical_fields, lexical, strict=True)
    ]
    from search_platform.search.catalog_profile import attribute_selector

    lexical = [
        {
            "nested": {
                "path": "attributes",
                "score_mode": "max",
                "query": {"bool": {"must": [clause], "filter": attribute_selector(field)}},
            }
        }
        if field.path.startswith("attributes.")
        else clause
        for (field, _), clause in zip(lexical_fields, lexical, strict=True)
    ]
    mandatory = [
        {
            field.operator: {
                field.path: tenant if field.value == "authenticated_tenant" else field.value
            }
        }
        for field in artifact.search_contract.mandatory_filters
    ]
    body = {
        "query": {
            "bool": {
                "should": lexical,
                "minimum_should_match": 0 if request.protected_identifiers else 1,
                "filter": mandatory + sorted(root, key=canonical_json),
            }
        },
        "sort": sorting,
    }
    fingerprint = hashlib.sha256(
        canonical_json(
            {
                "body": body,
                "facets": sorted(request.facets),
                "size": size,
                **(
                    {
                        "grouping": request.grouping,
                        "currency": request.currency,
                        "scale": request.amount_scale,
                    }
                    if rich
                    else {}
                ),
            }
        ).encode()
    ).hexdigest()
    return body, size, fingerprint


def _token(nonce: str, position: int, settings: Settings) -> str:
    payload = (
        base64.urlsafe_b64encode(
            base64.urlsafe_b64decode(nonce + "=") + position.to_bytes(2, "big")
        )
        .decode()
        .rstrip("=")
    )
    signature = hmac.new(
        settings.auth_signing_key.get_secret_value().encode(),
        ("profile-search-v1:" + payload).encode(),
        hashlib.sha256,
    ).hexdigest()
    return "v1." + payload + "." + signature


def _decode(token: str, settings: Settings) -> tuple[str, int, str]:
    if re.fullmatch(r"v1\.[A-Za-z0-9_-]{46}\.[0-9a-f]{64}", token) is None:
        raise invalid("INVALID_SEARCH_CURSOR")
    payload = base64.urlsafe_b64decode(token.split(".")[1] + "==")
    nonce = base64.urlsafe_b64encode(payload[:32]).decode().rstrip("=")
    position = int.from_bytes(payload[32:], "big")
    if not 1 <= position <= 999 or not hmac.compare_digest(
        token, _token(nonce, position, settings)
    ):
        raise invalid("INVALID_SEARCH_CURSOR")
    return hashlib.sha256(nonce.encode()).hexdigest(), position, nonce


def release_cursor(engine: Engine, settings: Settings, claims: Claims, cursor: str) -> None:
    """Explicitly end a private snapshot without changing pagination replay semantics."""
    if cursor.startswith("v2."):
        from search_platform.search.exact_snapshot import decode, release

        token_hash, _, _ = decode(cursor, settings)
        if not release(engine, claims, token_hash):
            raise AcceptanceError(404, "SEARCH_CURSOR_NOT_FOUND", "Search cursor not found.")
        return
    token_hash, _, _ = _decode(cursor, settings)
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        connection.execute(
            text("SELECT set_config('app.release_cursor_hash',:token,true)"),
            {"token": token_hash},
        )
        deleted = connection.execute(
            text("""DELETE FROM platform.search_cursor
              WHERE token_hash=:token AND principal_id=:principal
                AND credential_version=:credential RETURNING token_hash"""),
            {"token": token_hash, "principal": claims.sub, "credential": claims.credential_version},
        ).scalar_one_or_none()
        if deleted is None:
            raise AcceptanceError(404, "SEARCH_CURSOR_NOT_FOUND", "Search cursor not found.")


@timed("candidate_scan")
def _scan(
    adapter: OpenSearch, name: str, body: dict[str, Any], tenant: str, *, rich: bool = False
) -> list[dict[str, Any]]:
    response = adapter.request(
        "POST",
        f"/{name}/_search/point_in_time",
        params={"keep_alive": "120s", "allow_partial_pit_creation": "false"},
    )
    if response.status_code != 200:
        raise EngineFailure("ENGINE_PIT_UNAVAILABLE")
    try:
        payload = response.json()
    except ValueError as exc:
        raise EngineFailure("ENGINE_PIT_INVALID") from exc
    if not isinstance(payload, dict):
        raise EngineFailure("ENGINE_PIT_INVALID")
    pit = payload.get("pit_id")
    if not isinstance(pit, str) or not 1 <= len(pit) <= 16384:
        raise EngineFailure("ENGINE_PIT_INVALID")
    results: list[dict[str, Any]] = []
    try:
        shards = payload.get("_shards")
        if (
            not isinstance(shards, dict)
            or type(shards.get("failed")) is not int
            or shards["failed"] != 0
            or type(shards.get("total")) is not int
            or shards["total"] < 1
            or type(shards.get("successful")) is not int
            or shards.get("successful") != shards["total"]
        ):
            raise EngineFailure("ENGINE_PIT_INCOMPLETE")
        # Fetch one bounded snapshot, including one overflow sentinel. A short
        # result proves completeness without repeated 100-hit engine requests.
        check_deadline()
        request = {
            **body,
            "size": 1001,
            "pit": {"id": pit},
            "_source": [
                "tenant_id",
                "item_id",
                "incarnation",
                "canonical_revision",
                "projection_revision",
                "projection_hash",
                "title",
            ],
        }
        if rich:
            from search_platform.catalog.projection import ROOT_TYPES

            request["_source"] += list(ROOT_TYPES) + [
                "offers",
                "attributes",
                "catalog_dependencies",
            ]
        response = adapter.request("POST", "/_search", json=request)
        if response.status_code != 200:
            raise EngineFailure("ENGINE_SEARCH_FAILED")
        try:
            payload = response.json()
        except ValueError as exc:
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID") from exc
        if not isinstance(payload, dict):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        hits = _parse_page(adapter, payload, body, tenant, 1001, rich=rich)
        results.extend(hits)
        if len(results) > 1000:
            raise AcceptanceError(
                429,
                "SEARCH_ADMISSION_LIMIT",
                "Exact search exceeds the admitted 1000-candidate bound.",
            )
        if len({hit["item_id"] for hit in results}) != len(results):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        phases = current.get()
        if phases is not None:
            phases["candidate_count"] = len(results)
            if type(payload.get("took")) is int:
                phases["opensearch_took_ms"] = payload["took"]
        return results
    finally:
        try:
            adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": [pit]})
        except EngineFailure:
            # The engine's bounded lifetime also reclaims contexts after process death.
            pass


def _parse_page(
    adapter: OpenSearch,
    payload: dict[str, Any],
    body: dict[str, Any],
    tenant: str,
    size: int,
    *,
    rich: bool,
) -> list[dict[str, Any]]:
    if rich:
        from search_platform.catalog.projection import ROOT_TYPES

        extras = []
        raw_results = payload.get("hits")
        if not isinstance(raw_results, dict) or not isinstance(raw_results.get("hits"), list):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        sanitized = {**payload, "hits": {**raw_results, "hits": []}}
        base = {
            "tenant_id",
            "item_id",
            "incarnation",
            "canonical_revision",
            "projection_revision",
            "projection_hash",
            "title",
        }
        for raw in raw_results["hits"]:
            if not isinstance(raw, dict) or not isinstance(raw.get("_source"), dict):
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
            source = raw["_source"]
            if not set(source) <= base | set(ROOT_TYPES) | {
                "offers",
                "attributes",
                "catalog_dependencies",
            }:
                raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
            extras.append({k: v for k, v in source.items() if k not in base})
            # Candidate validation needs only the small identity envelope.
            # Rich extras remain read-only and must still match canonical
            # dependency proofs in _verified; do not clone the entire tree.
            sanitized["hits"]["hits"].append(
                {**raw, "_source": {k: v for k, v in source.items() if k in base}}
            )
        hits = adapter.parse_candidate_payload(sanitized, size, tenant)
        for hit, extra in zip(hits, extras, strict=True):
            hit.update(extra)
    else:
        hits = adapter.parse_candidate_payload(payload, size, tenant)
    shards = payload["_shards"]
    if (
        type(shards.get("total")) is not int
        or shards["total"] < 1
        or type(shards.get("successful")) is not int
        or shards["successful"] != shards["total"]
    ):
        raise EngineFailure("ENGINE_SEARCH_INCOMPLETE")
    raw_hits = payload["hits"]["hits"]
    for hit, raw in zip(hits, raw_hits, strict=True):
        order = raw.get("sort")
        if (
            not isinstance(order, list)
            or len(order) != len(body["sort"])
            or order[-1] != hit["item_id"]
            or any(
                value is not None
                and type(value) not in (str, int, float)
                or (type(value) is float and not math.isfinite(value))
                for value in order
            )
        ):
            raise EngineFailure("ENGINE_SEARCH_RESPONSE_INVALID")
        hit["order"] = order
    return hits


def _candidate_proofs(
    connection: Connection,
    tenant: str,
    generation: Any,
    hits: list[dict[str, Any]],
    batch_size: int = 100,
    *,
    max_payload_bytes: int | None = None,
    catalog_digest_only: bool = False,
    include_catalog_digest: bool = False,
) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    if not 1 <= batch_size <= 100:
        raise ValueError("Canonical proof batch must be between 1 and 100")
    if max_payload_bytes is not None and (
        type(max_payload_bytes) is not int or max_payload_bytes < 1
    ):
        raise ValueError("Canonical payload byte budget must be positive")
    if not hits:
        return evidence
    batches = []
    for offset in range(0, len(hits), batch_size):
        batch = hits[offset : offset + batch_size]
        batches.append(
            {
                "items": [hit["item_id"] for hit in batch],
                "rich": [
                    hit["item_id"]
                    for hit in batch
                    if "catalog_dependencies" in hit or "rich_digest" in hit
                ],
            }
        )
    # Each existing authority function still receives at most batch_size IDs.
    # Execute these bounded groups in one statement, avoiding a client round trip
    # for each group in an already bounded candidate page.
    prefix = """WITH batches AS MATERIALIZED (
      SELECT ARRAY(SELECT jsonb_array_elements_text(b->'items')) AS items,
        ARRAY(SELECT jsonb_array_elements_text(b->'rich')) AS rich
      FROM jsonb_array_elements(CAST(:batches AS jsonb)) b)
      """
    statement = (
        prefix
        + """SELECT v.* FROM batches b CROSS JOIN LATERAL
      platform.search_candidate_proofs(:tenant,:generation,b.items) v"""
    )
    if any(batch["rich"] for batch in batches):
        statement = (
            prefix
            + """SELECT r.* FROM batches b CROSS JOIN LATERAL (
          WITH visible AS MATERIALIZED (
            SELECT * FROM platform.search_candidate_proofs(:tenant,:generation,b.items)),
          catalog AS MATERIALIZED (
            SELECT * FROM platform.catalog_candidate_payloads(:tenant,b.rich)
            WHERE cardinality(b.rich)>0)
          SELECT v.*,p.source_id,p.catalog,p.dependencies_current FROM visible v
            LEFT JOIN catalog p USING(item_id)) r"""
        )
        if catalog_digest_only:
            statement = (
                prefix
                + ", evidence AS MATERIALIZED ("
                + statement[len(prefix) :]
                + """ ), usage AS MATERIALIZED (
                  SELECT COALESCE(sum(octet_length(catalog::text)),0) AS bytes FROM evidence)
                SELECT item_id,projection_revision,canonical_revision,incarnation,
                materialization_hash,title,source_id,dependencies_current,
                encode(sha256(convert_to(catalog::text,'UTF8')),'hex') AS catalog_digest,
                (CAST(:payload_bytes AS bigint) IS NOT NULL
                  AND u.bytes>CAST(:payload_bytes AS bigint)) AS payload_budget_exceeded
                FROM evidence CROSS JOIN usage u"""
            )
        elif max_payload_bytes is not None:
            # Check canonical JSONB size on the server before Psycopg decodes
            # any catalog payload. Compact cursor rows alone cannot bound the
            # much larger canonical bodies reconstructed during continuation.
            statement = (
                prefix
                + ", evidence AS MATERIALIZED ("
                + statement[len(prefix) :]
                + """), usage AS MATERIALIZED (
              SELECT COALESCE(sum(octet_length(catalog::text)),0) AS bytes FROM evidence)
              SELECT e.item_id,e.projection_revision,e.canonical_revision,e.incarnation,
                e.materialization_hash,e.title,e.source_id,e.dependencies_current,
                """
                + (
                    "encode(sha256(convert_to(e.catalog::text,'UTF8')),'hex') AS catalog_digest,"
                    if include_catalog_digest
                    else ""
                )
                + """
                CASE WHEN u.bytes<=:payload_bytes THEN e.catalog END AS catalog,
                u.bytes>:payload_bytes AS payload_budget_exceeded
              FROM evidence e CROSS JOIN usage u"""
            )
        elif include_catalog_digest:
            statement = (
                prefix
                + ", evidence AS MATERIALIZED ("
                + statement[len(prefix) :]
                + """ ) SELECT evidence.*,
                encode(sha256(convert_to(catalog::text,'UTF8')),'hex') AS catalog_digest
                FROM evidence"""
            )
    check_deadline()
    rows = list(
        connection.execute(
            text(statement),
            {
                "tenant": tenant,
                "generation": generation,
                "batches": canonical_json(batches),
                "payload_bytes": max_payload_bytes,
            },
        ).mappings()
    )
    check_deadline()
    phases = current.get()
    if phases is not None:
        phases["proof_rows_returned"] = phases.get("proof_rows_returned", 0) + len(rows)
        phases["proof_round_trips"] = phases.get("proof_round_trips", 0) + 1
        phases["proof_input_count"] = phases.get("proof_input_count", 0) + len(hits)
        phases["proof_attempt_batches"] = phases.get("proof_attempt_batches", 0) + len(batches)
    if any(row.get("payload_budget_exceeded") for row in rows):
        raise AcceptanceError(
            429, "SEARCH_MEMORY_LIMIT", "Canonical verification payload byte budget exhausted."
        )
    evidence.update({row["item_id"]: row for row in rows})
    return evidence


def _same_json(left: Any, right: Any) -> bool:
    """Compare canonical JSON evidence without Python's bool/int/float aliases."""
    pending = [(left, right)]
    while pending:
        actual, expected = pending.pop()
        if type(actual) is not type(expected):
            return False
        if type(actual) is dict:
            if actual.keys() != expected.keys():
                return False
            pending.extend((actual[key], expected[key]) for key in actual)
        elif type(actual) is list:
            if len(actual) != len(expected):
                return False
            pending.extend(zip(actual, expected, strict=True))
        elif type(actual) is float:
            # Canonical JSON distinguishes signed zero and rejects nonfinite numbers.
            if not math.isfinite(actual) or actual.hex() != expected.hex():
                return False
        elif type(actual) in (str, int, bool, type(None)):
            if actual != expected:
                return False
        else:
            return False
    return True


@timed("canonical_verification")
def _verified(
    connection: Connection,
    tenant: str,
    generation: Any,
    hits: list[dict[str, Any]],
    schema: str = "catalog-index-v1",
    grouping: dict[str, Any] | None = None,
    *,
    batch_size: int = 100,
    max_payload_bytes: int | None = None,
    retain_catalog_witness: bool = False,
) -> list[dict[str, Any]]:
    from search_platform.indexing.document import catalog_index_fields

    base = {
        "tenant_id",
        "item_id",
        "incarnation",
        "canonical_revision",
        "projection_revision",
        "projection_hash",
        "title",
        "order",
    }

    def verify_batch(batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        evidence = _candidate_proofs(
            connection,
            tenant,
            generation,
            batch,
            batch_size,
            max_payload_bytes=max_payload_bytes,
            include_catalog_digest=retain_catalog_witness,
        )
        verified = []
        for hit in batch:
            if schema.startswith("catalog-index-") and "catalog_dependencies" not in hit:
                continue
            proof = evidence.get(hit["item_id"])
            if proof is None or not _matches_candidate(proof, hit):
                continue
            if "catalog_dependencies" in hit:
                if proof["source_id"] is None or not proof["dependencies_current"]:
                    continue
                expected = catalog_index_fields(
                    proof["catalog"], tenant, hit["item_id"], proof["source_id"], schema, grouping
                )
                if not _same_json(
                    {key: value for key, value in hit.items() if key not in base}, expected
                ):
                    continue
                if retain_catalog_witness:
                    hit = {
                        **hit,
                        "_catalog_witness": {
                            "digest": proof["catalog_digest"],
                            "source": proof["source_id"],
                        },
                    }
            verified.append(hit)
        return verified

    results = []
    pending = [hits]
    while pending:
        batch = pending.pop()
        try:
            results.extend(verify_batch(batch))
        except AcceptanceError as exc:
            if exc.error.code != "SEARCH_MEMORY_LIMIT" or len(batch) <= 1:
                raise
            # Retry smaller proof groups in the same PostgreSQL snapshot. No
            # catalog from the rejected group was decoded, and processing left
            # before right preserves the engine's deterministic order.
            middle = len(batch) // 2
            pending.extend((batch[middle:], batch[:middle]))
            phases = current.get()
            if phases is not None:
                phases["proof_byte_retries"] = phases.get("proof_byte_retries", 0) + 1
    phases = current.get()
    if phases is not None:
        phases["verified_count"] = phases.get("verified_count", 0) + len(results)
        phases["verification_input_count"] = phases.get("verification_input_count", 0) + len(hits)
        phases["proof_batches"] = phases.get("proof_batches", 0) + math.ceil(len(hits) / batch_size)
    return results


@timed("search_execution")
def execute(
    engine: Engine | Connection,
    adapter: OpenSearch,
    settings: Settings,
    claims: Claims,
    request: ProfileSearchRequest,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> ProfileSearchResponse:
    if (request.cursor is None and settings.search_scalable_enabled) or (
        request.cursor is not None and request.cursor.startswith("v2.")
    ):
        from search_platform.search.scalable import run

        return run(engine, adapter, settings, claims, request, checkpoint=checkpoint)
    session: dict[str, Any] | None = None
    cursor_data = _decode(request.cursor, settings) if request.cursor is not None else None
    with authenticated_transaction(
        engine.execution_options(isolation_level="REPEATABLE READ"), claims, compact=True
    ) as (connection, context):
        generation = (
            connection.execute(
                text(
                    "SELECT *,clock_timestamp()+interval '120 seconds' AS search_cursor_expiry FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                ),
                {"tenant": context.tenant_id},
            )
            .mappings()
            .one_or_none()
        )
        if generation is None or generation["generation_plan_id"] is None:
            if cursor_data is not None:
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            raise AcceptanceError(
                409,
                "COMPILED_PROFILE_REQUIRED",
                "A managed compiled serving generation is required.",
            )
        lock_resource(connection, generation["generation_id"], shared=True)
        compiled_index_construction._verify_plan_binding(connection, generation)
        artifact = compiled_index_construction._load_artifact(connection, generation)
        position = 0
        nonce = secrets.token_urlsafe(32)
        expiry = generation["search_cursor_expiry"]
        if request.cursor is not None:
            assert cursor_data is not None
            token_hash, position, nonce = cursor_data
            row = (
                connection.execute(
                    text(
                        "SELECT *,expires_at>clock_timestamp() AS live FROM platform.search_cursor WHERE token_hash=:token"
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
            ):
                raise invalid("INVALID_SEARCH_CURSOR")
            if not row["live"]:
                raise AcceptanceError(410, "SEARCH_CURSOR_EXPIRED", "Search cursor expired.")
            if (
                row["generation_id"] != generation["generation_id"]
                or row["generation_version"] != generation["version"]
                or row["generation_epoch"] != generation["epoch"]
                or row["compiled_semantic_digest"] != generation["compiled_semantic_digest"]
            ):
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            body, size, fingerprint = compile_query(artifact, request, context.tenant_id)
            if row["request_hash"] != fingerprint:
                raise invalid("SEARCH_CURSOR_MISMATCH")
            hits = row["results"]
            if (
                _verified(
                    connection,
                    context.tenant_id,
                    generation["generation_id"],
                    hits,
                    artifact.index_contract.schema_version,
                    artifact.grouping.model_dump(mode="json")
                    if artifact.grouping is not None
                    else None,
                )
                != hits
            ):
                raise AcceptanceError(
                    409, "SEARCH_CURSOR_STALE", "Canonical serving evidence changed."
                )
            expiry = row["expires_at"]
            if position >= len(hits) or position % size:
                raise invalid("INVALID_SEARCH_CURSOR")
        else:
            body, size, fingerprint = compile_query(artifact, request, context.tenant_id)
            try:
                candidates = _scan(
                    adapter,
                    generation["physical_index"],
                    body,
                    context.tenant_id,
                    rich=artifact.index_contract.schema_version.startswith("catalog-index-"),
                )
            except EngineFailure as exc:
                raise AcceptanceError(
                    503, "SEARCH_UNAVAILABLE", "Search is temporarily unavailable.", retryable=True
                ) from exc
            hits = _verified(
                connection,
                context.tenant_id,
                generation["generation_id"],
                candidates,
                artifact.index_contract.schema_version,
                artifact.grouping.model_dump(mode="json")
                if artifact.grouping is not None
                else None,
            )
        from search_platform.search.catalog_profile import (
            offer_scope_required,
            qualifying_offers,
            values,
        )

        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        eligible_offers = {
            hit["item_id"]: qualifying_offers(hit, artifact, request, now) for hit in hits
        }
        if offer_scope_required(artifact, request) and any(
            not eligible_offers[hit["item_id"]] for hit in hits
        ):
            if request.cursor is not None:
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Offer eligibility changed.")
            hits = [hit for hit in hits if eligible_offers[hit["item_id"]]]
        presented = []
        seen_groups: set[str] = set()
        for hit in hits:
            key = (
                hit.get("group_key", hit["item_id"])
                if request.grouping == "canonical_group"
                else hit["item_id"]
            )
            if key not in seen_groups:
                seen_groups.add(key)
                presented.append(hit)
        next_cursor = None
        if position >= len(presented) and position:
            raise invalid("INVALID_SEARCH_CURSOR")
        if position + size < len(presented):
            next_cursor = _token(nonce, position + size, settings)
            if request.cursor is None:
                encoded_hits = canonical_json(hits)
                if len(encoded_hits.encode()) > 2097152:
                    raise AcceptanceError(
                        429, "SEARCH_ADMISSION_LIMIT", "Search snapshot exceeds its byte budget."
                    )
                session = {
                    "bucket": generation["placement_bucket"],
                    "tenant": context.tenant_id,
                    "source": context.source_id,
                    "token": hashlib.sha256(nonce.encode()).hexdigest(),
                    "principal": claims.sub,
                    "credential": claims.credential_version,
                    "generation": generation["generation_id"],
                    "version": generation["version"],
                    "epoch": generation["epoch"],
                    "digest": generation["compiled_semantic_digest"],
                    "request": fingerprint,
                    "results": encoded_hits,
                    "position": size,
                    "expiry": expiry,
                }
        definitions = {f.name: f for f in artifact.facet_contract}
        facet_counts = {
            name: Counter(
                v
                for hit in hits
                for v in values(
                    hit, definitions[name].path, eligible_offers[hit["item_id"]], definitions[name]
                )
            )
            for name in request.facets
        }
        limits = {f.name: f.bucket_limit for f in artifact.facet_contract}
        facets = {
            name: [
                FacetBucket(value=v, count=c)
                for v, c in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[
                    : limits[name]
                ]
            ]
            for name, counts in sorted(facet_counts.items())
        }
        selected = {}
        definition = next(
            (
                f
                for f in artifact.sort_contract.fields
                if request.sort is not None and f.name == request.sort.field
            ),
            None,
        )
        for hit in presented[position : position + size]:
            offers = eligible_offers[hit["item_id"]]
            if offers:
                offers = sorted(offers, key=lambda o: o["offer_id"])
                if definition is not None and definition.path.startswith("offers."):
                    assert request.sort is not None
                    key = definition.path[7:]
                    present = [o for o in offers if o.get(key) is not None]
                    if present:
                        boundary = (min if request.sort.direction == "asc" else max)(
                            value
                            for o in present
                            for value in (o[key] if isinstance(o[key], list) else [o[key]])
                        )
                        offers = [
                            o
                            for o in present
                            if boundary in (o[key] if isinstance(o[key], list) else [o[key]])
                        ]
                selected[hit["item_id"]] = offers[0]["offer_id"]
        result = ProfileSearchResponse(
            items=[
                SearchItem(item_id=hit["item_id"], title=hit["title"])
                for hit in presented[position : position + size]
            ],
            item_total=len(hits),
            group_total=len(presented) if request.grouping == "canonical_group" else None,
            selected_offers=selected,
            facets=facets,
            facet_metadata={
                name: FacetMetadata(complete=len(facet_counts[name]) <= limits[name])
                for name in sorted(request.facets)
            },
            next_cursor=next_cursor,
            compiled_semantic_digest=generation["compiled_semantic_digest"],
            generation_id=str(generation["generation_id"]),
        )
    if session is not None:
        # A budget-held Connection retains the read phase's isolation level.
        # Start the serialized quota/write phase with current committed rows;
        # a snapshot taken before its advisory lock can see already-deleted
        # expired cursors and abort on a concurrent cleanup.
        with authenticated_transaction(
            engine.execution_options(isolation_level="READ COMMITTED"), claims, compact=True
        ) as (connection, _):
            lock_resource(connection, session["generation"], shared=True)
            if not connection.execute(
                text("""SELECT 1 FROM platform.search_generation WHERE tenant_id=:tenant
              AND generation_id=:generation AND version=:version AND epoch=:epoch AND state='active'"""),
                session,
            ).scalar_one_or_none():
                raise AcceptanceError(409, "SEARCH_CURSOR_STALE", "Serving generation changed.")
            connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": "search-cursor:" + session["tenant"] + ":" + session["source"]},
            )
            count, live = connection.execute(
                text("""WITH expired AS (
                  DELETE FROM platform.search_cursor WHERE expires_at<=clock_timestamp()
                ) SELECT count(*)+(SELECT count(*) FROM platform.exact_search_snapshot
                  WHERE expires_at>clock_timestamp()),:expiry>clock_timestamp() FROM platform.search_cursor
                  WHERE expires_at>clock_timestamp()"""),
                session,
            ).one()
            if count >= settings.search_cursor_limit:
                raise AcceptanceError(429, "SEARCH_CURSOR_LIMIT", "Too many active source cursors.")
            if not live:
                raise AcceptanceError(429, "SEARCH_DEADLINE", "Search snapshot deadline exceeded.")
            stored = connection.execute(
                text("""WITH snapshot AS MATERIALIZED (SELECT CAST(:results AS jsonb) AS results)
              INSERT INTO platform.search_cursor
              (placement_bucket,tenant_id,source_id,token_hash,principal_id,credential_version,
               generation_id,generation_version,generation_epoch,compiled_semantic_digest,
               request_hash,results,position,expires_at)
              SELECT :bucket,:tenant,:source,:token,:principal,:credential,:generation,:version,:epoch,
                      :digest,:request,results,:position,:expiry FROM snapshot
              WHERE octet_length(results::text)<=2097152 RETURNING token_hash"""),
                session,
            ).scalar_one_or_none()
            if stored is None:
                raise AcceptanceError(
                    429, "SEARCH_ADMISSION_LIMIT", "Search snapshot exceeds its byte budget."
                )
            if checkpoint:
                checkpoint("before_session_commit")
    if checkpoint:
        checkpoint("after_session_commit")
    return result
