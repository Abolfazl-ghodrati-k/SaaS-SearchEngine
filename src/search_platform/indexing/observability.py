"""Read-only diagnostics and best-effort OpenTelemetry for generation rebuilds."""

from typing import Any
from uuid import UUID

from opentelemetry import metrics
from sqlalchemy import Connection, Engine, RowMapping, text

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.generation_rebuild_diagnostics import (
    GenerationRebuildBoundarySummary,
    GenerationRebuildDiagnostics,
    GenerationRebuildLeaseSummary,
    GenerationRebuildRequirementSummary,
)
from search_platform.tenancy.authentication import Claims, authenticated_transaction

_meter = metrics.get_meter("search_platform.generation_rebuild")
_STATES = ("pending", "rebuilding", "retry_wait", "rebuilt", "superseded", "failed")
_PHASES = ("scan", "drain", "done")
_latest_counts = {(state, phase): 0 for state in _STATES for phase in _PHASES}


def _observe_jobs(_: metrics.CallbackOptions) -> list[metrics.Observation]:
    return [
        metrics.Observation(value, {"state": state, "phase": phase})
        for (state, phase), value in _latest_counts.items()
    ]


_jobs = _meter.create_observable_gauge(
    "generation_rebuild.jobs",
    callbacks=[_observe_jobs],
    description="Latest authorized diagnostic job count by state and phase.",
)
_oldest_actionable_age = _meter.create_histogram(
    "generation_rebuild.oldest_actionable_age",
    unit="s",
    description="Age of an actionable generation rebuild job.",
)
_completed = _meter.create_counter(
    "generation_rebuild.completed", description="Terminal generation rebuild outcomes."
)
_processed = _meter.create_counter(
    "generation_rebuild.processed_canonical_items",
    description="Canonical items scanned by rebuilds.",
)
_enqueued = _meter.create_counter(
    "generation_rebuild.enqueued_index_work", description="New index work enqueued by rebuilds."
)
_retries = _meter.create_counter(
    "generation_rebuild.retries", description="Rebuild transitions to retry_wait."
)


def _require_controller(connection: Connection, tenant: str, source: str) -> None:
    allowed = connection.execute(
        text(
            "SELECT 1 FROM platform.ownership_scope WHERE tenant_id=:tenant "
            "AND source_id=:source AND lifecycle_allowed"
        ),
        {"tenant": tenant, "source": source},
    ).scalar_one_or_none()
    if allowed is None:
        raise AcceptanceError(
            403,
            "GENERATION_CONTROL_FORBIDDEN",
            "The source does not own the lifecycle-authoritative item scope.",
        )


def _boundary_summary(job: RowMapping) -> GenerationRebuildBoundarySummary:
    entries = job["boundary"] if isinstance(job["boundary"], list) else []
    revisions = [entry.get("mutation_revision") for entry in entries if isinstance(entry, dict)]
    numeric = [revision for revision in revisions if isinstance(revision, int) and revision >= 0]
    return GenerationRebuildBoundarySummary(
        scope_count=len(entries),
        mutation_revision_min=min(numeric) if numeric else None,
        mutation_revision_max=max(numeric) if numeric else None,
        placement_epoch=job["placement_epoch"],
    )


