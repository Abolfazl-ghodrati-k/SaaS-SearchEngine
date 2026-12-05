"""Privileged compare-and-swap policy publication and bounded scoped maintenance."""

import hashlib
from datetime import timedelta
from time import time
from typing import Any

from sqlalchemy import Connection, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.indexing.document import canonical_json
from search_platform.measurement import store as measurement
from search_platform.routing import store
from search_platform.routing.contracts import Policy
from search_platform.tenancy.authentication import Claims


def operator_claims(connection: Connection, tenant_id: str, source_id: str) -> Claims:
    privileged = connection.execute(
        text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user")
    ).scalar_one()
    if not privileged:
        raise ValueError("Routing control requires the privileged operator role")
    source = (
        connection.execute(
            text("""SELECT principal_id,credential_version FROM platform.source_registration
          WHERE tenant_id=:tenant AND source_id=:source"""),
            {"tenant": tenant_id, "source": source_id},
        )
        .mappings()
        .one_or_none()
    )
    if source is None:
        raise ValueError("Routing source is unregistered")
    connection.execute(
        text("""SELECT set_config('app.tenant_id',:tenant,true),
          set_config('app.source_id',:source,true)"""),
        {"tenant": tenant_id, "source": source_id},
    )
    now = int(time())
    return Claims(
        sub=source["principal_id"],
        tenant_id=tenant_id,
        source_id=source_id,
        credential_version=source["credential_version"],
        iat=now,
        nbf=now,
        exp=now + 900,
    )


def publish(
    connection: Connection,
    claims: Claims,
    policy: Policy,
    *,
    expected_revision: int,
    reason: str,
    actor: str | None = None,
) -> dict[str, Any]:
    # Validate the actual database role even for callers that bypass the CLI.
    operator_claims(connection, claims.tenant_id, claims.source_id)
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("Expected routing revision must be a nonnegative integer")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 256 or "\x00" in reason:
        raise ValueError("A nonempty audit reason of at most 256 characters is required")
    database_actor = connection.execute(text("SELECT current_user")).scalar_one()
    actor = actor if actor is not None else database_actor
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 200 or "\x00" in actor:
        raise ValueError("Audit actor must contain 1..200 characters")
    now = measurement._lock(connection, claims)
    scope = store._scope(claims)
    current = (
        connection.execute(
            text("""SELECT revision FROM platform.routing_policy_current
          WHERE tenant_id=:tenant AND source_id=:source"""),
            scope,
        ).scalar_one_or_none()
        or 0
    )
    if current != expected_revision:
        raise AcceptanceError(
            409, "ROUTING_REVISION_CONFLICT", "Routing policy changed; refresh its revision."
        )
    if policy.revision != expected_revision + 1:
        raise ValueError("Published policy revision must follow expected_revision")
    conflicting_mode = connection.execute(
        text("""SELECT 1 FROM platform.routing_policy_revision
          WHERE tenant_id=:tenant AND source_id=:source AND policy->>'experiment_id'=:experiment
            AND policy->>'mode'<>:mode LIMIT 1"""),
        scope | {"experiment": policy.experiment_id, "mode": policy.mode},
    ).scalar_one_or_none()
    if conflicting_mode is not None:
        raise AcceptanceError(
            409,
            "ROUTING_EXPERIMENT_MODE_CONFLICT",
            "Changing an experiment's backend mapping requires a new experiment ID.",
        )
    store._capacity(connection, claims, "routing_policy_revision")
    store._capacity(connection, claims, "routing_policy_audit")
    content = canonical_json(policy.model_dump(mode="json"))
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    connection.execute(
        text("""INSERT INTO platform.routing_policy_revision
          (tenant_id,source_id,revision,policy,policy_digest,created_at,retain_until)
          VALUES(:tenant,:source,:revision,CAST(:policy AS jsonb),:digest,:now,:retention)"""),
        scope
        | {
            "revision": policy.revision,
            "policy": content,
            "digest": digest,
            "now": now,
            "retention": now + timedelta(days=30),
        },
    )
    connection.execute(
        text("""INSERT INTO platform.routing_policy_audit
          (tenant_id,source_id,revision,expected_revision,actor,reason,changed_at)
          VALUES(:tenant,:source,:revision,:expected,:actor,:reason,:now)"""),
        scope
        | {
            "revision": policy.revision,
            "expected": expected_revision,
            "actor": actor,
            "reason": reason,
            "now": now,
        },
    )
    connection.execute(
        text("""INSERT INTO platform.routing_policy_current(tenant_id,source_id,revision)
          VALUES(:tenant,:source,:revision) ON CONFLICT(tenant_id,source_id)
          DO UPDATE SET revision=excluded.revision"""),
        scope | {"revision": policy.revision},
    )
    return {
        "tenant_id": claims.tenant_id,
        "source_id": claims.source_id,
        "revision": policy.revision,
        "policy_digest": digest,
        "enabled": policy.enabled,
        "changed_at": now.isoformat(),
    }


