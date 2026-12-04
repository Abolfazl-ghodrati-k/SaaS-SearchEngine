"""Source-scoped measurement persistence with bounded, reproducible joins."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.tenancy.authentication import Claims, authenticated_transaction

MAX_SOURCE_ROWS = 100000
MAX_SEARCHES_PER_MINUTE = 1000
MAX_EVENTS_PER_MINUTE = 2000


def _scope(claims: Claims) -> dict[str, Any]:
    return {"tenant": claims.tenant_id, "source": claims.source_id}


def _lock(connection: Connection, claims: Claims) -> datetime:
    # Registration, intake, expiry, and privacy deletion share one source fence.
    connection.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"measurement:{len(claims.tenant_id)}:{claims.tenant_id}:{claims.source_id}"},
    )
    return cast(datetime, connection.execute(text("SELECT clock_timestamp()")).scalar_one())


def _deleted(
    connection: Connection, scope: dict[str, Any], session_id: UUID, now: datetime
) -> None:
    if (
        connection.execute(
            text("""SELECT 1 FROM platform.measurement_deleted_session
          WHERE tenant_id=:tenant AND source_id=:source AND session_id=:session
            AND expires_at>:now"""),
            scope | {"session": session_id, "now": now},
        ).scalar_one_or_none()
        is not None
    ):
        raise AcceptanceError(410, "MEASUREMENT_SESSION_DELETED", "This session was deleted.")


def _capacity(
    connection: Connection, scope: dict[str, Any], table: str, now: datetime, maximum: int
) -> None:
    timestamps = {
        "measurement_search": "registered_at",
        "measurement_deleted_session": "deleted_at",
    }
    timestamp = timestamps.get(table, "received_at")
    row = (
        connection.execute(
            text(f"""SELECT count(*) AS total,
          count(*) FILTER(WHERE {timestamp}>=:minute) AS recent
          FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source"""),
            scope | {"minute": now - timedelta(minutes=1)},
        )
        .mappings()
        .one()
    )
    if row["total"] >= MAX_SOURCE_ROWS or row["recent"] >= maximum:
        raise AcceptanceError(
            429, "MEASUREMENT_LIMIT_REACHED", "Measurement intake quota reached.", retryable=True
        )


def register(
    connection: Connection,
    claims: Claims,
    *,
    search_id: UUID,
    session_id: UUID,
    pilot: str,
    variant: str,
    request_digest: str,
    retention_days: int,
    reference_expires_at: datetime,
) -> dict[str, Any]:
    scope = _scope(claims)
    now = _lock(connection, claims)
    _deleted(connection, scope, session_id, now)
    existing = (
        connection.execute(
            text("""SELECT * FROM platform.measurement_search WHERE tenant_id=:tenant
          AND source_id=:source AND search_id=:search"""),
            scope | {"search": search_id},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["expires_at"] <= now:
            raise AcceptanceError(
                410, "MEASUREMENT_SEARCH_EXPIRED", "The measurement search expired."
            )
        if (existing["session_id"], existing["pilot"], existing["request_digest"]) != (
            session_id,
            pilot,
            request_digest,
        ):
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Search ID belongs to another request."
            )
        return dict(existing) | {"duplicate": True}
    if not 1 <= retention_days <= 30 or reference_expires_at <= now:
        raise AcceptanceError(400, "INVALID_MEASUREMENT_LIFETIME", "Invalid measurement lifetime.")
    _capacity(connection, scope, "measurement_search", now, MAX_SEARCHES_PER_MINUTE)
    pinned_variant = connection.execute(
        text("""SELECT variant FROM platform.measurement_search WHERE tenant_id=:tenant
          AND source_id=:source AND session_id=:session AND pilot=:pilot AND expires_at>:now
          ORDER BY registered_at,search_id LIMIT 1"""),
        scope | {"session": session_id, "pilot": pilot, "now": now},
    ).scalar_one_or_none()
    if pinned_variant is not None:
        variant = pinned_variant
    expires_at = now + timedelta(days=retention_days)
    row = (
        connection.execute(
            text("""INSERT INTO platform.measurement_search
          (tenant_id,source_id,search_id,session_id,pilot,variant,request_digest,
           registered_at,expires_at,reference_expires_at)
          VALUES(:tenant,:source,:search,:session,:pilot,:variant,:digest,:now,:expiry,:reference_expiry)
          RETURNING *"""),
            scope
            | {
                "search": search_id,
                "session": session_id,
                "pilot": pilot,
                "variant": variant,
                "digest": request_digest,
                "now": now,
                "expiry": expires_at,
                "reference_expiry": min(reference_expires_at, expires_at),
            },
        )
        .mappings()
        .one()
    )
    return dict(row) | {"duplicate": False}


def _duplicate(
    connection: Connection, scope: dict[str, Any], row: Any, now: datetime
) -> dict[str, Any]:
    _capacity(connection, scope, "measurement_duplicate", now, MAX_EVENTS_PER_MINUTE)
    connection.execute(
        text("""INSERT INTO platform.measurement_duplicate(tenant_id,source_id,event_id,received_at,expires_at)
          VALUES(:tenant,:source,:event,:now,:expiry)"""),
        scope | {"event": row["event_id"], "now": now, "expiry": row["expires_at"]},
    )
    return {"event_id": row["event_id"], "duplicate": True, "received_at": row["received_at"]}


def record_event(connection: Connection, claims: Claims, values: dict[str, Any]) -> dict[str, Any]:
    scope = _scope(claims)
    now = _lock(connection, claims)
    _deleted(connection, scope, values["session_id"], now)
    search = (
        connection.execute(
            text("""SELECT * FROM platform.measurement_search WHERE tenant_id=:tenant
          AND source_id=:source AND search_id=:search"""),
            scope | {"search": values["search_id"]},
        )
        .mappings()
        .one_or_none()
    )
    if search is None or search["session_id"] != values["session_id"]:
        raise AcceptanceError(
            404, "MEASUREMENT_SEARCH_NOT_FOUND", "Measurement search unavailable."
        )
    if search["expires_at"] <= now:
        raise AcceptanceError(410, "MEASUREMENT_SEARCH_EXPIRED", "Measurement search expired.")
    if any(search[field] != values[field] for field in ("pilot", "variant", "request_digest")):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_BINDING", "Event reference differs from its search."
        )
    occurrence = values["occurred_at"]
    if not (
        search["registered_at"] - timedelta(seconds=1) <= occurrence <= now + timedelta(minutes=5)
        and values["reference_issued_at"]
        <= occurrence
        <= values["reference_expires_at"]
        <= search["expires_at"]
        and search["registered_at"] - timedelta(seconds=1)
        <= values["reference_issued_at"]
        <= values["reference_expires_at"]
    ):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_TIME", "Event time is outside its reference lifetime."
        )
    existing = (
        connection.execute(
            text("""SELECT * FROM platform.measurement_event WHERE tenant_id=:tenant
          AND source_id=:source AND event_id=:event"""),
            scope | {"event": values["event_id"]},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["payload_digest"] != values["payload_digest"]:
            raise AcceptanceError(
                409, "IDEMPOTENCY_CONFLICT", "Event ID belongs to another payload."
            )
        return _duplicate(connection, scope, existing, now)
    business_key = values.get("business_key")
    if business_key is not None:
        purchased = (
            connection.execute(
                text("""SELECT * FROM platform.measurement_event WHERE tenant_id=:tenant
              AND source_id=:source AND business_key=:business"""),
                scope | {"business": business_key},
            )
            .mappings()
            .one_or_none()
        )
        if purchased is not None:
            fields = (
                "search_id",
                "session_id",
                "event_type",
                "item_id",
                "position",
                "occurred_at",
                "generation_id",
                "compiled_semantic_digest",
                "policy_digest",
            )
            if any(purchased[name] != values[name] for name in fields):
                raise AcceptanceError(
                    409, "IDEMPOTENCY_CONFLICT", "Purchase line belongs to another outcome."
                )
            return _duplicate(connection, scope, purchased, now)
    _capacity(connection, scope, "measurement_event", now, MAX_EVENTS_PER_MINUTE)
    connection.execute(
        text("""INSERT INTO platform.measurement_event
          (tenant_id,source_id,event_id,search_id,session_id,event_type,item_id,position,occurred_at,
           generation_id,compiled_semantic_digest,policy_digest,
           received_at,reference_digest,reference_issued_at,reference_expires_at,payload_digest,business_key,expires_at)
          VALUES(:tenant,:source,:event_id,:search_id,:session_id,:event_type,:item_id,:position,:occurred_at,
           :generation_id,:compiled_semantic_digest,:policy_digest,
           :now,:reference_digest,:reference_issued_at,:reference_expires_at,:payload_digest,:business_key,:expiry)"""),
        values | scope | {"now": now, "expiry": search["expires_at"], "business_key": business_key},
    )
    return {"event_id": values["event_id"], "duplicate": False, "received_at": now}


def receipt(
    engine: Engine,
    claims: Claims,
    *,
    search_id: UUID,
    response_status: int,
    result_count: int | None = None,
    result_digest: str | None = None,
) -> bool:
    # The first response is the attempt's observed outcome. Retries reuse it.
    with authenticated_transaction(engine, claims, compact=True) as (connection, _):
        scope = _scope(claims)
        now = _lock(connection, claims)
        persisted = connection.execute(
            text("""UPDATE platform.measurement_search SET response_status=:status,
              result_count=:count,result_digest=:digest,receipt_at=:now
              WHERE tenant_id=:tenant AND source_id=:source AND search_id=:search
                AND receipt_at IS NULL AND expires_at>:now RETURNING search_id"""),
            scope
            | {
                "search": search_id,
                "status": response_status,
                "count": result_count,
                "digest": result_digest,
                "now": now,
            },
        ).scalar_one_or_none()
    return persisted is not None


def delete_session(connection: Connection, claims: Claims, session_id: UUID) -> dict[str, int]:
    scope = _scope(claims)
    now = _lock(connection, claims)
    existing = connection.execute(
        text("""SELECT 1 FROM platform.measurement_deleted_session
          WHERE tenant_id=:tenant AND source_id=:source AND session_id=:session"""),
        scope | {"session": session_id},
    ).scalar_one_or_none()
    if existing is None:
        _capacity(connection, scope, "measurement_deleted_session", now, MAX_EVENTS_PER_MINUTE)
    # Tombstones survive the longest supported 30-day reference plus clock skew.
    connection.execute(
        text("""INSERT INTO platform.measurement_deleted_session
          (tenant_id,source_id,session_id,deleted_at,expires_at)
          VALUES(:tenant,:source,:session,:now,:expiry)
          ON CONFLICT(tenant_id,source_id,session_id) DO UPDATE
          SET deleted_at=excluded.deleted_at,expires_at=excluded.expires_at"""),
        scope | {"session": session_id, "now": now, "expiry": now + timedelta(days=31)},
    )
    removed = connection.execute(
        text("""DELETE FROM platform.measurement_search WHERE tenant_id=:tenant
          AND source_id=:source AND session_id=:session RETURNING search_id"""),
        scope | {"session": session_id},
    ).all()
    return {"deleted_searches": len(removed)}


def purge(connection: Connection, claims: Claims, limit: int = 1000) -> dict[str, int]:
    if not 1 <= limit <= 1000:
        raise ValueError("Measurement maintenance batch must be 1..1000")
    scope = _scope(claims)
    now = _lock(connection, claims)
    counts = {}
    for table, identifier in (
        ("measurement_search", "search_id"),
        ("measurement_deleted_session", "session_id"),
    ):
        removed = connection.execute(
            text(f"""DELETE FROM platform.{table} WHERE tenant_id=:tenant AND source_id=:source
              AND {identifier} IN (SELECT {identifier} FROM platform.{table}
                WHERE tenant_id=:tenant AND source_id=:source AND expires_at<=:now
                ORDER BY expires_at,{identifier} LIMIT :limit) RETURNING {identifier}"""),
            scope | {"now": now, "limit": limit},
        ).all()
        counts[table] = len(removed)
    return counts


def report(
    connection: Connection,
    claims: Claims,
    *,
    since: datetime,
    until: datetime,
    as_of: datetime,
    pilot: str,
    attribution_limit: int = 1000,
) -> dict[str, Any]:
    """Recompute joins from retained facts known by an explicit receipt cutoff.

    Attribution windows are 30 minutes for carts and 24 hours for purchases.
    Purchase outcomes become mature after 48 hours. A late receipt is more than
    five minutes after the event's occurrence. These constants describe v1.
    """
    if not 1 <= attribution_limit <= 1000:
        raise ValueError("Attribution export batch must be 1..1000")
    scope = _scope(claims)
    now = _lock(connection, claims)
    if not since < until <= as_of <= now or until - since > timedelta(days=30):
        raise AcceptanceError(
            400, "INVALID_MEASUREMENT_WINDOW", "Use a past window of at most 30 days."
        )
    arguments = scope | {"since": since, "until": until, "as_of": as_of, "now": now, "pilot": pilot}
    # Historical snapshots are reproducible while their facts remain in retention.
    searches = [
        dict(row)
        for row in connection.execute(
            text("""SELECT * FROM platform.measurement_search WHERE tenant_id=:tenant
          AND source_id=:source AND pilot=:pilot AND registered_at<=:as_of AND expires_at>:now
          ORDER BY registered_at,search_id LIMIT 100001"""),
            arguments,
        ).mappings()
    ]
    if len(searches) > MAX_SOURCE_ROWS:
        raise AcceptanceError(
            422, "MEASUREMENT_REPORT_LIMIT", "Report exceeds its retained search bound."
        )
    events = [
        dict(row)
        for row in connection.execute(
            text("""SELECT * FROM platform.measurement_event WHERE tenant_id=:tenant
          AND source_id=:source AND received_at<=:as_of AND occurred_at<=:as_of AND expires_at>:now
          ORDER BY occurred_at,event_id LIMIT 100001"""),
            arguments,
        ).mappings()
    ]
    if len(events) > MAX_SOURCE_ROWS:
        raise AcceptanceError(
            422, "MEASUREMENT_REPORT_LIMIT", "Report exceeds its retained event bound."
        )
    duplicate_count = connection.execute(
        text("""SELECT count(*) FROM platform.measurement_duplicate d
          JOIN platform.measurement_event e USING(tenant_id,source_id,event_id)
          JOIN platform.measurement_search s USING(tenant_id,source_id,search_id)
          WHERE d.tenant_id=:tenant AND d.source_id=:source AND s.pilot=:pilot
          AND d.received_at>=:since AND d.received_at<:until
          AND d.received_at<=:as_of AND d.expires_at>:now"""),
        arguments,
    ).scalar_one()
    indexed = {row["search_id"]: row for row in searches}
    impressions: dict[tuple[Any, ...], list[datetime]] = defaultdict(list)
    for event in events:
        if event["event_type"] == "impression":
            identity = (
                event["search_id"],
                event["item_id"],
                event["position"],
                event["generation_id"],
                event["compiled_semantic_digest"],
                event["policy_digest"],
            )
            impressions[identity].append(event["occurred_at"])
    eligible_clicks: dict[tuple[Any, str, str], list[dict[str, Any]]] = defaultdict(list)
    eligible_click_ids = set()
    for event in events:
        if event["event_type"] != "click":
            continue
        identity = (
            event["search_id"],
            event["item_id"],
            event["position"],
            event["generation_id"],
            event["compiled_semantic_digest"],
            event["policy_digest"],
        )
        rendered = impressions[identity]
        search = indexed.get(event["search_id"])
        if search is not None and bisect_right(rendered, event["occurred_at"]):
            eligible_clicks[(event["session_id"], event["item_id"], search["pilot"])].append(event)
            eligible_click_ids.add(event["event_id"])
    click_times = {
        key: [event["occurred_at"] for event in values] for key, values in eligible_clicks.items()
    }
    totals: Counter[str] = Counter()
    variants: dict[str, Counter[str]] = defaultdict(Counter)
    rendered_searches = set()
    assigned_sessions: dict[str, set[UUID]] = defaultdict(set)
    for search in searches:
        if not since <= search["registered_at"] < until:
            continue
        bucket = variants[search["variant"]]
        assigned_sessions[search["variant"]].add(search["session_id"])
        bucket["registered_searches"] += 1
        status = (
            search["response_status"]
            if search["receipt_at"] is not None and search["receipt_at"] <= as_of
            else None
        )
        if status is None:
            bucket["searches_without_receipt"] += 1
        elif 200 <= status < 300:
            bucket["successful_searches"] += 1
            bucket["eligible_items"] += search["result_count"] or 0
        else:
            bucket["failed_searches"] += 1
    attributions = []
    for event in events:
        if not since <= event["occurred_at"] < until:
            continue
        search = indexed.get(event["search_id"])
        if search is None:
            continue
        kind = event["event_type"]
        bucket = variants[search["variant"]]
        bucket[kind + "_events"] += 1
        if event["received_at"] > event["occurred_at"] + timedelta(minutes=5):
            totals["late_events"] += 1
        if kind == "impression":
            rendered_searches.add(event["search_id"])
        elif kind == "click":
            bucket[
                "joined_clicks" if event["event_id"] in eligible_click_ids else "unjoined_clicks"
            ] += 1
        elif kind in ("cart_add", "purchase"):
            key = (event["session_id"], event["item_id"], search["pilot"])
            choices = eligible_clicks.get(key, [])
            position = bisect_right(click_times.get(key, []), event["occurred_at"])
            preceding = choices[position - 1] if position else None
            window = timedelta(minutes=30) if kind == "cart_add" else timedelta(hours=24)
            if preceding is None or preceding["occurred_at"] < event["occurred_at"] - window:
                bucket["unjoined_" + kind] += 1
            else:
                attributed_search = indexed[preceding["search_id"]]
                variants[attributed_search["variant"]]["attributed_" + kind] += 1
                attributions.append(
                    {
                        "event_id": str(event["event_id"]),
                        "event_type": kind,
                        "search_id": str(preceding["search_id"]),
                        "click_event_id": str(preceding["event_id"]),
                    }
                )
            if kind == "purchase":
                bucket[
                    "mature_purchases"
                    if event["occurred_at"] <= as_of - timedelta(hours=48)
                    else "immature_purchases"
                ] += 1
    for variant, sessions in assigned_sessions.items():
        variants[variant]["assigned_sessions"] = len(sessions)
    for search_id in rendered_searches:
        variants[indexed[search_id]["variant"]]["rendered_searches"] += 1
    for bucket in variants.values():
        totals.update(bucket)
    totals["duplicate_submissions"] = duplicate_count
    return {
        "schema_version": "measurement.report.v1",
        "pilot_id": pilot,
        "since": since,
        "until": until,
        "as_of": as_of,
        "retained_facts_only": True,
        "totals": dict(sorted(totals.items())),
        "variants": {
            name: dict(sorted(bucket.items())) for name, bucket in sorted(variants.items())
        },
        "attributions": sorted(attributions, key=lambda row: row["event_id"])[:attribution_limit],
        "attributions_truncated": len(attributions) > attribution_limit,
        "attribution_count": len(attributions),
        "attribution_windows_seconds": {"cart_add": 1800, "purchase": 86400},
        "purchase_maturity_seconds": 172800,
        "unobserved_receipts": "No receipt includes client failures, dropped observer work, and attempts never sent.",
    }