def _requirement_summary(
    connection: Connection, job: RowMapping
) -> GenerationRebuildRequirementSummary:
    row = (
        connection.execute(
            text("""WITH requirements AS (
              SELECT * FROM platform.generation_rebuild_item
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id
                AND generation_id=:generation_id
            ), latest_work AS (
              SELECT DISTINCT ON (w.item_id) w.item_id,w.state
              FROM platform.index_work w JOIN requirements b
                ON (w.placement_bucket,w.tenant_id,w.generation_id,w.item_id)=
                   (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
                AND w.projection_revision>=b.required_projection_revision
              ORDER BY w.item_id,w.projection_revision DESC
            ) SELECT count(*) AS total,
              count(*) FILTER (WHERE p.item_id IS NOT NULL
                AND p.projection_revision>=b.required_projection_revision
                AND p.canonical_revision>=b.required_canonical_revision) AS satisfied,
              count(*) FILTER (WHERE (p.item_id IS NULL
                OR p.projection_revision<b.required_projection_revision
                OR p.canonical_revision<b.required_canonical_revision)
                AND w.state IN ('quarantined','cancelled')) AS quarantined
            FROM requirements b LEFT JOIN platform.index_progress p
              ON (p.placement_bucket,p.tenant_id,p.generation_id,p.item_id)=
                 (b.placement_bucket,b.tenant_id,b.generation_id,b.item_id)
            LEFT JOIN latest_work w ON w.item_id=b.item_id"""),
            dict(job),
        )
        .mappings()
        .one()
    )
    total, satisfied, quarantined = (
        int(row["total"]),
        int(row["satisfied"]),
        int(row["quarantined"]),
    )
    return GenerationRebuildRequirementSummary(
        total=total,
        satisfied=satisfied,
        remaining=total - satisfied,
        quarantined_or_cancelled=quarantined,
    )


def read_diagnostics(
    engine: Engine, claims: Claims, generation: UUID
) -> GenerationRebuildDiagnostics:
    """Return one source-authorized, aggregate-only diagnostic record."""
    with authenticated_transaction(engine, claims) as (connection, context):
        _require_controller(connection, context.tenant_id, context.source_id)
        job = (
            connection.execute(
                text("""SELECT r.*, r.lease_until>clock_timestamp() AS lease_active
              FROM platform.generation_rebuild r WHERE tenant_id=:tenant AND generation_id=:generation"""),
                {"tenant": context.tenant_id, "generation": generation},
            )
            .mappings()
            .one_or_none()
        )
        if job is None:
            raise AcceptanceError(404, "RESOURCE_NOT_FOUND", "Generation rebuild not found.")
        requirements = _requirement_summary(connection, job)
        age = connection.execute(
            text("""SELECT EXTRACT(EPOCH FROM clock_timestamp()-requested_at) FROM platform.generation_rebuild
              WHERE placement_bucket=:placement_bucket AND tenant_id=:tenant_id AND generation_id=:generation_id
                AND status IN ('pending','retry_wait') AND next_attempt_at<=clock_timestamp()"""),
            dict(job),
        ).scalar_one_or_none()
    result = GenerationRebuildDiagnostics(
        generation_id=str(job["generation_id"]),
        status=job["status"],
        phase=job["phase"],
        processed_count=job["processed_count"],
        enqueued_count=job["enqueued_count"],
        claim_attempt_count=job["attempts"],
        retry_attempt_count=max(0, job["attempts"] - 1),
        next_attempt_at=job["next_attempt_at"],
        requested_at=job["requested_at"],
        started_at=job["started_at"],
        updated_at=job["updated_at"],
        completed_at=job["completed_at"],
        last_error_code=job["last_error_code"],
        boundary=_boundary_summary(job),
        lease=GenerationRebuildLeaseSummary(
            active=bool(job["lease_active"]), expires_at=job["lease_until"]
        ),
        requirements=requirements,
    )
    _record_summary(result, age)
    return result


def _record_summary(summary: GenerationRebuildDiagnostics, age: Any) -> None:
    """Telemetry cannot affect an authenticated diagnostic read or durable state."""
    try:
        for key in _latest_counts:
            _latest_counts[key] = 0
        _latest_counts[(summary.status, summary.phase)] = 1
        if age is not None:
            _oldest_actionable_age.record(float(age))
    except Exception:
        pass


def record_batch(processed: int, enqueued: int) -> None:
    try:
        if processed:
            _processed.add(processed)
        if enqueued:
            _enqueued.add(enqueued)
    except Exception:
        pass


def record_outcome(status: str) -> None:
    try:
        if status in ("rebuilt", "superseded", "failed"):
            _completed.add(1, {"state": status})
        elif status == "retry_wait":
            _retries.add(1)
    except Exception:
        pass
