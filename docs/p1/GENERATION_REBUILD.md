# P1.2 — Canonical-only generation rebuild

## Source of truth and lifecycle

PostgreSQL canonical items and their current materializations are the only rebuild input. OpenSearch is a derived, concrete-generation projection and is never scanned to decide what to rebuild. A caller with lifecycle authority for the tenant's item scope requests a rebuild of one already-`building` generation. The durable job progresses through `scan`, then `drain`, and reaches exactly one terminal state: `rebuilt`, `superseded`, or `failed`.

The scan cursor is durable. Each batch accepts only materializations that match the canonical incarnation, head revision, domain revision, projection revision, lifecycle, schema and tenant placement epoch. It records the resulting requirement before it relies on the corresponding durable index work. `processed_count` counts canonical rows scanned; `enqueued_count` counts new `index_work` rows actually inserted, not attempted inserts.

`rebuilt` means every recorded baseline requirement has PostgreSQL `index_progress` at or above the required canonical and projection revisions. It does not mean public serving changed, a search alias changed, validation completed, or that later mutations were caught up. A quarantined or cancelled latest required index work makes the baseline fail rather than producing a false rebuilt result.

## Boundary, fences, and durable catch-up

Request creation captures the authorized scopes' source, authority generation, scope epoch, placement epoch and mutation revision boundary. Every claimed batch locks the tenant and rechecks generation, placement and authority fences. A changed/missing scope, authority, generation epoch/schema/state, or placement epoch supersedes the job. Expired leases are reclaimable; a stale owner cannot advance the cursor, close the job, or write requirements.

The stored mutation revision is an aggregate scope-change counter, not an event offset. After a successful baseline, an authorized caller starts or reads catch-up with:

```text
POST /v1/generations/{generation_id}/catch-up
GET  /v1/generations/{generation_id}/catch-up
```

Catch-up has its own durable lifecycle: `pending`, `catching_up`, `retry_wait`, then `caught_up`, `superseded`, or `failed`. Its phases are `capture`, `scan`, `drain`, `converge`, and `done`; baseline `rebuilt` is never overloaded to mean caught up.

At the start of each pass, a short tenant advisory lock plus row locks on the authoritative ownership scopes capture source, scope, mutation revision, authority generation, scope epoch, and placement epoch. Equal revisions need no scan. A higher mutation revision with unchanged fences causes a full canonical rescan of that scope. Source/scope topology changes, authority-generation changes, scope-epoch changes, placement-epoch changes, generation epoch/schema/state changes, or loss of lifecycle authority supersede the job. There is deliberately no event replay or invented fence-transition behavior.

Each changed scope is traversed by `(placement_bucket, tenant_id, source_id, scope_id, item_id > cursor) ORDER BY item_id LIMIT batch_size`. The default is 100 and the database-enforced maximum is 1,000. A row is eligible only when materialization identity, incarnation, canonical/head and domain revisions, lifecycle, projection revision, schema, and placement epoch match current canonical state. Missing or stale materialization leaves the cursor unchanged, requests the existing reconciliation path, and enters `retry_wait`.

Catch-up reuses `generation_rebuild_item` as cumulative generation/item requirement evidence and the existing unique `index_work` relation. A newer ordinary incremental projection can therefore satisfy an older catch-up requirement. Drain succeeds only when every cumulative requirement has `index_progress` at least as new in both projection and canonical revision. The latest applicable quarantined or cancelled work fails the catch-up. An OpenSearch write without committed PostgreSQL progress cannot satisfy drain.

After drain, convergence locks and compares authoritative scope state with that pass's target boundary. Compatible revision advances start another bounded pass from an empty per-scope cursor. Unchanged state becomes `caught_up`; incompatible changes supersede. A repeated POST returns the same job, and reopens a previously caught-up job at `converge` only when authoritative boundary state has subsequently changed.

The legacy generation-ID activation route remains blocked for every plan-bound generation.
After successful Task 11 validation, the dedicated [Task 12 plan-bound activation
resource](PLAN_BOUND_GENERATION_ACTIVATION.md) can publish the candidate only while D and
all serving/provenance fences remain current. Rollback and final generation retirement
remain out of scope.

## Durable generation validation

The generation-ID workflow below remains the legacy validation contract. Plan-bound
generations use the stricter [Task 11 serving-readiness resource](PLAN_BOUND_GENERATION_VALIDATION.md),
which binds Tasks 8–10, persists immutable B/C/D evidence, and cannot be consumed by the
legacy activation route.

An authorized lifecycle controller starts or reads validation with:

