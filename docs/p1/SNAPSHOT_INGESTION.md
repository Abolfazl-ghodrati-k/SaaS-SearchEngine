# Durable snapshot ingestion

Snapshot ingestion stages a connector’s authoritative desired catalog without changing canonical state. PostgreSQL stores the snapshot, chunks, and normalized item payloads. Completion proves exact receipt and stops; publication is a separate future task.

## Identity and lifecycle

A snapshot is identified by authenticated tenant and source plus caller-provided `snapshot_id`. Its durable identity records the owned scope, authority generation, scope epoch, and explicit `expected_mutation_revision` captured before source enumeration. The caller obtains all three fences from the public scope checkpoint. Creation rejects a mutation revision that is already stale; it never substitutes the server's current revision.

```text
receiving -> ready
          -> failed (reserved terminal state)
```

`ready` snapshots are immutable. Exact create, chunk, and completion retries return their existing result. Reusing an identity with different content returns `IDEMPOTENCY_CONFLICT`. Receiving rows retain `created_at`, allowing a later cleanup job to identify abandonment; this slice does not delete them.

## API

```text
POST /v1/snapshots
PUT  /v1/snapshots/{snapshot_id}/chunks/{chunk_number}
POST /v1/snapshots/{snapshot_id}/complete
GET  /v1/snapshots/{snapshot_id}
```

Tenant and source come only from verified JWT context. Chunk numbers are zero-based and may arrive in any order. Status responses list accepted chunks and received counts, enabling restart-safe resume.

Limits are 100 items per chunk, 1,000 chunks, 100,000 declared items, and 262,144 request bytes per chunk. Other snapshot requests retain the 16,384-byte HTTP boundary. These are P1 admission limits rather than production throughput claims.

A complete authoritative scope may contain zero items. Its only canonical representation is `expected_item_count = 0`, `expected_chunk_count = 0`, no uploaded chunks, and `manifest_hash = digest([])` using the normal manifest algorithm. Empty chunks remain invalid: every uploaded chunk contains between 1 and 100 items. A zero chunk count is therefore valid only for a genuinely empty snapshot; mismatched counts, uploaded chunks, or a non-empty digest are rejected by the normal completion checks.

## Canonical digest

Each item is normalized to compact UTF-8 JSON with sorted object keys:

```json
{"item_id":"opaque-id","payload":{"title":"NFC normalized title"}}
```

The manifest representation is the array of these records sorted by exact `item_id`. SHA-256 of that canonical byte sequence is encoded as lowercase `sha256:<hex>`. JSON whitespace, object field order, upload order, and chunk boundaries therefore do not change the digest. A chunk uses the same canonical records sorted within that chunk.

For an empty sequence, the same construction hashes the canonical JSON bytes `[]`; there is no sentinel item, fabricated chunk zero, or alternate digest scheme.

Completion locks the snapshot and scope in one transaction, then verifies current authority generation and scope epoch, the exact contiguous chunk sequence `0..N-1`, item count, uniqueness, and manifest digest. Only then does it atomically transition to `ready`. Missing chunks and manifest mismatches leave the snapshot receiving and resumable.

Manifest completion proves structural integrity, not freshness. A READY snapshot retains its immutable observation mutation revision. Apply rechecks that revision and supersedes a stale observation rather than changing its fence or rebasing its contents.

Zero-item snapshots carry the same authority generation, scope epoch, and mutation-revision observation fences. They are complete observations, not delete-all commands. Partial, interrupted, or otherwise incomplete enumeration cannot use absence to infer deletion.

## Concurrency and isolation

Chunk uploads lock their snapshot row. This serializes duplicate and cross-chunk item checks; the snapshot-wide item primary key is the final duplicate constraint. Completion takes the same lock, so it observes either the complete final chunk transaction or the earlier state. Two completion requests produce one transition and one exact retry.

All three tables enforce forced tenant-and-source RLS. Authentication also checks principal, credential version, and active source on every call. Upload and completion recheck scope ownership, authority generation, and scope epoch. Stale snapshots cannot become ready.

No snapshot operation writes `canonical_item`, receipts, journal, outbox, OpenSearch, or projection state. Task 5 may consume only a validated `ready` snapshot through a separately fenced publication transaction.

## Verification

```powershell
docker compose --profile test run --rm tests
.\scripts\snapshot-restart.ps1
```

The restart proof uploads an out-of-order partial snapshot, restarts PostgreSQL, resumes and completes it, restarts again, and proves immutable completion plus exact retry.
