"""Durable SDK routing: authenticate, assign and commit before paid backend I/O."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import Connection, Engine, text
from sqlalchemy.engine import RowMapping

from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualCursor
from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.measurement import store as measurement
from search_platform.measurement.references import enabled_for, request_digest, sign
from search_platform.routing.assignment import decide
from search_platform.routing.contracts import AdapterResponse, Decision, Policy, RouteInput
from search_platform.tenancy.authentication import Claims, authenticated_transaction

MAX_SOURCE_ROWS = 100000


def _scope(claims: Claims) -> dict[str, Any]:
    return {"tenant": claims.tenant_id, "source": claims.source_id}


def _capacity(connection: Connection, claims: Claims, table: str, additional: int = 1) -> None:
    if table not in {
        "routing_policy_revision",
        "routing_policy_audit",
        "routing_policy_current",
        "routing_assignment",
        "routing_request",
        "routing_token",
    }:
        raise ValueError("Unknown routing table")
    count = connection.execute(
        text(
            f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source"
        ),
        _scope(claims),
    ).scalar_one()
    if count + additional > MAX_SOURCE_ROWS:
        raise AcceptanceError(
            429,
            "ROUTING_LIMIT_REACHED",
            "Routing retention quota reached; run scoped purge.",
            retryable=True,
        )


def _body_hash(request: RouteInput) -> str:
    # The caller-generated request UUID may change on a same-paid-key retry.
    values = {
        "session_id": str(request.session_id),
        "journey_id": str(request.journey_id) if request.journey_id else None,
        "search": request.search.model_dump(mode="json", exclude_unset=True),
    }
    return hashlib.sha256(canonical_json(values).encode("utf-8")).hexdigest()


def _key_hash(claims: Claims, key: SecretStr) -> str:
    return hashlib.sha256(
        canonical_json(
            ["routing-paid-key-v1", claims.tenant_id, claims.source_id, key.get_secret_value()]
        ).encode("utf-8")
    ).hexdigest()


def _token_hash(claims: Claims, journey: UUID, kind: str, token: str) -> str:
    return hashlib.sha256(
        canonical_json(
            [
                "routing-native-token-v1",
                claims.tenant_id,
                claims.source_id,
                str(journey),
                kind,
                token,
            ]
        ).encode("utf-8")
    ).hexdigest()


def _decision(row: RowMapping, *, duplicate: bool = False) -> Decision:
    names = (
        "tenant_id",
        "source_id",
        "session_id",
        "request_id",
        "journey_id",
        "experiment_id",
        "arm",
        "target",
        "bucket",
        "eligible",
        "reason",
        "created_at",
        "expires_at",
    )
    return Decision.model_validate(
        {name: row[name] for name in names}
        | {"revision": row["revision"] or 0, "duplicate": duplicate}
    )


def _expired() -> AcceptanceError:
    return AcceptanceError(
        410, "ROUTING_SESSION_EXPIRED", "This routing lifetime expired; use a new session UUID."
    )


def _policy(connection: Connection, claims: Claims) -> Policy | None:
    value = connection.execute(
        text("""SELECT r.policy FROM platform.routing_policy_current c
          JOIN platform.routing_policy_revision r USING(tenant_id,source_id,revision)
          WHERE c.tenant_id=:tenant AND c.source_id=:source"""),
        _scope(claims),
    ).scalar_one_or_none()
    return Policy.model_validate(value) if value is not None else None


def _reference(
    connection: Connection,
    claims: Claims,
    request: RouteInput,
    decision: Decision,
    settings: Settings,
    now: datetime,
    *,
    register: bool,
) -> str | None:
    if not decision.eligible or not enabled_for(settings, claims):
        return None
    if decision.experiment_id != settings.measurement_pilot_id:
        if register and request.journey_id is None:
            raise AcceptanceError(
                409,
                "ROUTING_MEASUREMENT_POLICY_CONFLICT",
                "Routing experiment must match the configured measurement pilot.",
            )
        return None
    row: dict[str, Any] | RowMapping | None
    if register:
        row = measurement.register(
            connection,
            claims,
            search_id=decision.request_id,
            session_id=request.session_id,
            pilot=decision.experiment_id,
            variant=decision.arm,
            request_digest=request_digest(request.search),
            retention_days=settings.measurement_retention_days,
            reference_expires_at=now + timedelta(days=settings.measurement_retention_days),
        )
        if row["variant"] != decision.arm:
            raise AcceptanceError(
                409,
                "ROUTING_MEASUREMENT_ASSIGNMENT_CONFLICT",
                "Measurement session already belongs to another arm; use a new session UUID.",
            )
    else:
        row = (
            connection.execute(
                text("""SELECT * FROM platform.measurement_search WHERE tenant_id=:tenant
              AND source_id=:source AND search_id=:search AND expires_at>:now"""),
                _scope(claims) | {"search": decision.request_id, "now": now},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
    issued = int(row["registered_at"].timestamp())
    retained = int(row["reference_expires_at"].timestamp())
    expiry = min(issued + 900, retained)
    if expiry <= int(now.timestamp()):
        # The routing/billing retry remains pinned after its short observer token expires.
        return None
    try:
        return sign(
            {
                "kind": "search",
                "tenant_id": claims.tenant_id,
                "source_id": claims.source_id,
                "search_id": str(decision.request_id),
                "session_id": str(request.session_id),
                "pilot_id": row["pilot"],
                "variant": row["variant"],
                "request_digest": row["request_digest"],
                "issued_at": issued,
                "expires_at": expiry,
                "retention_expires_at": retained,
            },
            settings,
        )
    except AcceptanceError:
        if not register or request.journey_id is not None:
            return None
        raise


def resolve(
    connection: Connection,
    claims: Claims,
    request: RouteInput,
    settings: Settings,
    secret: SecretStr | bytes | None,
    *,
    enabled: bool,
) -> Decision:
    """Resolve inside an authenticated transaction and the common privacy fence."""
    now = measurement._lock(connection, claims)
    scope = _scope(claims)
    measurement._deleted(connection, scope, request.session_id, now)
    key_hash, body_hash = _key_hash(claims, request.idempotency_key), _body_hash(request)
    prior = (
        connection.execute(
            text("""SELECT * FROM platform.routing_request WHERE tenant_id=:tenant AND source_id=:source
          AND (request_id=:request OR key_hash=:key)"""),
            scope | {"request": request.request_id, "key": key_hash},
        )
        .mappings()
        .all()
    )
    if prior:
        if (
            len(prior) != 1
            or prior[0]["body_hash"] != body_hash
            or prior[0]["key_hash"] != key_hash
        ):
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Routing key belongs to another request."
            )
        if prior[0]["retain_until"] <= now:
            raise _expired()
        decision = _decision(prior[0], duplicate=True)
        reference = _reference(connection, claims, request, decision, settings, now, register=False)
        return decision.model_copy(update={"measurement_reference": reference})

    if isinstance(request.search, ContextualCursor):
        parent = (
            connection.execute(
                text("""SELECT * FROM platform.routing_request WHERE tenant_id=:tenant AND source_id=:source
              AND request_id=:journey AND journey_id=request_id AND session_id=:session"""),
                scope | {"journey": request.journey_id, "session": request.session_id},
            )
            .mappings()
            .one_or_none()
        )
        if parent is None:
            raise AcceptanceError(
                404, "ROUTING_JOURNEY_NOT_FOUND", "Routing journey is unavailable."
            )
        if parent["expires_at"] <= now:
            raise _expired()
        bound = connection.execute(
            text("""SELECT expires_at FROM platform.routing_token WHERE tenant_id=:tenant
              AND source_id=:source AND journey_id=:journey AND kind='cursor' AND token_hash=:hash"""),
            scope
            | {
                "journey": request.journey_id,
                "hash": _token_hash(
                    claims, cast(UUID, request.journey_id), "cursor", request.search.cursor
                ),
            },
        ).scalar_one_or_none()
        if bound is None:
            raise AcceptanceError(
                404, "ROUTING_CURSOR_NOT_FOUND", "Cursor is unavailable for this journey."
            )
        if bound <= now:
            raise _expired()
        decision = _decision(parent).model_copy(
            update={
                "request_id": request.request_id,
                "created_at": now,
                "expires_at": min(parent["expires_at"], bound),
                "reason": "continuation",
            }
        )
        retain_until = parent["retain_until"]
    else:
        lifetime = (
            connection.execute(
                text("""SELECT expires_at,retain_until FROM platform.routing_assignment
              WHERE tenant_id=:tenant AND source_id=:source AND session_id=:session
              ORDER BY created_at,experiment_id LIMIT 1"""),
                scope | {"session": request.session_id},
            )
            .mappings()
            .one_or_none()
        )
        if lifetime is not None and lifetime["expires_at"] <= now:
            raise _expired()
        policy = _policy(connection, claims)
        published = policy is not None
        policy = policy or Policy(revision=1, experiment_id="unconfigured")
        admitted = connection.execute(
            text("""SELECT admitted FROM platform.source_search_policy
              WHERE tenant_id=:tenant AND source_id=:source"""),
            scope,
        ).scalar_one_or_none()
        effective = enabled and settings.routing_enabled and policy.enabled
        eligible = request.eligible and admitted is True and enabled_for(settings, claims)
        trusted = request.model_copy(update={"eligible": eligible})
        assignment = (
            connection.execute(
                text("""SELECT * FROM platform.routing_assignment WHERE tenant_id=:tenant AND source_id=:source
              AND experiment_id=:experiment AND session_id=:session"""),
                scope | {"experiment": policy.experiment_id, "session": request.session_id},
            )
            .mappings()
            .one_or_none()
        )
        if assignment is not None and assignment["expires_at"] <= now:
            raise _expired()
        if assignment is not None and effective and eligible and not request.bot:
            # Persisted assignments survive HMAC key rotation or temporary absence.
            fresh = Decision.model_validate(
                {
                    "tenant_id": claims.tenant_id,
                    "source_id": claims.source_id,
                    "session_id": request.session_id,
                    "request_id": request.request_id,
                    "journey_id": request.request_id,
                    "experiment_id": policy.experiment_id,
                    "revision": assignment["revision"] or 0,
                    "arm": assignment["arm"],
                    "target": assignment["target"],
                    "bucket": assignment["bucket"],
                    "eligible": assignment["eligible"],
                    "reason": assignment["reason"],
                    "created_at": now,
                    "expires_at": assignment["expires_at"],
                }
            )
        else:
            fresh = decide(
                policy,
                trusted,
                tenant_id=claims.tenant_id,
                source_id=claims.source_id,
                secret=secret,
                now=now,
                enabled=effective,
            )
        if not published:
            fresh = fresh.model_copy(update={"revision": 0})
        if assignment is None:
            _capacity(connection, claims, "routing_assignment")
            retain_until = now + timedelta(days=policy.retention_days)
            if lifetime is not None:
                fresh = fresh.model_copy(
                    update={"expires_at": min(fresh.expires_at, lifetime["expires_at"])}
                )
                retain_until = lifetime["retain_until"]
            connection.execute(
                text("""INSERT INTO platform.routing_assignment
                  (tenant_id,source_id,experiment_id,session_id,revision,arm,target,bucket,eligible,reason,
                   created_at,expires_at,retain_until)
                  VALUES(:tenant,:source,:experiment,:session,:revision,:arm,:target,:bucket,:eligible,:reason,
                   :created,:expiry,:retention)"""),
                scope
                | {
                    "experiment": fresh.experiment_id,
                    "session": request.session_id,
                    "revision": fresh.revision or None,
                    "arm": fresh.arm,
                    "target": fresh.target,
                    "bucket": fresh.bucket,
                    "eligible": fresh.eligible,
                    "reason": fresh.reason,
                    "created": now,
                    "expiry": fresh.expires_at,
                    "retention": retain_until,
                },
            )
            decision = fresh
        else:
            retain_until = assignment["retain_until"]
            # Rollback/eligibility applies to NEW first requests. The retained arm
            # stays unchanged so re-enabling and allocation edits cannot reshuffle it.
            decision = fresh.model_copy(update={"expires_at": assignment["expires_at"]})
    _capacity(connection, claims, "routing_request")
    reference = _reference(connection, claims, request, decision, settings, now, register=True)
    connection.execute(
        text("""INSERT INTO platform.routing_request
          (tenant_id,source_id,request_id,journey_id,session_id,experiment_id,revision,key_hash,body_hash,
           search_digest,arm,target,bucket,eligible,reason,created_at,expires_at,retain_until,measurement_search_id)
          VALUES(:tenant,:source,:request,:journey,:session,:experiment,:revision,:key,:body,:search_digest,
           :arm,:target,:bucket,:eligible,:reason,:created,:expiry,:retention,:measurement)"""),
        scope
        | {
            "request": decision.request_id,
            "journey": decision.journey_id,
            "session": request.session_id,
            "experiment": decision.experiment_id,
            "revision": decision.revision or None,
            "key": key_hash,
            "body": body_hash,
            "search_digest": request_digest(request.search),
            "arm": decision.arm,
            "target": decision.target,
            "bucket": decision.bucket,
            "eligible": decision.eligible,
            "reason": decision.reason,
            "created": now,
            "expiry": decision.expires_at,
            "retention": retain_until,
            "measurement": decision.request_id if decision.eligible else None,
        },
    )
    return decision.model_copy(update={"measurement_reference": reference})


def _response_bindings(
    response: AdapterResponse,
) -> tuple[UUID | None, datetime | None, list[tuple[str, str]]]:
    if not 200 <= response.status_code < 300:
        return None, None, []
    try:
        body = json.loads(response.body)
        if not isinstance(body, dict):
            return None, None, []
        generation = UUID(body["generation_id"]) if body.get("generation_id") else None
        context = body.get("context")
        if not isinstance(context, dict):
            return generation, None, []
        expiry = datetime.fromisoformat(context["expires_at"].replace("Z", "+00:00"))
        if expiry.tzinfo is None or expiry.utcoffset() is None:
            return generation, None, []
        tokens = []
        for kind, value in (("cursor", body.get("next_cursor")), ("context", context.get("token"))):
            if value is not None:
                if not isinstance(value, str) or not 1 <= len(value) <= 128:
                    return generation, None, []
                tokens.append((kind, value))
        return generation, expiry, tokens
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        return None, None, []


def finish(
    connection: Connection,
    claims: Claims,
    request: RouteInput,
    decision: Decision,
    response: AdapterResponse,
) -> None:
    now = measurement._lock(connection, claims)
    scope = _scope(claims)
    # Deletion while backend I/O was in flight must never resurrect any history.
    row = (
        connection.execute(
            text("""SELECT * FROM platform.routing_request WHERE tenant_id=:tenant AND source_id=:source
          AND request_id=:request AND session_id=:session"""),
            scope | {"request": decision.request_id, "session": request.session_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["retain_until"] <= now:
        return
    # A backend may complete and charge after the SDK observes a timeout. Its
    # same-key cached success can repair native bindings without rewriting the
    # first observed status or calling a different backend.
    generation, native_expiry, tokens = _response_bindings(response)
    if native_expiry is not None:
        expiry = min(row["expires_at"], native_expiry)
        if expiry > now:
            for kind, token in tokens:
                digest = _token_hash(claims, row["journey_id"], kind, token)
                existing = connection.execute(
                    text("""SELECT 1 FROM platform.routing_token WHERE tenant_id=:tenant AND source_id=:source
                      AND journey_id=:journey AND kind=:kind AND token_hash=:hash"""),
                    scope | {"journey": row["journey_id"], "kind": kind, "hash": digest},
                ).scalar_one_or_none()
                if existing is None:
                    _capacity(connection, claims, "routing_token")
                    connection.execute(
                        text("""INSERT INTO platform.routing_token
                          (tenant_id,source_id,journey_id,kind,token_hash,expires_at)
                          VALUES(:tenant,:source,:journey,:kind,:hash,:expiry)"""),
                        scope
                        | {
                            "journey": row["journey_id"],
                            "kind": kind,
                            "hash": digest,
                            "expiry": expiry,
                        },
                    )
    connection.execute(
        text("""UPDATE platform.routing_request SET response_status=:status,generation_id=:generation,receipt_at=:now
          WHERE tenant_id=:tenant AND source_id=:source AND request_id=:request AND receipt_at IS NULL"""),
        scope
        | {
            "request": decision.request_id,
            "status": response.status_code,
            "generation": generation,
            "now": now,
        },
    )
    if row["measurement_search_id"] is not None:
        count: int | None = None
        result_digest: str | None = None
        if response.status_code == 200:
            try:
                payload = json.loads(response.body)
                if isinstance(payload["items"], list) and len(payload["items"]) <= 100:
                    items = [
                        {"item_id": item["item_id"], "position": position}
                        for position, item in enumerate(payload["items"], 1)
                    ]
                    if all(
                        isinstance(item["item_id"], str) and 1 <= len(item["item_id"]) <= 200
                        for item in items
                    ):
                        count, result_digest = len(items), request_digest({"items": items})
            except (ValueError, TypeError, KeyError, UnicodeError):
                pass
        connection.execute(
            text("""UPDATE platform.measurement_search SET response_status=:status,receipt_at=:now,
                result_count=:count,result_digest=:digest
              WHERE tenant_id=:tenant AND source_id=:source AND search_id=:request AND receipt_at IS NULL"""),
            scope
            | {
                "request": decision.request_id,
                "status": response.status_code,
                "now": now,
                "count": count,
                "digest": result_digest,
            },
        )


def release_target(connection: Connection, claims: Claims, journey_id: UUID, context: str) -> str:
    now = measurement._lock(connection, claims)
    row = (
        connection.execute(
            text("""SELECT r.target,r.expires_at,t.expires_at AS token_expiry FROM platform.routing_request r
          JOIN platform.routing_token t ON t.tenant_id=r.tenant_id AND t.source_id=r.source_id
            AND t.journey_id=r.request_id AND t.kind='context' AND t.token_hash=:hash
          WHERE r.tenant_id=:tenant AND r.source_id=:source AND r.request_id=:journey
            AND r.journey_id=r.request_id"""),
            _scope(claims)
            | {"journey": journey_id, "hash": _token_hash(claims, journey_id, "context", context)},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AcceptanceError(
            404, "ROUTING_CONTEXT_NOT_FOUND", "Context is unavailable for this journey."
        )
    if min(row["expires_at"], row["token_expiry"]) <= now:
        raise _expired()
    return cast(str, row["target"])


def purge(connection: Connection, claims: Claims, limit: int = 1000) -> dict[str, int]:
    if not 1 <= limit <= 1000:
        raise ValueError("Routing maintenance batch must be 1..1000")
    now = measurement._lock(connection, claims)
    scope = _scope(claims) | {"now": now, "limit": limit}
    counts = {}
    for table, identity, condition in (
        ("routing_token", "(journey_id,kind,token_hash)", "expires_at<=:now"),
        ("routing_assignment", "(experiment_id,session_id)", "retain_until<=:now"),
    ):
        removed = connection.execute(
            text(f"""DELETE FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source
              AND {identity} IN (SELECT {identity[1:-1]} FROM platform.{table}
                WHERE tenant_id=:tenant AND source_id=:source AND {condition}
                ORDER BY {identity[1:-1]} LIMIT :limit) RETURNING 1"""),
            scope,
        ).all()
        counts[table] = len(removed)
    return counts


class PostgresRoutingRepository:
    """Async SDK repository over the established synchronous authenticated pool.

    Cancellation during resolution can leave a committed attempt with no observed
    response. The adapter never calls a backend before resolution returns; that
    conservative unknown attempt remains in the measurement denominator.
    """

    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        secret: SecretStr | bytes | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.secret = secret if secret is not None else settings.routing_assignment_key

    def _resolve(self, claims: Claims, request: RouteInput, enabled: bool) -> Decision:
        with authenticated_transaction(self.engine, claims, compact=True) as (connection, _):
            return resolve(connection, claims, request, self.settings, self.secret, enabled=enabled)

    async def resolve(self, claims: Claims, request: RouteInput, *, enabled: bool) -> Decision:
        return await asyncio.to_thread(self._resolve, claims, request, enabled)

    def _finish(
        self, claims: Claims, request: RouteInput, decision: Decision, response: AdapterResponse
    ) -> None:
        with authenticated_transaction(self.engine, claims, compact=True) as (connection, _):
            finish(connection, claims, request, decision, response)

    async def finish(
        self, claims: Claims, request: RouteInput, decision: Decision, response: AdapterResponse
    ) -> None:
        await asyncio.to_thread(self._finish, claims, request, decision, response)

    def _release_target(self, claims: Claims, journey_id: UUID, context: str) -> str:
        with authenticated_transaction(self.engine, claims, compact=True) as (connection, _):
            return release_target(connection, claims, journey_id, context)

    async def release_target(self, claims: Claims, journey_id: UUID, context: str) -> str:
        return await asyncio.to_thread(self._release_target, claims, journey_id, context)

    def _delete_session(self, claims: Claims, session_id: UUID) -> dict[str, int]:
        with authenticated_transaction(self.engine, claims, compact=True) as (connection, _):
            return measurement.delete_session(connection, claims, session_id)

    async def delete_session(self, claims: Claims, session_id: UUID) -> dict[str, int]:
        return await asyncio.to_thread(self._delete_session, claims, session_id)

    def _purge(self, claims: Claims, limit: int) -> dict[str, int]:
        with authenticated_transaction(self.engine, claims, compact=True) as (connection, _):
            return purge(connection, claims, limit)

    async def purge(self, claims: Claims, limit: int = 1000) -> dict[str, int]:
        return await asyncio.to_thread(self._purge, claims, limit)
