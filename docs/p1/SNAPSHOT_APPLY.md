# Fenced snapshot apply

A READY snapshot is immutable desired state. `POST /v1/snapshots/{snapshot_id}/apply` creates one durable application job and returns immediately. `GET` on the same path reports its checkpoint and create, update, unchanged, delete, and recreate totals. An exact repeat returns the same job.

Apply admission locks the ownership scope and compares the snapshot's authority generation, scope epoch, and `expected_mutation_revision` with current scope state. A mismatch produces a durable `superseded` job with the bounded reason `authority_generation_changed`, `scope_epoch_changed`, or `mutation_revision_changed`. The client must recover the public scope checkpoint, enumerate the source again, and create a new snapshot; Core never silently rebases stale contents.

## Lifecycle and fencing

Jobs move through `pending -> applying -> pending` for successful batches and finish as `applied`. Failed attempts enter `retry_wait`; an expired `applying` lease is reclaimable. Authority generation or scope epoch changes finish the job as `superseded`. Requesting a newer READY snapshot for the same scope supersedes older unfinished jobs. Each batch locks the ownership scope and rechecks both fences before changing canonical rows. This is also the lock used by single-item mutation and publication, so their decisions serialize with the snapshot diff.

Pending, applying, and retry-wait jobs form a durable scope apply fence. Public incremental mutation and publication attempts receive `SNAPSHOT_FENCE_CONFLICT`; they do not wait on worker identity or a process-local lock. Every batch also compares the scope mutation revision with the job's durable `current_mutation_revision`. Effective snapshot item changes advance both counters by the same amount in the batch transaction. The final batch advances the scope epoch, and every scanned canonical row is handed to that new epoch. Buffered requests carrying the observation epoch then fail their normal scope fence and must recover publicly.

The job binds the snapshot ID, manifest hash, scope, authority generation, and scope epoch. Workers only read that immutable READY snapshot. A completed job is durable evidence and is never rerun logically.

## Bounded diff

The job has two keyset-scanned phases:

1. `items` reads staged items with `item_id > cursor_item_id`, left joins canonical rows, and orders by `item_id`.
2. `deletes` reads live canonical rows, including retained tombstones, in the exact tenant/source/scope that are absent from the staged snapshot, using `NOT EXISTS`, the same keyset cursor, and the same ordering. Tombstones are unchanged but participate in the bounded epoch handoff.

The default batch is 100 rows and the schema permits at most 1,000. No OFFSET scan or full catalog load is used. The staged and canonical covering indexes start with placement, tenant, source, snapshot/scope, and item ID. PostgreSQL performs the comparison join once per batch; writes occur only for effective changes.

A READY zero-item snapshot enters these same phases. Its empty `items` phase advances to `deletes`, whose indexed anti-join finds every canonical item absent from the complete scope in bounded keyset batches. It does not issue a separate or unbounded delete-all operation. Authority, scope, mutation-revision, ownership, and incarnation protections are identical to non-empty apply; a stale empty observation is superseded before it can delete newer state.

Each batch transaction contains its canonical changes, mutation receipts, mutation journal entries, projection outbox records, counters, and next cursor. A crash before commit leaves none of them. A crash after commit resumes after the durable cursor. Stable snapshot/item-derived receipt, work, event, and recreated-incarnation identities provide a final idempotency fence.

## Canonical and publication rules

- Missing canonical row: create revision 1 in `unpublished` state.
- Different metadata: replace once, preserve incarnation and lifecycle, and advance head/domain revisions.
- Equivalent metadata: count unchanged; write no receipt, journal, or outbox row.
- Missing desired item: tombstone only when it belongs to the exact authenticated source and ownership scope.
- Desired tombstoned item: recreate with a new incarnation generation and `unpublished` state.

Created and recreated items remain unpublished. Snapshot ingestion and apply never make data public and never write OpenSearch. Existing atomic publication remains the only publication boundary. Updates to active items preserve their lifecycle. Deletes become immediately ineligible in canonical truth; durable tombstone outbox work then removes stale downstream projection/index state. Reconciliation can recreate downstream work from canonical truth.

The design targets catalogs above two million items through bounded memory, bounded transactions, keyset traversal, indexed anti-joins, resumable checkpoints, and per-batch metrics. Production tuning should choose batch size from measured lock time and WAL pressure.

## Operations and diagnostics

`GET /v1/snapshot-apply/diagnostics` is an authenticated, read-only, tenant-and-source-scoped operational view. It returns counts for `pending`, `retry_wait`, `applying`, `applied`, `superseded`, and `failed`; the oldest *actionable* pending/retry job (one whose `next_attempt_at` has arrived); and at most ten newest failed or superseded jobs with a bounded reason code. It returns no payloads, lease tokens, worker IDs, credentials, or stack traces. The normal bearer credential is both required and the isolation boundary; there is no cross-tenant or operator-wide endpoint in this deployment.

The OpenTelemetry meter `search_platform.snapshot_apply` records the following names with no high-cardinality attributes:

- `snapshot_apply.jobs` — latest observed job count, with the bounded `state` attribute only.
- `snapshot_apply.oldest_actionable_age` — observed age in seconds of the oldest actionable job.
- `snapshot_apply.completed` — jobs that reached `applied` or `superseded`, with only the bounded `state` attribute.

No metric uses snapshot, item, tenant, source, or worker IDs as an attribute. The diagnostic aggregate and oldest-job query execute in PostgreSQL; the actionable partial index excludes terminal history, state counts use the source/status index, and the terminal list uses a newest-first partial index with `LIMIT 10`. These signals describe durable job rows, not canonical correctness, publication/index visibility, worker liveness, or an alert threshold. A nonempty backlog or old job needs workload-specific interpretation; it does not by itself prove degradation.

## Local verification

```powershell
docker compose --profile test run --rm tests
.\scripts\snapshot-apply-restart.ps1
```