```text
POST /v1/generations/{generation_id}/validate
GET  /v1/generations/{generation_id}/validation
```

Validation has an independent durable lifecycle: `pending`, `validating`, `retry_wait`, then `validated`, `stale`, `superseded`, or `failed`. Its phases are `preflight`, `reconcile`, `aggregate`, `query_checks`, `performance`, `finalize`, and `done`. The request is idempotent for an identical caught-up boundary. It requires a `building` generation, completed rebuild and catch-up, current lifecycle authority, and an exact current catch-up boundary. Validation never performs catch-up or repairs canonical/OpenSearch state.

The immutable validation boundary copies source ID, scope ID, mutation revision, authority generation, scope epoch, and placement epoch from the converged catch-up. Every phase rechecks generation epoch/schema/physical identity, building state, placement, authority and scope topology. A compatible mutation-revision advance produces `stale`; an incompatible authority, scope, placement, generation, schema or topology change produces `superseded`. Finalization repeats this guard under the tenant lock in the same transaction that commits `validated`.

Preflight proves that the explicit concrete index exists and remains non-serving: its strict mapping, `_meta` generation/schema fingerprint, analyzer configuration, shards/replicas, and absence of aliases must match the registered generation mapping. It also proves current PostgreSQL materialization identity/revisions/lifecycle/schema/placement before scanning. Mismatches fail; validation never edits mappings or index settings.

Reconciliation traverses canonical items by deterministic `item_id > cursor ORDER BY item_id LIMIT batch_size`; the default is 100 and enforced maximum is 1,000. Each page joins current materialization in one set-based PostgreSQL query, builds the exact expected indexed document with the existing converter, and uses one bounded OpenSearch `_mget` plus one bounded search request. It compares document/tenant identity, incarnation, canonical and projection revision, engine external version, lifecycle/searchability, schema marker, projection hash, and complete expected content. Missing, stale, wrong-incarnation, wrong-tenant, lifecycle, hash, or content mismatches fail with counters and at most ten identifier/reason samples—never raw documents.

The aggregate phase reconciles exact total, active/searchable, unpublished, tombstoned, tenant, and schema-marker counts. Complete expected coverage plus exact total parity detects extras. Tombstones remain documents under the frozen projection contract. Search visibility and aggregate lag use bounded retry without `_refresh`; OpenSearch unavailability is transient. Hard mapping/content/query errors are deterministic failures.

Query checks call the existing concrete-generation lexical executor rather than a second query engine. They exercise lexical retrieval, the existing tenant/lifecycle/searchability filters, deterministic score/item sorting and bounded result-prefix behavior, plus exclusion of non-active items. Exact totals and lifecycle/tenant buckets are checked in the aggregate phase. The current P1 runtime has no structured product filters beyond these mandatory filters, cursor pagination, same-offer grouping, or facet API; those unsupported future semantics are explicitly excluded rather than invented. An active compatible generation, when present, is queried only as bounded diagnostic evidence and is not a completion dependency.

Representative reconciliation and query/aggregate latency maxima are recorded. Timeouts, shard failures, resource rejection, and required-query errors block completion, but no unmeasured production SLO is invented. These local checks are not P1.4 capacity qualification.

OpenTelemetry metrics are bounded: `generation_validation.jobs` (`state`, `phase`), `generation_validation.oldest_actionable_age`, `generation_validation.completed` (`outcome`), `generation_validation.documents_verified`, `generation_validation.mismatches` (`type`), `generation_validation.query_checks` (`outcome`), and `generation_validation.retries`. They never label tenant, source, generation, item, worker, or scope identifiers.

**VALIDATED != ACTIVE. VALIDATED != SERVING. VALIDATED != PRODUCTION LOAD QUALIFIED.** `validated` means only that the non-serving concrete generation passed the supported P1 correctness gates against an authoritative boundary that remained current at the transactionally fenced final check.

## Operations and diagnostics

Use the authenticated, source-authorized endpoint:

```text
GET /v1/generations/{generation_id}/rebuild/diagnostics
```

It returns one job's state/phase, durable counts, claim and retry-attempt counts, retry time, timestamps, redacted error code, lease-active summary, aggregate boundary revisions, and aggregate requirement totals/satisfied/remaining/quarantined-or-cancelled count. It intentionally never returns item identifiers, raw boundary scopes, lease token, worker identifier, materialized documents, credentials, or an unbounded list. The endpoint is read-only and uses the same lifecycle-authority check as rebuild control.