def rollback(
    connection: Connection,
    claims: Claims,
    *,
    expected_revision: int,
    reason: str,
    actor: str | None = None,
) -> dict[str, Any]:
    operator_claims(connection, claims.tenant_id, claims.source_id)
    measurement._lock(connection, claims)
    policy = store._policy(connection, claims)
    if policy is None:
        raise AcceptanceError(
            409, "ROUTING_POLICY_NOT_FOUND", "There is no published routing policy."
        )
    disabled = policy.model_copy(update={"revision": expected_revision + 1, "enabled": False})
    return publish(
        connection,
        claims,
        disabled,
        expected_revision=expected_revision,
        reason=reason,
        actor=actor,
    )


def report(connection: Connection, claims: Claims) -> dict[str, Any]:
    measurement._lock(connection, claims)
    scope = store._scope(claims)
    policy = store._policy(connection, claims)
    groups = (
        connection.execute(
            text("""SELECT experiment_id,arm,target,eligible,reason,count(*) AS first_searches,
          count(*) FILTER(WHERE response_status BETWEEN 200 AND 299) AS successful,
          count(*) FILTER(WHERE response_status BETWEEN 100 AND 199) AS informational,
          count(*) FILTER(WHERE response_status>=400) AS failed,
          count(*) FILTER(WHERE response_status BETWEEN 300 AND 399) AS redirected,
          count(*) FILTER(WHERE receipt_at IS NULL) AS without_receipt
          FROM platform.routing_request WHERE tenant_id=:tenant AND source_id=:source
            AND request_id=journey_id
          GROUP BY experiment_id,arm,target,eligible,reason
          ORDER BY experiment_id,arm,target,eligible,reason"""),
            scope,
        )
        .mappings()
        .all()
    )
    counts = {}
    for table in (
        "routing_assignment",
        "routing_request",
        "routing_token",
        "routing_policy_revision",
    ):
        counts[table] = connection.execute(
            text(
                f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source"
            ),
            scope,
        ).scalar_one()
    return {
        "tenant_id": claims.tenant_id,
        "source_id": claims.source_id,
        "policy": policy.model_dump(mode="json") if policy else None,
        "first_searches": [dict(row) for row in groups],
        "retained_rows": counts,
    }


def purge(connection: Connection, claims: Claims, limit: int = 1000) -> dict[str, int]:
    operator_claims(connection, claims.tenant_id, claims.source_id)
    counts = store.purge(connection, claims, limit)
    removed = connection.execute(
        text("""DELETE FROM platform.routing_policy_revision r WHERE r.tenant_id=:tenant AND r.source_id=:source
          AND r.revision IN (SELECT old.revision FROM platform.routing_policy_revision old
            WHERE old.tenant_id=:tenant AND old.source_id=:source AND old.retain_until<=clock_timestamp()
              AND NOT EXISTS(SELECT 1 FROM platform.routing_policy_current c WHERE c.tenant_id=old.tenant_id
                AND c.source_id=old.source_id AND c.revision=old.revision)
              AND NOT EXISTS(SELECT 1 FROM platform.routing_assignment a WHERE a.tenant_id=old.tenant_id
                AND a.source_id=old.source_id AND a.revision=old.revision)
              AND NOT EXISTS(SELECT 1 FROM platform.routing_request q WHERE q.tenant_id=old.tenant_id
                AND q.source_id=old.source_id AND q.revision=old.revision)
            ORDER BY old.revision LIMIT :limit) RETURNING r.revision"""),
        store._scope(claims) | {"limit": limit},
    ).all()
    counts["routing_policy_revision"] = len(removed)
    return counts
