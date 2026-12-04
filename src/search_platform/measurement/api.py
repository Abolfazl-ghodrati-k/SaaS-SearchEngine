"""Authenticated synthetic-pilot exposure collection and reproducible reports."""

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import text

from search_platform.canonical_acceptance.api import authenticate
from search_platform.contracts.errors import AcceptanceError
from search_platform.measurement import store
from search_platform.measurement.contracts import EventBatch, RegisterSearch
from search_platform.measurement.references import enabled_for, request_digest, sign, verify
from search_platform.tenancy.authentication import Claims, authenticated_transaction

router = APIRouter(prefix="/v1/measurements", tags=["Search measurement"])
Authenticated = Annotated[Claims, Depends(authenticate)]


def require_enabled(request: Request, claims: Claims) -> None:
    if not enabled_for(request.app.state.settings, claims):
        raise AcceptanceError(409, "MEASUREMENT_DISABLED", "Search measurement is disabled.")


@router.post("/searches", status_code=201)
def register_search(
    body: RegisterSearch, request: Request, claims: Authenticated
) -> dict[str, Any]:
    require_enabled(request, claims)
    settings = request.app.state.settings
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        row = store.register(
            connection,
            claims,
            search_id=body.search_id,
            session_id=body.session_id,
            pilot=settings.measurement_pilot_id,
            variant=settings.measurement_variant,
            request_digest=request_digest(body.search),
            retention_days=settings.measurement_retention_days,
            reference_expires_at=now + timedelta(days=settings.measurement_retention_days),
        )
        issued = int(row["registered_at"].timestamp())
        retained = int(row["reference_expires_at"].timestamp())
        reference_expiry = min(issued + 900, retained)
        if reference_expiry <= int(now.timestamp()):
            raise AcceptanceError(
                410, "MEASUREMENT_SEARCH_EXPIRED", "Register a new search ID for this request."
            )
        reference = sign(
            {
                "kind": "search",
                "tenant_id": claims.tenant_id,
                "source_id": claims.source_id,
                "search_id": str(body.search_id),
                "session_id": str(body.session_id),
                "pilot_id": row["pilot"],
                "variant": row["variant"],
                "request_digest": row["request_digest"],
                "issued_at": issued,
                "expires_at": reference_expiry,
                "retention_expires_at": retained,
            },
            settings,
        )
    return {
        "search_id": body.search_id,
        "search_reference": reference,
        "expires_at": datetime.fromtimestamp(reference_expiry, timezone.utc),
        "pilot_id": row["pilot"],
        "variant": row["variant"],
        "duplicate": row["duplicate"],
    }


@router.post("/events", status_code=202)
def collect_events(body: EventBatch, request: Request, claims: Authenticated) -> dict[str, Any]:
    require_enabled(request, claims)
    settings = request.app.state.settings
    events = []
    for event in body.events:
        ref = verify(event.reference, "eligible", claims, settings)
        if not any(
            item.item_id == event.item_id and item.position == event.position for item in ref.items
        ):
            raise AcceptanceError(
                400,
                "INELIGIBLE_MEASUREMENT_ITEM",
                "The item and position are absent from this result.",
            )
        values = event.model_dump(mode="json", exclude={"reference"})
        values.update(
            search_id=str(ref.search_id),
            session_id=str(ref.session_id),
            pilot=ref.pilot_id,
            variant=ref.variant,
            request_digest=ref.request_digest,
            generation_id=str(ref.generation_id),
            compiled_semantic_digest=ref.compiled_semantic_digest,
            policy_digest=ref.policy_digest,
        )
        values["payload_digest"] = request_digest(values)
        values.update(
            event_id=event.event_id,
            search_id=ref.search_id,
            session_id=ref.session_id,
            business_key=event.business_key,
            generation_id=ref.generation_id,
            occurred_at=event.occurred_at,
            reference_issued_at=datetime.fromtimestamp(ref.issued_at, timezone.utc),
            reference_expires_at=datetime.fromtimestamp(ref.expires_at, timezone.utc),
            reference_digest=hashlib.sha256(event.reference.encode("ascii")).hexdigest(),
            retention_days=settings.measurement_retention_days,
        )
        events.append(values)
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        outcomes = [store.record_event(connection, claims, values) for values in events]
    return {"schema_version": "1.0", "events": outcomes}


@router.get("/events/{event_id}")
def event_status(event_id: UUID, request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        row = (
            connection.execute(
                text("""SELECT event_id,search_id,event_type,occurred_at,received_at,
            expires_at FROM platform.measurement_event
            WHERE event_id=:event AND expires_at>clock_timestamp()"""),
                {"event": event_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Measurement event not found.")
        return dict(row)


@router.get("/report")
def report(
    request: Request,
    claims: Authenticated,
    since: Annotated[datetime, Query()],
    until: Annotated[datetime, Query()],
    as_of: Annotated[datetime, Query()],
    pilot: Annotated[
        str | None, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    ] = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    if (
        any(value.tzinfo is None or value.utcoffset() is None for value in (since, until, as_of))
        or not since < until <= as_of <= now
        or as_of - since > timedelta(days=30)
    ):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_WINDOW", "Use an aware, past window of at most 30 days."
        )
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        result = store.report(
            connection,
            claims,
            since=since,
            until=until,
            as_of=as_of,
            pilot=pilot or request.app.state.settings.measurement_pilot_id,
        )
    return result


@router.get("/diagnostics")
def diagnostics(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims):
        receipts = request.app.state.measurement_receipts
        counts = (
            receipts.snapshot(claims)
            if receipts is not None
            else {
                "saved": 0,
                "suppressed": 0,
                "failed": 0,
                "dropped": 0,
            }
        )
    return {
        "measurement_enabled": enabled_for(request.app.state.settings, claims),
        "receipt_delivery_this_process": counts,
    }


@router.delete("/sessions/{session_id}")
def delete_session(session_id: UUID, request: Request, claims: Authenticated) -> dict[str, Any]:
    # Deletion remains available after collection has been switched off.
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        return store.delete_session(connection, claims, session_id)


@router.post("/retention/purge")
def purge(request: Request, claims: Authenticated) -> dict[str, Any]:
    with authenticated_transaction(request.app.state.engine, claims) as (connection, _):
        return store.purge(connection, claims, limit=1000)
