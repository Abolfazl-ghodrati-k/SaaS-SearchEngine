"""Stable tenant/source/session HMAC allocation with no persisted assignment secret."""

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

from pydantic import SecretStr

from search_platform.contracts.contextual_facets import ContextualCursor
from search_platform.contracts.errors import AcceptanceError
from search_platform.routing.contracts import Arm, Decision, Policy, Reason, RouteInput, Target


def stable_bucket(
    secret: SecretStr | bytes,
    tenant_id: str,
    source_id: str,
    experiment_id: str,
    session_id: UUID,
) -> int:
    """Return a stable bucket; policy revisions and request IDs never reshuffle it.

    The caller retains assignment decisions for a session. Rotating a key affects
    only newly assigned sessions; it must not recompute retained decisions.
    """
    key = secret.get_secret_value().encode("utf-8") if isinstance(secret, SecretStr) else secret
    if not isinstance(key, bytes) or not 32 <= len(key) <= 4096:
        raise AcceptanceError(
            503, "ROUTING_ASSIGNMENT_UNAVAILABLE", "Routing assignment is unavailable."
        )
    if any(not 1 <= len(value.encode("utf-8")) <= 512 for value in (tenant_id, source_id)):
        raise ValueError("Routing scope must be bounded")
    if not 1 <= len(experiment_id) <= 64 or not isinstance(session_id, UUID):
        raise ValueError("Routing experiment and session must be bounded")
    message = json.dumps(
        ["search-routing-v1", tenant_id, source_id, experiment_id, str(session_id)],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    digest = hmac.new(key, message, hashlib.sha256).digest()
    return int.from_bytes(digest, byteorder="big") % 10000


def decide(
    policy: Policy,
    request: RouteInput,
    *,
    tenant_id: str,
    source_id: str,
    secret: SecretStr | bytes | None,
    now: datetime,
    enabled: bool = True,
) -> Decision:
    """Assign a fresh first search; the repository resolves retained retries/pages."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Routing clock must include a UTC offset")
    if isinstance(request.search, ContextualCursor):
        raise AcceptanceError(
            409, "ROUTING_JOURNEY_REQUIRED", "A retained routing journey is required."
        )
    timestamp = now.astimezone(timezone.utc)

    def result(
        arm: Arm, target: Target, bucket: int | None, eligible: bool, reason: Reason
    ) -> Decision:
        return Decision(
            request_id=request.request_id,
            journey_id=request.request_id,
            tenant_id=tenant_id,
            source_id=source_id,
            session_id=request.session_id,
            experiment_id=policy.experiment_id,
            revision=policy.revision,
            created_at=timestamp,
            expires_at=timestamp + timedelta(seconds=policy.session_seconds),
            arm=arm,
            target=target,
            bucket=bucket,
            eligible=eligible,
            reason=reason,
        )

    if request.bot:
        return result("excluded", "incumbent", None, False, "bot")
    if not request.eligible:
        return result("excluded", "incumbent", None, False, "ineligible")
    if not enabled or not policy.enabled:
        return result("excluded", "incumbent", None, False, "disabled")
    if secret is None:
        raise AcceptanceError(
            503, "ROUTING_ASSIGNMENT_UNAVAILABLE", "Routing assignment is unavailable."
        )
    bucket = stable_bucket(secret, tenant_id, source_id, policy.experiment_id, request.session_id)
    treatment = bucket < policy.candidate_bps
    return result(
        "treatment" if treatment else "control",
        "candidate" if treatment and policy.mode == "candidate" else "incumbent",
        bucket,
        True,
        "treatment" if treatment else "control",
    )
