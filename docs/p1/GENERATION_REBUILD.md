# P1.2 — Canonical-only generation rebuild

## Source of truth and lifecycle

PostgreSQL canonical items and their current materializations are the only rebuild input. OpenSearch is a derived, concrete-generation projection and is never scanned to decide what to rebuild. A caller with lifecycle authority for the tenant's item scope requests a rebuild of one already-`building` generation. The durable job progresses through `scan`, then `drain`, and reaches exactly one terminal state: `rebuilt`, `superseded`, or `failed`.

The scan cursor is durable. Each batch accepts only materializations that match the canonical incarnation, head revision, domain revision, projection revision, lifecycle, schema and tenant placement epoch. It records the resulting requirement before it relies on the corresponding durable index work. `processed_count` counts canonical rows scanned; `enqueued_count` counts new `index_work` rows actually inserted, not attempted inserts.

`rebuilt` means every recorded baseline requirement has PostgreSQL `index_progress` at or above the required canonical and projection revisions. It does not mean public serving changed, a search alias changed, validation completed, or that later mutations were caught up. A quarantined or cancelled latest required index work makes the baseline fail rather than producing a false rebuilt result.

## Boundary, fences, and future catch-up

Request creation captures the authorized scopes' source, authority generation, scope epoch, placement epoch and mutation revision boundary. Every claimed batch locks the tenant and rechecks generation, placement and authority fences. A changed/missing scope, authority, generation epoch/schema/state, or placement epoch supersedes the job. Expired leases are reclaimable; a stale owner cannot advance the cursor, close the job, or write requirements.

The stored mutation revision is deliberately only a future catch-up boundary. Task 6B does **not** implement changed-scope rescan, validation, activation, serving/alias changes, write dual-routing, or any claim that the generation includes mutations after its captured boundary. Activation remains blocked for a managed generation: first until baseline rebuild is complete, then because catch-up and validation are not implemented.

## Operations and diagnostics

Use the authenticated, source-authorized endpoint:

```text
GET /v1/generations/{generation_id}/rebuild/diagnostics
```

It returns one job's state/phase, durable counts, claim and retry-attempt counts, retry time, timestamps, redacted error code, lease-active summary, aggregate boundary revisions, and aggregate requirement totals/satisfied/remaining/quarantined-or-cancelled count. It intentionally never returns item identifiers, raw boundary scopes, lease token, worker identifier, materialized documents, credentials, or an unbounded list. The endpoint is read-only and uses the same lifecycle-authority check as rebuild control.

OpenTelemetry names are `generation_rebuild.jobs` (bounded `state` and `phase` labels), `generation_rebuild.oldest_actionable_age`, `generation_rebuild.completed` (bounded terminal-state label), `generation_rebuild.processed_canonical_items`, `generation_rebuild.enqueued_index_work`, and `generation_rebuild.retries`. Metric export is best effort and is invoked after durable commits; a meter/exporter failure cannot change a job result. The jobs gauge reflects the most recent authorized diagnostic read, because worker and app roles are intentionally tenant-scoped and do not perform cross-tenant observation.

For an actionable job, inspect diagnostics first. `retry_wait` with `MATERIALIZATION_NOT_CURRENT` requires the normal projection/reconciliation path; do not edit the rebuild cursor. `failed` with `BASELINE_INDEX_FAILED` requires investigating the corresponding durable index work and OpenSearch availability/mapping before requesting a new generation. `superseded` is expected after a fence change; do not reactivate or reuse that generation. A `drain` job with remaining requirements waits for normal index work; it is not a reason to manually mark progress.

## Recovery and scaling

Restarting PostgreSQL or the indexer leaves the job, cursor, requirements and work durable. After lease expiry another worker resumes from the last committed cursor; repeated scans are idempotent through primary keys and `ON CONFLICT`. OpenSearch outage leaves durable index work pending/retryable, so a rebuild cannot reach `rebuilt` until PostgreSQL progress is recorded after recovery.

Diagnostic requirement aggregation is a single set-based query keyed by `(placement_bucket, tenant_id, generation_id)` and joins the existing primary-key work/progress paths. It returns one fixed-size record. Rebuild scanning remains batch-bounded (maximum 1000 rows); requirement rows grow linearly with the baseline and are retained as correctness evidence. The only expected large-tenant cost is that durable evidence and the later drain aggregation, not a diagnostic list payload.
