# Architecture

Status: T00 audit in progress. This document will cite actual modules and migrations before implementation proceeds.

## Approved target

PostgreSQL canonical transaction → existing durable outbox → Kafka → asynchronous workers → versioned OpenSearch generation. Search authenticates and resolves authoritative tenant/source/generation controls, then serves an OpenSearch snapshot. Ordinary catalog mutations are eventual; revocation remains immediate and fail-closed.

## Audit sections

1. Current write path: pending source trace.
2. Current indexing path: pending source trace.
3. Current search path: pending source trace.
4. Current consistency guarantees: pending source trace.
5. Kafka integration: reuse existing publication/lifecycle where compatible.
6. Data migrations: pending schema audit.
7. Retained components: pending audit.
8. Retired/simplified components: pending audit.
9. Rollback: preserve old serving behind staged rollout until all gates pass.

## T00 source-grounded audit (2026-10-16)

### Current writes and durability

`canonical_acceptance/service.py`, `native.py`, `publication/service.py`, `snapshot/apply.py`, and `snapshot/atomic.py` change `platform.canonical_item` and insert `platform.outbox` within the same PostgreSQL transaction. Rich reference/offer/inventory writes in `catalog/service.py` insert `platform.catalog_fanout` atomically; `catalog/worker.py` traverses at most 100 dependency edges per turn and inserts ordinary item outbox intents. Bulk/object ingestion delegates to these existing services. Migrations 0002/0003 establish outbox leases/RLS; 0009/0042 establish atomic publication; 0043/0051 add rich/native catalog domains; 0070 indexes durable item intent identities; 0071 tracks reconciliation failure streaks. Outbox state changes are delivery/work acknowledgements, not new canonical mutations.

### Current indexing

`projection/store.py:claim_work/read_snapshot/complete_work` leases outbox work, assembles canonical state with `catalog/projection.py`, allocates monotonic projection revisions, and transactionally creates `index_work` via `indexing/store.py:enqueue`. That enqueue covers building and active generations. `indexing/store.py:process/finish` checks generation epoch and lease, constructs immutable documents, writes OpenSearch, then persists progress/visibility evidence. `infrastructure/opensearch.py:write_named` uses strict external projection versions and read-back on conflict. `indexing/document.py:convert` represents deletion as a retained nonsearchable tombstone document: replay protection does not depend on OpenSearch delete-GC retention. Preserve this mechanism.

### Current search and security

GET `search/service.py:search` holds a transaction/resource lock through engine I/O and `_visible_items` canonically verifies candidates. POST `search/profile.py:execute` and `search/scalable.py:run` scan all PIT matches, call `_verified`/canonical proof functions, construct full-result cursor snapshots and aggregate in Python. `search/admission.py:budget` holds a pooled connection across the request. These are the hot-path responsibilities to replace behind an experimental flag. Reuse `profile.compile_query` and `catalog_profile` predicates, ranking and nested offer semantics. Source credentials authenticate access to the tenant catalog; same-tenant cross-source catalog search is explicitly supported (`tests/test_profile_search.py`). Preserve that behavior; cursor ownership remains source/principal/credential bound.

`tenancy/authentication.py:authenticated_transaction(compact=True)` calls authoritative `platform.authenticate_source_context` (0059). Retain immediate database authorization; no revocation cache is introduced. Generation routing, compilation provenance and serving epoch/version remain authoritative. Recheck before returning results so revocation/generation changes during engine I/O fail closed. Security suppression needs a separate narrowly scoped authoritative exclusion contract before normal cutover; ordinary lifecycle unpublication becomes eventual only under the new explicit mode.

### Lifecycle and reconciliation

Retain `configuration/generation_planning.py`, `generation_construction.py`, `compiled_index_construction.py`, and `indexing/{rebuild,catchup,validation,plan_activation,rollback,retirement,cleanup}.py` (0015–0039). Kafka offsets do not replace projection revisions, activation fences or catch-up watermarks. Retain existing background reconciliation (`reconciliation/store.py`, 0011/0071), but qualify two gaps: current canonical-forward discovery cannot find arbitrary extra engine documents, and unchanged item-head proofs can miss lost reference fanout. T10 must compare freshly assembled dependency content and independently scan scoped index identities in bounded batches.

### Proposed integration and migrations

Use a bounded publisher over existing transactionally written intents. Debezium Outbox Router is not a direct fit: outbox rows are mutable leased work, reference changes first use catalog_fanout, and lifecycle expects durable SQL acknowledgements. Add transport records atomically through database triggers on these existing intents, with stable versioned tenant/source/entity envelopes and durable per-transport delivery/handling metadata. Backfill retained intents idempotently. Kafka workers validate each envelope against its authoritative intent under RLS before invoking existing leased processing. Kafka is required for new transport mode; legacy loops are disabled for corresponding work in that mode. Generation lifecycle SQL work remains the single lifecycle authority.

### Rollout and rollback

Default remains legacy verified serving until shadow convergence, security, exact search contract and performance gates pass. Experimental indexed serving uses PIT/search_after with bounded private cursor ownership rather than complete catalog snapshots. The response scope must explicitly say indexed PIT, not canonical verified. Exact nested facets require distinct-root item counts; incomplete/truncated results must expose completeness or fail. Grouping needs a separately proved implementation before being enabled in experimental mode. Rollback disables the experimental flag and restores the old consistency contract; transport rollback drains/resumes retained SQL work without deleting event evidence. No historical migration or evidence is removed.
