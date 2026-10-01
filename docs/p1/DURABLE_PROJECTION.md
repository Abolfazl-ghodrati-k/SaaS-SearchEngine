# P1.1 Task 2 — Durable projection and materialization

Historical slice record. For the current services, indexing and startup instructions, see [P1.1 generation indexing](GENERATION_INDEXING.md).

The running worker now consumes PostgreSQL outbox intent and persists a revisioned internal item materialization. Canonical acceptance remains unchanged: committed receipt/journal/state/work precede acknowledgement. OpenSearch, public search, generation configuration and connectors remain unimplemented.

## Run locally

Existing environments need `WORKER_DB_PASSWORD` from `.env.example` added to `.env`; this workspace is already updated. The example also supplies a 30-second lease and one-second idle polling interval.

```powershell
docker compose up --build -d --wait
docker compose logs -f worker
# Isolated integration PostgreSQL starts and migrates automatically:
docker compose --profile test run --rm tests
# Real API -> live worker -> persisted materialization -> container/database restart:
./scripts/restart-persistence.ps1
```

Create an item using [the authenticated acceptance example](ITEM_ACCEPTANCE.md), then poll its `progress_url`. Projection progresses through pending/processing/retry_wait to complete (or superseded when later canonical state covers an older receipt). Acceptance remains accepted; indexing remains pending. The original acceptance response/result is immutable even after projection completes.

To run several worker containers locally:

```powershell
docker compose up -d --scale worker=3 worker
# Return to one worker:
docker compose up -d --scale worker=1 worker
```

No host database or Python installation is required. The default development worker uses `search_worker`, never the admin or API database role. Automated tests use a separate `test-postgres` container/volume so the live worker cannot race test fixtures. The `probe` profile service intentionally targets the live development API/database for the restart proof. This separation adds test infrastructure, not an application microservice.

## Claim and lease algorithm

1. Read a bounded page of tenant placement identifiers from the internal registry. Iterate tenants and attempt one claim per visit; the in-memory scan cursor is only scheduling convenience. A restart scans the persisted registry again.
2. In a short tenant-scoped transaction, select one due pending/retry_wait record or expired processing record using `FOR UPDATE SKIP LOCKED`. Set processing, a process-specific worker ID, a fresh random lease token, database-clock expiry, and increment attempts. Append the claim transition, then commit.
3. Read current canonical state in a separate transaction. The outbox is a notification to build at least its target revision; its payload/arrival order never becomes canonical truth.
4. Build the bounded title-only document, then begin completion. Lock the outbox row only if worker/token/state/unexpired lease still match. Lock the canonical item and compare the full captured dependency set. If changed, retry; never allocate a newer projection revision for stale captured state.
5. Commit materialization, retained projection revision floor, work completion, and append-only completion evidence together. Recheck the lease against database time after assembly/locking. A failed check or commit rolls back all materialization/progress writes.

