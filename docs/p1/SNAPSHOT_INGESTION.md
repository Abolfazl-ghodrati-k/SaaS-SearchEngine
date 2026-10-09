# Durable snapshot ingestion

## Task 18 atomic scope publication

`POST /v1/snapshots/{snapshot_id}/publication` publishes one complete READY scope
in a single canonical transaction. The old scope stays authoritative throughout
staging and validation. The transaction locks the owned scope, compares authority,
epoch and mutation revision, validates incarnation-pinned catalog references,
applies additions/updates/removals and advances the entire scope epoch together.
Absent items become tombstones; desired items are published. Normal journal/outbox
work propagates the committed boundary asynchronously.

Admission is at most 1,000 distinct identities in the union of the old scope and
the desired snapshot, including tombstones. Replacing the same 1,000 IDs remains
admitted; disjoint replacement IDs count separately. Larger
scopes receive `SNAPSHOT_SCOPE_LIMIT` and cannot partially publish through this path.
Empty scopes, exact completion/publication retry and one-winner competing snapshots
are supported. A normal mutation committed after enumeration invalidates the stale
snapshot; a snapshot committed first invalidates ordinary writes with the old epoch.
Actual SIGKILL qualification covers both sides of the authority commit.

The preserved batch-apply endpoint remains an explicit non-atomic historical title
workflow. Rich scopes require atomic publication and receive
`ATOMIC_PUBLICATION_REQUIRED` from batch apply. Discover each source's own scope via
`GET /v1/canonical/owned-item-scope`; multiple sources have independent scopes while
item identity remains tenant-wide.

Snapshot ingestion stages a connector’s authoritative desired catalog without changing canonical state. PostgreSQL stores the snapshot, chunks, and normalized item payloads. Completion proves exact receipt; publication is a separate fenced action.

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

## Historical staging and batch-apply boundary

The following dated sections preserve the earlier implementation record. The atomic
scope publication above and [object-backed bulk imports](BULK_OBJECT_IMPORTS.md)
are the current contracts; earlier missing-capability statements are historical.

Completion now streams canonical manifest bytes through a 100-row server-side
cursor instead of materializing the entire staged catalog in Python. Chunk
count/min/max plus the existing unique key prove the exact contiguous sequence.
Explicit C collation matches the public digest's exact Unicode-ID sort order;
canonical JSON, empty-array digest and retry identity are unchanged. Status still
returns at most the admitted 1,000 chunk descriptors. These bounds are local
admission/memory guarantees, not a two-million-item or throughput qualification.

READY staging is followed by the implemented separate [fenced snapshot apply](SNAPSHOT_APPLY.md)
resource. Apply commits bounded canonical batches with durable cursors and normal
receipts/journal/outbox, preserving existing lifecycle. Create/recreate remain
unpublished; publication is separate. Earlier “future publication/apply” statements
are historical staging-slice descriptions and do not describe the current workflow.
The [Task 18 matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) distinguishes this
PostgreSQL-staged item/title contract from missing full-shape, object-backed imports.


## Historical continuation capability boundary

The streamed manifest completion and bounded resumable canonical apply remain the
supported item/title ingestion paths. Task 18 migration 0040 changes search authority
and analyzer provenance; it adds no bulk operation or object-backed import endpoint.
The frozen asynchronous bulk lifecycle, object-backed chunks/manifests, full catalog
families and broader atomic snapshot-scope serving remain REQUIRED FOR P1 and BLOCKED
in the [same Task 18 matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md).

## Historical compiled-search continuation — 2026-10-04

Migration 0041 introduces source-private compiled-search cursor sessions. It does
not alter snapshot staging, manifests, READY completion, apply receipts/checkpoints
or publication. Apply still changes authoritative canonical items batch by batch.
Whole admitted scope replacement/publication, implied removals, asynchronous bulk,
object manifests/imports and full-shape connectors remain required P1 blockers.
The new search profile consumes the same canonical proof and ordinary projection
pipeline; a successful search-profile qualification cannot close those ingestion rows.
