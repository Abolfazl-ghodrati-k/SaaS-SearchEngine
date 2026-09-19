# P1 Task 4 — Generation-bound search visibility acknowledgement

The receipt pipeline now distinguishes an accepted document being written to OpenSearch from that exact revision being observable through OpenSearch search. PostgreSQL remains authoritative for all workflow and acknowledgement state. No public search endpoint was added.

## State and transaction boundary

The existing indexer writes with `refresh=false`. When OpenSearch acknowledges the write, the same PostgreSQL transaction that commits `index_progress` now inserts one immutable `visibility_work` row. If that transaction fails, neither indexed progress nor visibility work is committed and the existing index retry remains authoritative.

Visibility work is keyed by placement bucket, tenant, concrete generation, item and projection revision. It also captures generation epoch, incarnation, canonical revision, materialization hash and the canonical hash of the complete index document. These fields cannot be changed by the worker role.

The private indexer claims visibility work using the same conventions as indexing: `FOR UPDATE SKIP LOCKED`, a unique lease token, database-time expiry, attempt count, bounded exponential retry up to 60 seconds and append-only transitions. Expired work is reclaimable after a crash. No in-memory queue is authoritative.

## Visibility proof

The OpenSearch adapter sends `_search` to the concrete generation index stored on the work item. Its filter includes tenant, item, incarnation, canonical revision, projection revision and projection hash. A hit counts only when exactly one result is returned and its complete `_source` equals the expected immutable document. Document GET is not used for visibility proof.

A missing hit records `SEARCH_VISIBILITY_PENDING` and retries normally. The application does not request refresh during normal writes or verification. This allows OpenSearch's refresh behavior to determine when the document becomes searchable. Missing generations, mapping mismatch, mismatched content and intent hash corruption are quarantined.

After proof, PostgreSQL rechecks lease ownership, generation UUID and epoch, allowed generation state, indexed progress, incarnation and materialization hash. It then advances monotonic `visibility_progress` and completes the work atomically. Old revisions cannot lower progress; retired-generation work is cancelled and cannot acknowledge a replacement generation.

## Receipt semantics

Receipt reads still require authenticated tenant/source ownership. Their indexing status is:

- `pending`: one or more required building/active generations lack indexed coverage.
- `indexed`: all required generations have matching indexed coverage, but at least one lacks matching search visibility.
- `visible`: every required generation has matching visibility evidence for the receipt's exact projected revision and incarnation.

`visible_at` is null until status is `visible`, then contains the latest visibility proof time among required generations. Required and completed generation IDs remain explicit. This is workflow acknowledgement only; it does not expose a public search API.

## Migration

Migration `0007_search_visibility.py` creates hash-partitioned `visibility_work`, `visibility_progress` and append-only `visibility_transition` tables. Parent and child tables use forced tenant RLS. The API role has read-only tenant-scoped access needed for receipts. The worker can insert rows and update only lease/status/progress columns.

## Verification

```powershell
docker compose up --build -d --wait
docker compose --profile test run --rm tests
./scripts/visibility-restart.ps1
```

The real PostgreSQL/OpenSearch tests disable automatic refresh for a test generation, prove that indexed does not imply visible, observe a retry, issue a test-only refresh, and then prove the receipt transition. Other cases cover wrong generation/revision/incarnation, stale and duplicate completion, engine outage, abrupt worker death after a successful search, and RLS/column permissions.

The restart script stops the live indexer, creates outstanding visibility work, restarts both PostgreSQL and OpenSearch with persistent volumes, proves the pending work survived, refreshes only as a test action, completes the search proof and restores the indexer.

Current limitations remain local single-node OpenSearch, demo TLS/admin engine credentials and title-only documents. This task does not qualify production refresh latency, HA or throughput. Public query compilation, ranking, filters, facets and search APIs remain unimplemented.
