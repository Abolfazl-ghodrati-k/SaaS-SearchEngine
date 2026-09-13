# Task 13A — Platform Storage Architecture and ADR

**FROZEN FOR DESIGN — 2026-09-13.** This document selects the first production storage architecture for platform-owned canonical data. It refines the Task 07 logical projection and Task 12 data-plane contracts without changing their semantics. It does not create physical DDL or start P1.

## ADR-013: workload-based storage placement

**Decision:** use PostgreSQL as the first production transactional database for canonical operational state, hot journal/receipts, outbox, snapshot metadata and projection/index progress. Use S3-compatible platform object storage for bulk/snapshot bodies, validation reports, backups and tiered immutable journal payload segments. Use OpenSearch only for rebuildable retrieval generations.

The split is driven by access and consistency patterns:

```mermaid
flowchart LR
    API[Canonical API] --> PG[(PostgreSQL<br/>truth and workflow)]
    API --> OBJ[(Object storage<br/>large immutable artifacts)]
    PG --> PW[Projection workers]
    OBJ --> PW
    PW --> PG
    PG --> IW[Indexer workers]
    IW --> OS[(OpenSearch<br/>retrieval projection)]
    PG --> ARCH[Journal archiver]
    ARCH --> OBJ
```

PostgreSQL provides atomic multi-row transactions, conditional updates, unique constraints, relational reference checks, ordered per-scope revisions, mature indexing, partitioning, replication and point-in-time recovery with lower initial operational complexity than a distributed SQL system. These match canonical acceptance more closely than eventual key-value or append-only systems.

Object storage provides cheaper durable capacity, multipart upload, integrity metadata and lifecycle tiers for large sequential artifacts. It is not used for per-mutation concurrency decisions. OpenSearch is optimized for retrieval and aggregations; it does not participate in canonical acceptance transactions.

## Decision assumptions and qualification envelope

Task 11 requires qualification with at least 2,000,000 root items; Task 12 requires at least 100 tenants. These are minimum test conditions, not measured production facts. The first production storage design must be benchmarked across:

- 2 million and a larger stress tier of canonical items, with recorded group/offer/inventory/reference multipliers;
- at least 100 tenants, including skew where one tenant owns most data and update traffic;
- steady and burst mutation rates, one-million-record snapshots, hot price/inventory keys and category/inventory fan-out;
- retained receipts/journal volume at proposed hot and archive periods;
- concurrent ingestion, projection, indexing, rebuild scan, archival, backup and replica recovery.

No row-count, byte, QPS or retention estimate becomes a capacity promise until the generator parameters and measurements are recorded. Partition count, instance size and replicas are qualification outputs.

## Storage placement by workload

### A. Operational canonical state — PostgreSQL

**Data:** tenant/source registration, entity heads and incarnations, canonical domain state, ownership, references/reverse references, tombstone/version floors, scope epochs and current configuration/generation references.

**Read pattern:** indexed point reads by `(tenant_id, entity_type, entity_id)`; domain assembly; bounded reference traversal; tenant/scope scans for snapshot publication and rebuild; conflict reads by receipt/revision.

**Write pattern:** small conditional transactions, frequent independent domain updates, unique idempotency inserts, reference changes and lifecycle transitions. Hot commercial/inventory updates can concentrate on a subset of entities.

**Indexes:** primary/unique indexes start with tenant and logical key; partial indexes cover active heads and uncompleted work; reverse-reference indexes cover target tenant/type/ID/incarnation; revision/scope indexes support bounded catch-up scans. Avoid indexing large payload fields or low-selectivity booleans alone. Every index must justify a query and have write-cost measurements.

**Partitioning:** begin with hash partitioning by a stable tenant placement bucket for high-volume canonical tables, with optional subpartitioning by entity family or time only when measured. Large dedicated tenants may receive their own bucket/database placement through control-plane metadata. Tenant IDs remain in every key even in dedicated placement. Partitioning must preserve the short entity/domain and admitted snapshot-scope transactions.

**Scale path:** tune one HA PostgreSQL replica set first; add read replicas only for safe stale-tolerant scans/analytics, never concurrency decisions. Scale vertically and partition within a cluster before application sharding. When write, storage, vacuum or recovery evidence crosses a declared threshold, move tenant placement buckets to independently operated PostgreSQL clusters. The router uses tenant placement metadata; Search Core logic does not change.

**HA/recovery:** one writer with synchronous standby across failure domains for acknowledged durability, an asynchronous disaster-recovery copy where required, continuous WAL archiving, encrypted backups and tested PITR. Exact topology follows service-tier RPO/RTO. Failover fencing prevents two writers. Backups are useless until restore and reconciliation drills pass.