OpenTelemetry names are `generation_rebuild.jobs` (bounded `state` and `phase` labels), `generation_rebuild.oldest_actionable_age`, `generation_rebuild.completed` (bounded terminal-state label), `generation_rebuild.processed_canonical_items`, `generation_rebuild.enqueued_index_work`, and `generation_rebuild.retries`. Metric export is best effort and is invoked after durable commits; a meter/exporter failure cannot change a job result. The jobs gauge reflects the most recent authorized diagnostic read, because worker and app roles are intentionally tenant-scoped and do not perform cross-tenant observation.

Catch-up follows the same bounded convention with `generation_catchup.jobs`, `generation_catchup.oldest_actionable_age`, `generation_catchup.completed`, `generation_catchup.processed_canonical_items`, `generation_catchup.enqueued_index_work`, and `generation_catchup.retries`. The only labels are the closed state and phase vocabularies. The authenticated GET response is one bounded record: status, phase, pass/scope/cursor progress, precise counters, attempts, timestamps, and a redacted error code. It never exposes raw boundaries, item lists, documents, worker IDs, or lease tokens.

For an actionable job, inspect diagnostics first. `retry_wait` with `MATERIALIZATION_NOT_CURRENT` requires the normal projection/reconciliation path; do not edit the rebuild cursor. `failed` with `BASELINE_INDEX_FAILED` requires investigating the corresponding durable index work and OpenSearch availability/mapping before requesting a new generation. `superseded` is expected after a fence change; do not reactivate or reuse that generation. A `drain` job with remaining requirements waits for normal index work; it is not a reason to manually mark progress.

## Recovery and scaling

Restarting PostgreSQL or the indexer leaves the job, cursor, requirements and work durable. After lease expiry another worker resumes from the last committed cursor; repeated scans are idempotent through primary keys and `ON CONFLICT`. OpenSearch outage leaves durable index work pending/retryable, so a rebuild cannot reach `rebuilt` until PostgreSQL progress is recorded after recovery.

Run `scripts/generation-catchup-restart.ps1` for the live catch-up qualification. It proves PostgreSQL restart during a partially committed keyset scan, indexer restart during drain, OpenSearch outage/recovery without false progress, and expired-lease reclaim with stale-owner rejection.

Run `scripts/generation-validation-restart.ps1` for the live validation qualification. It proves PostgreSQL and validation-worker restart after a committed keyset checkpoint, OpenSearch outage/recovery into `retry_wait` without false progress, expired-lease reclaim with stale-owner rejection, terminal reopen on a newer caught-up boundary, and canonical-boundary mutation preventing a false `validated` result.

Diagnostic requirement aggregation is a single set-based query keyed by `(placement_bucket, tenant_id, generation_id)` and joins the existing primary-key work/progress paths. It returns one fixed-size record. Rebuild and catch-up scans remain batch-bounded (maximum 1000 rows); requirement rows grow linearly with the baseline and are retained as correctness evidence.

The catch-up claim queries use the partial `generation_catchup_due` and `generation_catchup_expired` indexes and return at most one row. Scope scans use `canonical_scope_apply_scan`; their predicate fixes placement, tenant, source, and scope, their ordering is `item_id`, and their result is bounded by batch size. Requirement/work creation is one set-based CTE per page and relies on the requirement primary key plus the existing index-work uniqueness constraint. Drain is a cumulative generation-keyed proof over requirement and progress primary keys, with a latest-revision lateral lookup only for an unsatisfied terminal failure.

For a 2M+ item scope, one compatible mutation revision advance intentionally costs a full keyset rescan because the revision is not an event stream. Continuous writes can cause repeated O(scope-size) passes, but never one unbounded transaction: each page, drain attempt, and convergence check commits independently and is lease-reclaimable. Adding an event log or per-item change stream is explicitly not part of this task.

Full validation is also intentionally O(N): every expected document is read and compared, followed by constant-size aggregate/query gates. It uses the generation-validation primary key, `generation_validation_due` and `generation_validation_expired` partial indexes, canonical/materialization primary-key joins, keyset pagination, and bounded bulk OpenSearch reads. At 2M+ documents, runtime and engine read load are material and must be scheduled/observed; correctness is not weakened to avoid that cost.

## Task 13 rollback catch-up

A [Task 13 rollback](DURABLE_GENERATION_ROLLBACK.md) reuses the requirement and
index-work machinery to converge an already-retained index through a separately
persisted applicability boundary R. It does not rewrite baseline B, catch-up C, or
validation D and does not perform another initial rebuild. Final generation retirement
and index deletion remain later boundaries.