`SKIP LOCKED` is used only for the work queue, as described by [PostgreSQL's SELECT documentation](https://www.postgresql.org/docs/17/sql-select.html). Canonical state uses ordinary consistent reads followed by a row lock and dependency comparison, never skip-locked partial reads.

Lease tokens change on every claim, including reclaim by the same worker ID. An expired/replaced token cannot renew, complete, or schedule retries. `renew_claim` is available and tested; this short local builder does not require a background renewal loop. A process crash leaves its committed lease; another process reclaims after expiry with no operator reset. Transactions/pools retain bounded PostgreSQL timeouts. No remote service is called inside the completion transaction.

## Revision and atomicity rules

Canonical head/domain revision and projection revision are different counters. A first build of canonical revision 2 can have projection revision 1. The materialization records both. A new canonical dependency revision allocates the next retained projection revision; duplicate deliveries reuse the existing complete materialization and do not advance the floor.

The canonical head ledger's new `projection_revision` column retains that floor. Worker permissions allow updating only this operational field, which also permits the row lock; they do not allow changing title, lifecycle, source, incarnation, canonical head/domain revisions, or inserting canonical records.

Materialization is keyed by tenant/bucket/item, not by source or delivery ID. Its SQL upsert additionally requires higher source and projection revisions. Equal canonical revision with different content/incarnation is an invariant failure. Older notifications load current truth and can be completed against newer coverage. Older captured snapshots fail dependency validation and cannot overwrite an already newer materialization. Placement epoch and incarnation checks fail closed; tenant movement and recreate workflows are not introduced here.

The current materialization has schema `item-title-v1`: tenant/item/incarnation, unpublished lifecycle and title metadata, plus a content hash and exact head/domain/incarnation dependency manifest. It is an internal artifact for the currently accepted item shape, not a claim of the full Task 08 OpenSearch document. Its `indexing_state=pending` is persisted with the artifact as the durable handoff marker for a future generation-bound indexer. No generation is invented, no indexed/visible progress is reported, and no search client is called. The latest materialization can coalesce older unconsumed content; canonical truth and receipt history remain retained.

## Retry and operational behavior

Failures retain the outbox row and attempts, record a bounded safe error code/time, set retry_wait with capped exponential delay (default 2 seconds through 60 seconds), and release lease ownership atomically with a retry transition. Work is never dropped after a retry limit. If failure reporting also loses database access, the existing lease remains recoverable by expiry.

Invalid canonical data stays in retry_wait until repaired; there is no terminal quarantine or operator replay API in this slice. Source credential revocation prevents new requests but does not cancel already accepted work. Last error metadata is retained after recovery as history; completion state indicates the current outcome. Worker logs carry work/tenant/revision or bounded failure code without canonical payloads.

The worker handles SIGTERM/SIGINT, stops claiming new work, and finishes its short current attempt. SIGKILL needs no cleanup for correctness. Its health heartbeat advances after successful database/loop work; database outages make it unhealthy and trigger bounded retry. Healthy does not mean the backlog is empty or that an invalid item has been repaired.

Operators can inspect work using the containerized PostgreSQL client:

```powershell
docker compose exec postgres psql -U search_admin -d search -c "SELECT tenant_id,item_id,state,attempts,lease_until,next_attempt_at,last_error_code FROM platform.outbox ORDER BY created_at;"
```

Ordinary shutdown preserves both development and test volumes. Password initialization runs only when the worker role is absent; changing `.env` does not rotate an existing database role password. Use a deliberate privileged password rotation or restore the original local password.

## Migrations and database security

| Migration | Changes |
|---|---|
| `0003_projection` | Restricted worker login; tenant registry enumeration; tenant-scoped worker RLS; outbox lease/token/attempt/retry/completion columns and state constraints; due/expired partial indexes; retained projection floor; hash-partitioned `item_materialization`; narrower API insert grants |
| `0004_projection_history` | Hash-partitioned append-only `projection_transition`, storing work/attempt/state/actor/reason/time/revision in the same transaction as transitions; explicit migration baseline for pre-existing work |

Tenant/bucket foreign keys preserve the one authoritative placement mapping. Worker payload reads/writes require transaction-local tenant context; the global registry grant exposes placement metadata only. Runtime roles are neither superusers nor BYPASSRLS roles. The API cannot assume the worker role or update projection progress. The worker cannot change canonical content, receipt outcomes, journal evidence, or delete transition history. Partition children have forced RLS and no direct worker grants. No customer request supplies worker context.

Downgrades refuse to silently erase completed projection progress or transition history. Old migrations and the frozen P0 files remain intact. Retention, archiving, production partition sizing and database role rotation policy remain later operational work.

## Verification and limits

The real-PostgreSQL suite covers successful materialization/receipt progress, multiple OS processes competing for a claim, nonblocking skip-locked claims, abrupt death after commit of a lease, expiration/reclaim, old-token rejection, renewal, duplicate redelivery, out-of-order notifications, stale captured state, monotonic projection revisions, staged rollback, expiry during assembly, actual deferred-constraint failure at COMMIT, retry recovery, tenant/role restrictions, source revocation, placement fences and immutable transition evidence. Revision-2 fixtures use privileged atomic SQL solely because the public API still supports create only; no replace/price endpoint was added to manufacture a test scenario.

### Multiprocessing qualification

Projection concurrency tests intentionally use Python `spawn`, four competing processes, and a 20-second per-child completion deadline. Each child receives only the database URL and tenant identifier, constructs its own engine/pool, and disposes that engine on ordinary exit. The crash test deliberately uses `os._exit(23)` after the committed claim; PostgreSQL closes that process's connections, while the durable lease remains available for expiry/reclaim.

The parent owns all process handles in a `try/finally` scope, including partial startup. On timeout, child exit-code mismatch, or parent failure, all surviving siblings are killed before every started child is joined and every process handle is closed. Cleanup precedes database fixture teardown. Regression tests cover parent failure and partial startup. Do not replace this with cleanup of only the first timed-out child: its siblings can otherwise keep running against fixtures being removed. No queues or pipes are used to carry worker results; exact exit codes and persisted database state remain the assertions.

The Compose `tests` service enables bytecode caching in container-local `/tmp/python-cache`, overriding the application image's no-bytecode setting without writing caches into mounted source trees. Spawn reimports the test module and its application dependencies in each interpreter. Recompiling all of these imports in four children is unnecessary startup work: isolated comparison runs took approximately 10–11 seconds without caching versus 6–8 seconds with caching. A four-child import/connect/no-work-claim probe under generation-test load, excluding parent fixture setup, measured 11.886 seconds uncached versus 6.504 seconds cached, with all expected exit codes `3`. The concurrency, deadlines, and assertions are unchanged. This is a startup-cost reduction, not a workaround for a Psycopg deadlock: uncached comparison runs also passed after Docker Desktop recovered.

A controlled one-CPU diagnostic reproduced the uncached 20-second worker timeout, while the cached configuration passed the same four-worker test and following skip-locked test. This CPU budget was diagnostic only, not a Compose resource-limit change. Startup stack dumps showed children still compiling/importing pytest dependencies while resolving the target test module through `multiprocessing.spawn._main`, before the worker target or database engine ran. Earlier stacks inside Psycopg are another import phase, not proof of a driver deadlock. After the deliberately reproduced timeout, the following skip-locked test passed with the all-child cleanup fix; no 503 followed.

Before local qualification, ensure Docker commands and both isolated test services are responsive. A Docker-wide stall cannot be diagnosed as a projection race merely because the child stack is inside an import. Check child stacks, service health, active transactions/locks, and connection counts together; do not increase database limits or test deadlines without evidence. Recover an unresponsive local Docker runtime separately, preserving its named volumes, then repeat projection tests under generation-test load and run the complete repository suite. Focused passes alone do not qualify generation rollback.

The restart probe uses the running API and worker, waits for completed materialization, restarts PostgreSQL/API/worker, verifies persisted rows before retry, then confirms the same receipt and projection revision. It removes only its own test fixture after success. Test output and the non-secret restart artifact are recorded alongside this guide.

Remaining limits: title-only internal schema; no multi-entity fan-out or configuration/generation binding; no terminal quarantine tooling; no global fairness/throughput/HA qualification; short single-item processing with optional explicit lease renewal. Leases provide coordination and revision/dependency/token checks provide correctness. The two existing upstream TestClient deprecation warnings remain.

## Next smallest task

Add the first generation-bound indexing slice for this supported shape: bind a compatible target generation, convert the durable materialization into the frozen index document, persist index work, and apply idempotent external-revision writes with retry and progress tests. Keep the public search API separate. OpenSearch remains untouched by the current task.
