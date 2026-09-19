"""Read-only, bounded observability for durable snapshot application."""

from opentelemetry import metrics
from sqlalchemy import Engine, text

from search_platform.contracts.snapshot_apply_diagnostics import (
    SnapshotApplyDiagnostics,
    SnapshotApplyRecentTerminal,
    SnapshotApplyStateCounts,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction

_meter = metrics.get_meter("search_platform.snapshot_apply")
_STATES = ("pending", "retry_wait", "applying", "applied", "superseded", "failed")
_latest_counts = {state: 0 for state in _STATES}


def _observe_backlog(_: metrics.CallbackOptions) -> list[metrics.Observation]:
    return [metrics.Observation(value, {"state": state}) for state, value in _latest_counts.items()]


_backlog = _meter.create_observable_gauge(
    "snapshot_apply.jobs",
    callbacks=[_observe_backlog],
    description="Latest observed job count by state.",
)
_oldest_age = _meter.create_histogram(
    "snapshot_apply.oldest_actionable_age",
    unit="s",
    description="Age of the oldest actionable job.",
)
_completed = _meter.create_counter(
    "snapshot_apply.completed", description="Snapshot apply jobs that reached a terminal state."
)


def read_diagnostics(engine: Engine, claims: Claims) -> SnapshotApplyDiagnostics:
    """Read only the caller's source rows; no locks, leases, or external calls."""
    with authenticated_transaction(engine, claims) as (connection, context):
        params = {"tenant": context.tenant_id, "source": context.source_id}
        counts_by_state = {
            row["status"]: int(row["count"])
            for row in connection.execute(
                text("""SELECT status, count(*) AS count FROM platform.snapshot_apply
                  WHERE tenant_id=:tenant AND source_id=:source
                  GROUP BY status"""),
                params,
            ).mappings()
        }
        oldest = (
            connection.execute(
                text("""SELECT requested_at,
                     EXTRACT(EPOCH FROM clock_timestamp()-requested_at) AS age_seconds
                   FROM platform.snapshot_apply
                   WHERE tenant_id=:tenant AND source_id=:source
                     AND status IN ('pending','retry_wait')
                     AND next_attempt_at<=clock_timestamp()
                   ORDER BY next_attempt_at,requested_at,snapshot_id LIMIT 1"""),
                params,
            )
            .mappings()
            .one_or_none()
        )
        terminal = (
            connection.execute(
                text("""SELECT snapshot_id,status,completed_at,
                     COALESCE(failure_reason,last_error_code) AS reason_code
                   FROM platform.snapshot_apply
                   WHERE tenant_id=:tenant AND source_id=:source
                     AND status IN ('failed','superseded')
                   ORDER BY completed_at DESC,snapshot_id LIMIT 10"""),
                params,
            )
            .mappings()
            .all()
        )
    counts = SnapshotApplyStateCounts(**{state: counts_by_state.get(state, 0) for state in _STATES})
    result = SnapshotApplyDiagnostics(
        counts=counts,
        oldest_actionable_requested_at=None if oldest is None else oldest["requested_at"],
        oldest_actionable_age_seconds=None if oldest is None else float(oldest["age_seconds"]),
        recent_terminal=[SnapshotApplyRecentTerminal(**row) for row in terminal],
    )
    _record_summary_metrics(result)
    return result


def _record_summary_metrics(summary: SnapshotApplyDiagnostics) -> None:
    # No tenant, source, snapshot, item, or worker identifiers are metric attributes.
    for state in _STATES:
        _latest_counts[state] = getattr(summary.counts, state)
    if summary.oldest_actionable_age_seconds is not None:
        _oldest_age.record(summary.oldest_actionable_age_seconds)


def record_completed(status: str) -> None:
    """Best-effort telemetry; exporters must never affect a durable apply transition."""
    if status not in ("applied", "superseded"):
        return
    try:
        _completed.add(1, {"state": status})
    except Exception:
        pass
