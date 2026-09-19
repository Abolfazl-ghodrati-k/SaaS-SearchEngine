# Canonical projection reconciliation and repair

Reconciliation derives desired state only from PostgreSQL canonical truth. It may read a concrete OpenSearch generation to detect projection loss, but it never treats OpenSearch as authority and never writes OpenSearch directly. Every repair restores work in the existing projection, indexing, or visibility queues.

## Durable model

Migration `0011` adds `reconciliation_cursor` and partitioned `reconciliation_work`. A work row binds tenant, source, item, incarnation, canonical head, desired lifecycle, and—when one exists—a concrete building or active generation plus its epoch. It records reason, attempts, lease ownership, retry timing, observed state, repair action, failures, and completion outcome.

The state flow is:

```text
pending -> processing -> healthy
                      -> repair_enqueued
                      -> superseded
                      -> retry_wait -> processing
                      -> quarantined
```

Claims use `FOR UPDATE SKIP LOCKED`, a random lease token, database-clock expiry, and exact owner/token checks. Engine outages use capped exponential backoff. Attempt 8 quarantines persistent failure with first/last failure timestamps and an error code. An expired claim is reclaimable without manual repair.

## Desired state and divergence

The reconciler compares current canonical incarnation, head revision, and lifecycle with `item_materialization`. Missing, behind, wrong-incarnation, wrong-lifecycle, or stale-live materialization restores normal projection outbox work. A materialization ahead of canonical truth is impossible and is quarantined rather than rewriting canonical data.

For each bound building or active generation, the current materialization must have matching index progress and an exact OpenSearch document. Missing or stale work is enqueued through `index_work`; a completed intent is safely reopened when its engine document has disappeared. Once indexed, visibility progress must match generation, incarnation, canonical revision, projection revision, and materialization hash. Missing evidence restores `visibility_work`.

Retired generations and changed generation epochs supersede their reconciliation work. A canonical mutation, delete, or recreate between scheduling and evaluation also supersedes the old work. Existing worker fences remain responsible for rejecting any later stale attempt.

Deleted items require a tombstone materialization and non-searchable tombstone index document. Public search independently joins hits to active canonical and exact visibility state, so reconciliation never weakens request-time serving correctness. Unpublished items may converge internally but remain non-public.

## Discovery and on-demand use

`discover_batch(engine, tenant, source, limit)` uses `(tenant_id, source_id, item_id)` ordering and a durable cursor. Batches are limited to 1–1000 records and never load the full catalog. The supporting covering index is `canonical_reconciliation_scan`. Reaching the end advances the cursor cycle and starts the next bounded pass.

`request_items(engine, tenant, source, item_ids, reason)` schedules 1–100 unique item IDs. UUIDv5 identity plus a database unique index prevents duplicate work for unchanged canonical/generation state. The interface runs as `search_worker`; it is intentionally not a public HTTP endpoint.

The Compose `reconciler` service continuously advances bounded cursors and evaluates at most one claimed item per tenant pass. Operators can inspect counts and details directly:

```sql
SELECT state, count(*) FROM platform.reconciliation_work GROUP BY state;
SELECT tenant_id,item_id,reason,state,attempts,last_error_code,
       observed_state,repair_action
FROM platform.reconciliation_work
WHERE state IN ('repair_enqueued','quarantined');
```

## Permissions and scaling

The worker role receives tenant-RLS access to reconciliation tables, tenant-scoped source registration reads, and a narrow outbox insert column grant for reconciliation origins. It receives no canonical content update permission and no API role privilege expansion. Outbox origin constraints require exactly one mutation receipt, publication, or reconciliation origin.

Ready and expired partial indexes support claims. The canonical covering index supports deterministic cursor scans. Work is hash-partitioned by placement bucket. OpenSearch checks are single-item reads against the bound concrete generation and occur only for current materializations with recorded generation work; the reconciler never performs an unbounded engine scan.

## Verification

```powershell
docker compose --profile test run --rm tests
.\scripts\reconciliation-restart.ps1
```

The integration suite uses real PostgreSQL and OpenSearch. It covers queue restoration, absent engine documents, visibility repair, duplicate scheduling, mutation supersession, concurrent claims, lease recovery, outage retry/quarantine, retired generations, bounded discovery, and tenant isolation.