**Limits:** cross-shard atomic transactions are intentionally avoided. Very large authoritative scopes are split. Hot tenants can cause lock/index/vacuum pressure. PostgreSQL does not provide effortless global multi-region writes; a tenant has one authoritative write region in the initial design. Repartitioning and tenant moves require controlled copy/catch-up/cutover.

### B. Mutation journal and audit history — PostgreSQL hot tier plus object archive

**Data:** immutable normalized canonical mutation envelope/payload or content reference, receipt identity, actor/source, request hash, resulting revisions, outcome, timestamps, trace and integrity metadata.

**Read pattern:** rare point lookup by receipt/event ID; bounded tenant/entity/time investigation; sequential export/replay; compliance audit. It is not scanned on every search or normal projection.

**Write pattern:** append-heavy, one record per accepted/rejected terminal request as policy requires, committed with operational state for accepted mutations. No in-place payload edits.

**Placement:** recent journal headers and payloads stay in time-partitioned PostgreSQL for transactional atomicity and operational investigation. A background archiver writes closed immutable segments in a compact compressed analytical format to object storage, verifies count/range/hash, records the archive manifest transactionally, then removes eligible hot payloads according to policy. Minimal receipt keys, outcome, hashes and required version floors remain online for the idempotency/replay window.

**Retention:** configure hot lookup, idempotency, audit and archive retention separately under platform minima and legal policy. Expiring detailed payload does not delete current canonical truth, tombstone/version floors or an idempotency record still inside its promised retry window. Object lifecycle moves verified segments to colder tiers and eventually deletes them under audited policy.

**Replay:** normal index rebuild scans current canonical state. Journal replay creates an isolated fenced recovery job with tenant/scope/time bounds, ordered segment manifests and state-hash comparison. It never feeds customer-native messages or overwrites live truth by arrival order. Archived payload loss outside the guaranteed window reduces forensic replay but must not prevent rebuilding current OpenSearch state.

**Integrity:** each record has canonical content hash and immutable sequence identity; archive segments record ordered range, count, segment hash and source partition. Encryption, object versioning/immutability where required, access logs and periodic verification protect audit evidence. A hash chain or signed checkpoint can be enabled per compliance tier; it is not a substitute for access control.

### C. Projection/materialization state — PostgreSQL

**Data:** projection target/coalescing state, revisioned latest document payload, content/dependency/configuration hashes, dependency revisions, build status, index work by generation, leases, attempts and visibility progress.

**Read pattern:** point load by tenant/item, range claims using skip-locked or equivalent leasing, rebuild partition scans, status lookup and dead-letter remediation.

**Write pattern:** coalesced upserts, immutable or append-bounded materialization revisions, lease heartbeats and conditional completion. The latest complete document is written with its index intents atomically.

**Placement:** metadata and normally sized serialized documents use separate partitioned PostgreSQL tables so canonical point transactions do not carry large document indexes. Large payloads use compressed binary/JSON storage with strict document-size ceilings; exceptionally oversized canonical items reject or use a qualified external payload reference, never silent truncation. Old materialization payloads expire after all live/rollback generations and audit windows release them.

**Consistency:** workers read a consistent canonical dependency set, allocate a platform projection revision and compare dependencies before commit. Index progress cannot advance without the matching document revision. Leases coordinate work but revisions provide correctness after lease loss.

**Scale:** independent table/partition/index tuning, worker batch scans and connection pools isolate this workload from API transactions. Dedicated tenants can move with their canonical placement. Rebuild scans use bounded key ranges and replica/snapshot reads only if their watermark consistency is proven.

### D. Snapshot and bulk artifacts — object storage plus PostgreSQL metadata

**Data:** multipart/chunk bodies, manifests, submitted hashes, validation reports, bounded error files and optional exported recovery artifacts.

**Read/write pattern:** large sequential multipart writes, retries by part/chunk, parallel validation reads and occasional resume/download. Metadata needs small transactional state changes and uniqueness.

**Placement:** bytes live in tenant-prefixed, platform-generated object keys. PostgreSQL stores operation state, ownership, expected manifest, part/chunk hashes, sizes/counts, validation/publish fences and artifact references. Presigned upload credentials are short-lived and scoped to exact keys/limits; completion still requires API authorization and server-side verification.

**Lifecycle:** incomplete uploads expire quickly after the resume window; failed validation artifacts retain long enough for remediation; successfully published inputs retain according to recovery/audit tier. Object lifecycle deletion is driven by an eligible metadata state and retention policy. Legal hold overrides expiry. Orphan reconciliation compares database manifests to object inventory without granting customers list access.

**Failure recovery:** multipart retries reuse operation/part identity and verify checksum. Missing/corrupt chunks block validation/publication. Loss of staging artifacts before publication leaves live state unchanged. Metadata restore plus object versioning/manifests supports recovery; mismatched restored states require reconciliation before resume.

## Canonical logical storage model

This is a logical relational model. Names describe platform concepts rather than customer tables; physical columns, types and partitions are deferred to schema design.

```mermaid
erDiagram
    TENANT ||--o{ SOURCE_REGISTRATION : owns
    TENANT ||--o{ ENTITY_HEAD : contains
    SOURCE_REGISTRATION ||--o{ DOMAIN_AUTHORITY : grants
    ENTITY_HEAD ||--o{ ENTITY_INCARNATION : versions
    ENTITY_INCARNATION ||--o{ DOMAIN_STATE : has
    ENTITY_INCARNATION ||--o{ ENTITY_REFERENCE : from
    ENTITY_INCARNATION ||--o{ ENTITY_REFERENCE : to
    SOURCE_REGISTRATION ||--o{ MUTATION_RECEIPT : receives
    MUTATION_RECEIPT ||--o| MUTATION_JOURNAL : records
    TENANT ||--o{ SNAPSHOT_OPERATION : runs
    SNAPSHOT_OPERATION ||--o{ SNAPSHOT_CHUNK : contains
    TENANT ||--o{ SCOPE_FENCE : protects
    ENTITY_HEAD ||--o{ PROJECTION_TARGET : requests
    PROJECTION_TARGET ||--o{ MATERIALIZATION : creates
    MATERIALIZATION ||--o{ INDEX_WORK : fans_out
    TENANT ||--o{ INDEX_GENERATION : serves
    INDEX_GENERATION ||--o{ INDEX_WORK : targets
```

### Ownership and configuration

| Relation | Key and purpose |
|---|---|
| `Tenant` | Opaque tenant ID, lifecycle, home write placement, service tier and quota-policy reference. |
| `SourceRegistration` | `(tenant, source_id)`; ordering mode, authority generation, allowed snapshot modes, credential principal and lifecycle. No customer secret body. |
| `DomainAuthority` | Tenant/source plus entity family/domain/scope; declares exactly which lifecycle/domain writes are authorized. |
| `ConnectorConfigurationReference` | Tenant/source and immutable configuration/mapping revision stored by the control plane; Core stores reference/hash, not native executable code or raw secrets. |

### Canonical identity and domains

| Relation | Key and purpose |
|---|---|
| `EntityHead` | `(tenant, entity_type, entity_id)`; current incarnation, lifecycle, head revision, retained deletion/recreation floor. Entity types are canonical item, group, offer, inventory, category and other registered platform types. |
| `EntityIncarnation` | Head plus opaque incarnation; creation/deletion revisions and state. Recreate allocates a new value. |
| `DomainState` | Incarnation plus canonical domain; normalized payload/hash, platform domain revision, owner source/authority generation and optional native source epoch/version. |
| `EntityReference` | From/to canonical identity and pinned incarnations, reference kind, owner domain and revision. Supports item-group, offer-item, offer-inventory and taxonomy edges without customer hierarchy assumptions. |
| `ReferenceReverseIndex` | Target identity/incarnation to referencing entities, maintained transactionally for fan-out and integrity. It is a derived operational index, not a second truth. |
| `ScopeFence` | Tenant/source/owned scope; current scope epoch and mutation revision used for snapshot/live-write serialization. |

Product/commercial/inventory/taxonomy/lifecycle are canonical domains, not table names copied from a customer. An item may have no group and zero or many offers. Inventory is an independent entity referenced by offers. Custom attributes remain typed registered canonical values.

### Receipts, journal and durable work

| Relation | Key and purpose |
|---|---|
| `MutationReceipt` | `(tenant, source, event_id)` unique; normalized request hash, status/outcome, resulting head/domain revisions/incarnation/fences, error and timestamps. |
| `MutationJournal` | Immutable journal sequence plus receipt; canonical envelope/payload reference, before/after hashes, actor, trace and integrity fields. |
| `OutboxWork` | Durable coalescible intent keyed by tenant/work type/entity or scope; required-through revision, availability, lease and completion watermark. |
| `SnapshotOperation` | Tenant/source/scope, captured fences/revisions, manifest, completeness, state, validation/publication result and immutable mapping/schema versions. |
| `SnapshotChunk` | Operation/ordinal unique; object reference, hash, bytes/records, validation status and bounded error artifact. |

### Projection and generation state

| Relation | Key and purpose |
|---|---|
| `ProjectionTarget` | Tenant/item current requested-through revision and work/coalescing state. |
| `Materialization` | Tenant/item/incarnation/projection revision; complete document payload/hash, dependency and bundle/schema/grouping revisions. |
| `IndexGeneration` | Tenant placement/generation, mapping/bundle hashes, fence epoch, build/catch-up/validation/active status and watermarks. |
| `IndexWork` | Materialization plus target generation; lease/attempt/result, external revision and visibility timestamp. |
| `DeadLetter` | Tenant/work/entity/revision/target, safe classified terminal error and remediation/requeue audit. |

## Transaction boundaries

1. **Single mutation:** one entity/domain/reference change, receipt/journal and projection outbox commit atomically. Related reference changes that enforce one canonical invariant join the same bounded transaction.
2. **Ordinary bulk:** each bounded record or small declared atomic group uses the single-mutation boundary. The operation summary is eventually derived from receipts; it is not one million rows in one transaction.
3. **Snapshot upload:** chunk metadata commits independently; staged bytes never mutate live canonical state.
4. **Snapshot publication:** one admitted tenant/source/scope transaction verifies captured fences and applies staged current-state changes/absence tombstones, receipts/journal, scope advancement and outbox work. Oversized scopes must be split before admission.
5. **Projection:** coherent materialization plus all target-generation index intents commit atomically after dependency comparison.
6. **Index completion:** conditionally records success only for the matching materialization/generation/fence. OpenSearch cannot participate in the database transaction; at-least-once retry closes the gap.

## Rejected alternatives

| Alternative | Why not selected first | Revisit condition |
|---|---|---|
| OpenSearch as truth | No transactional canonical domain/reference semantics; mapping/reindex failures and deletes make audit/rebuild unsafe; retrieval lifecycle differs from authoritative retention | Never for canonical truth; it remains retrieval projection |
| Kafka or another broker as sole log/truth | Broker retention/compaction and consumer state do not replace point-readable current state, relational invariants, receipts or atomic API acknowledgement | Use as optional outbox delivery acceleration when measured throughput/decoupling warrants it |
| MySQL/InnoDB | Can provide strong transactions and replication, but PostgreSQL better matches the selected architecture's relational/JSON, partial-index and operational query needs; using customer MySQL offers no platform advantage | Revisit only if organizational operations and measured workload show lower total risk with equivalent semantics |
| CockroachDB/Yugabyte or distributed SQL first | Horizontal distribution and regional survivability are attractive, but higher coordination latency and operational complexity are premature without measured single-region PostgreSQL limits or active-active requirement | Revisit when tenant scale, write-region/RTO or recovery evidence exceeds partitioned PostgreSQL placement |
| Cassandra/Dynamo-style key-value state | High write scale, but multi-entity bounded transactions, unique idempotency, references, snapshot fences and ad hoc operational investigation become application protocols | Revisit for a separately modeled append/read workload, not by weakening canonical invariants |
| Event sourcing only | Rebuilding current state by replay increases recovery time and schema-upcaster burden; current-state point reads and snapshot comparison remain necessary | Journal remains audit/replay complement; do not remove authoritative current state |
| One PostgreSQL database for all artifact bytes forever | Large uploads and long journal retention inflate backup, vacuum, storage and recovery cost | Current decision already moves immutable bulk/cold payloads to object storage |

## Cost and operational implications

PostgreSQL concentrates correctness and reduces the number of synchronous systems on the acceptance path. Its main costs are HA writer/standby capacity, provisioned I/O, WAL/archive volume, vacuum/index maintenance and operator skill. Object storage lowers bulk/history cost but adds lifecycle, manifest reconciliation, encryption/key and restore verification work. OpenSearch remains the dominant replicated retrieval/storage cost and must be sized independently.

The first production release should prefer a managed PostgreSQL and object service when residency, extension and recovery requirements permit; self-managed deployment needs equivalent failover, backup and observability evidence. Cost reports attribute database rows/bytes/I/O, object bytes/requests/egress and indexed root/nested bytes to tenant/service tier. Resource isolation cannot depend on billing accuracy.

## Remaining storage P0 gates

1. Freeze physical PostgreSQL DDL, data types, constraint/index inventory and migration strategy.
2. Measure mutation, hot-key, snapshot publication, projection scan and rebuild workloads under the two-million-item/100-tenant dataset and larger stress tier.
3. Freeze hot receipt/journal, archive, tombstone floor, materialization and artifact retention periods by service/compliance tier.
4. Select the managed/self-managed PostgreSQL and object-storage deployment, encryption/KMS, backup/PITR topology and numerical RPO/RTO.
5. Set evidence-based partition, connection, transaction/scope, document and tenant-move thresholds.
6. Execute backup restore, archive verification/replay, writer failover and placement migration drills.

PostgreSQL plus object storage is the selected first production architecture, subject to these qualification gates. This choice is platform-owned and independent of every customer database. No implementation is included.
