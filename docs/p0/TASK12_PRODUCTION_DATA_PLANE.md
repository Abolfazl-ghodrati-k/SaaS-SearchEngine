# Task 12 — Production Data Plane Architecture and Scaling Contract

**FROZEN FOR DESIGN — 2026-09-13.** This contract defines how accepted canonical data becomes durable searchable state and how that path scales and recovers. Task 07, Task 08, Task 10 and Task 11 remain frozen. This document selects no customer database, event bus or schema and starts no P1 implementation.

## 1. Decisions and invariants

The data plane uses both a transactional canonical projection store and an append-only canonical mutation journal. They are committed with durable work intent at ingestion acceptance. The current accepted canonical state is the authoritative operational source for rebuilding search; the journal, receipts and snapshot records provide audit, replay and forensic history within retention policy. An internal broker may accelerate work delivery, but it is never the only durable record.

```mermaid
flowchart LR
    S[Customer source] --> C[External connector]
    C --> A[Canonical ingestion API]
    A --> V[Validate, authorize, deduplicate]
    V --> T[(Transactional commit)]
    T --> H[(Canonical heads and domains)]
    T --> J[(Canonical mutation journal and receipts)]
    T --> O[(Durable work outbox)]
    O --> P[Projection workers]
    H --> P
    P --> D[(Revisioned search documents)]
    P --> W[(Indexer work)]
    W --> I[Indexer workers]
    I --> G[(OpenSearch generation)]
    G --> R[Search Runtime]
```

Mandatory invariants:

- acknowledgement follows one durable transaction containing accepted state, receipt/journal record and work intent;
- tenant, source authority, entity incarnation, domain revision and scope fence govern every mutation;
- customer-native payloads, offsets and transport semantics end at the connector;
- projection and index work is at-least-once, idempotent and conditionally committed by platform revision;
- no queue delivery order alone establishes correctness;
- OpenSearch can be lost and rebuilt without reading a customer database or event bus;
- a search document contains one coherent dependency set and never combines price and inventory across offers;
- only a fenced, validated generation can become searchable;
- accepted, projected, indexed and visible are distinct observable states.

## 2. Component responsibilities

| Component | Owns | Does not own |
|---|---|---|
| Connector | Customer credentials, source reads, native events/checkpoints, raw-to-canonical mapping, authoritative refresh and connector retry | Canonical truth, OpenSearch writes or Core-specific customer branches |
| Canonical API | Authentication, tenant/source authorization, schema validation, limits, idempotency and concurrency-mode enforcement | Long projection/index work or customer protocol decoding |
| Acceptance transaction | Canonical heads/domains/references, tombstone/version floors, receipts, journal entry, scope counters and outbox intent | Search ordering or engine refresh behavior |
| Snapshot service | Scoped manifests/chunks, validation, captured fences, atomic bounded publication and progress | Unlimited whole-catalog transactions or implicit deletion outside declared coverage |
| Work dispatcher | Reliably exposes committed outbox work to workers; may publish to a platform-owned broker | Correctness authority or customer events |
| Projection worker | Reads consistent canonical state, resolves references, builds full Task 08 documents, versions dependencies and emits index intent | Customer joins, native mapping or arbitrary partial document patches |
| Search-document store | Latest revisioned materialization and hashes/status needed for audit, retry and rebuild | Customer system of record |
| Indexer worker | Batches versioned full-document/tombstone writes to the assigned generation and records result | Canonical conflict resolution or generation activation |
| Generation controller | Creates mappings, leases/fences rebuilds, tracks coverage/catch-up, validates and switches serving manifests | Serving queries or bypassing acceptance checks |
| OpenSearch | Lexical retrieval projection, nested offer evaluation, sorting, grouping and aggregations | Authoritative canonical data or unbounded customer configuration |
| Search Runtime | Executes the frozen Task 11 query contract against the active compatible generation | Ingestion acceptance or index repair by query-time source access |
| Control plane | Tenant placement, immutable configuration bundles, source policy, quotas and generation intent | Per-request synchronous dependency or direct customer-source access |

## 3. Durable data plane

### 3.1 Authoritative state

The platform-owned transactional database persists the Task 07 logical relations: entity heads/incarnations, domain states and revisions, references, ownership/source registration, tombstone/version floors, dedup receipts, snapshot staging/publications, scope epochs/mutation counters, revisioned assembled documents, projection/index progress and durable work.

An immutable journal records the normalized accepted canonical mutation, actor/source, request hash, resulting revisions, timestamps and trace ID. It stores canonical facts or a content-addressed canonical payload reference, never requires a customer's original event format. Retention can tier old journal payloads to platform-owned object storage with integrity hashes and encryption. Current heads/domains plus compact floors are retained as required for correctness even when detailed history expires.

The journal supports audit, point-in-time investigation and bounded reprocessing into a disposable derived environment. Normal OpenSearch rebuild uses a consistent scan of current accepted canonical state because replaying historical operations is slower and may reproduce obsolete intermediate states. Journal replay must use a new fenced recovery namespace and verify resulting state hashes before any activation; it never mutates current state blindly.

### 3.2 Atomic acceptance

One database transaction:

1. locks or conditionally compares the tenant/entity/domain and scope records;
2. checks ownership, incarnation, idempotency, source version or platform CAS preconditions;
3. writes the new domain/head/reference state and retained floors;
4. writes the immutable receipt and journal entry;
5. advances scope mutation counters where applicable;
6. inserts coalescible projection work into the durable outbox;
7. commits before returning `accepted`.

The receipt is returned on an identical retry. Same event ID with different normalized content conflicts. Rejected or conflicted mutations write a bounded audit/receipt result but do not alter canonical state or enqueue projection work.

The transactional outbox is sufficient for correctness. A platform-owned queue or broker is an optional delivery accelerator populated from the outbox. Dispatcher offsets are disposable; it republishes unacknowledged committed rows. Work retention, partitioning and cleanup use durable completion watermarks, not broker retention alone.

### 3.3 Partitioning and availability

Canonical keys begin with tenant and entity identity. Physical partitioning may use tenant placement plus a stable key hash, while transactions that require atomicity remain within admitted bounded scopes. Large snapshot scopes are divided explicitly; cross-scope activation is not falsely presented as atomic.

The database topology requires synchronous durable replication within the selected failure boundary, tested backups, point-in-time recovery and restore drills. Exact engine/vendor and HA layout remain an implementation decision to benchmark. Database-agnostic means independent of customer databases, not that the platform avoids selecting its own transactional store.

## 4. Ingestion processing

### 4.1 Bulk and snapshot ingestion

For a million-record delivery, the connector creates a scoped snapshot or bulk operation and uploads bounded compressed chunks. Chunk limits cover byte size, record count, nested entities and validation cost. Every chunk carries operation ID, ordinal, content hash, schema/mapping revision and declared scope. Upload is resumable: the service reports received/valid/failed ordinals and their hashes.

Validation has two levels. Chunk validation checks authentication, schema, types, limits, IDs, ownership and deterministic hashes. Publication validation checks manifest completeness, cross-record references, duplicates, coverage, absence semantics, source-mode rules and captured scope fences. Invalid records produce bounded structured errors with a downloadable protected error artifact; they do not enter live state.

Atomicity is explicit:

- ordinary bulk mutation returns per-record accepted/rejected/conflicted results; successful records commit independently in bounded transactions;
- snapshot chunks are staging only; live state changes only on successful publish;
- snapshot publication is all-or-nothing within each admitted scope;
- a failed or incomplete snapshot preserves the prior live state and can resume or abort;
- absence tombstones apply only to a declared complete authoritative owned scope.

Connectors retry transport failures with the same operation/chunk/event IDs. Server receipts make retries idempotent. Checkpoints distinguish uploaded, validated, accepted, projected, indexed and visible counts. Backpressure returns retry timing and preserves already accepted durable work.

### 4.2 Incremental updates

Metadata, taxonomy, offer/commercial, inventory and lifecycle domains advance independently under registered ownership. Native-version sources compare their declared per-domain source version/epoch. Unversioned sources use expected platform revision plus connector refresh/reconciliation. Snapshot-only sources use publication fences. Receive time, queue order and random epochs never become source chronology.

Concurrent updates use optimistic comparison with short entity/domain transactions. A conflict returns current revision/fence; the connector refreshes or rebases. Item deletion creates a tombstone and suppresses dependents. Recreate uses a new incarnation and cannot inherit old references. Category, group or shared inventory changes enqueue bounded fan-out work through reverse references and resumable cursors.

Hot keys and large fan-out are isolated through per-tenant/entity admission, work coalescing and partitioned enumeration. Coalescing can replace several pending projection notifications with “build at least through revision N”; it cannot discard receipts or accepted state.

## 5. Projection model

Projection workers, not API handlers, own search-document construction. They read a consistent snapshot of current canonical domains and pinned references, apply the immutable tenant configuration bundle compatible with the target schema, and produce a complete Task 08 document or compact tombstone.

```mermaid
flowchart TD
    H[Canonical heads/domains] --> B[Projection builder]
    X[References and reverse references] --> B
    C[Immutable configuration bundle] --> B
    B --> Q{Dependencies unchanged?}
    Q -- no --> RETRY[Retry/coalesce at newer revision]
    Q -- yes --> M[(Revisioned materialization)]
    M --> IW[(Indexer work per live/rebuild generation)]
```

The materialization records tenant/item identity, incarnation, monotonically increasing platform `projection_revision`, content hash, configuration/schema/grouping revisions and the exact canonical dependency revisions. Before commit, the worker verifies dependencies have not changed. If they did, it retries or coalesces to the newer target. The materialization and index intents commit together.

Workers normally write full documents. This keeps assembly, retries, generation rebuilds and mapping evolution deterministic and prevents partial engine updates from combining incompatible domains. A future partial-index optimization requires proof that it produces the identical document/hash under concurrent dependencies; it does not change the contract.

Schema-compatible content changes target every serving/rollback/rebuild generation that still accepts the document schema. Schema-breaking configuration creates a new generation. Projection code supports a bounded compatibility window of explicitly versioned document builders; unsupported old versions cannot remain active indefinitely.

## 6. Indexing pipeline

Indexing is asynchronous. Accepted state is durable before projection or indexing, and receipts expose progress. Index work is partitioned by tenant/item identity for locality, but correctness relies on external platform projection revision rather than queue order.

```mermaid
flowchart LR
    O[(Durable index work)] --> D[Dispatcher]
    D --> Q[Platform queue optional]
    Q --> W1[Indexer worker]
    Q --> W2[Indexer worker]
    W1 --> B[Bounded bulk writer]
    W2 --> B
    B --> OS[(Target OpenSearch generation)]
    OS --> ACK[Conditional progress commit]
    ACK --> O
    B --> DLQ[Quarantine after classified terminal failure]
```

Worker count is autoscaled from durable lag, oldest-work age, accepted update rate, bulk latency, rejection rate and OpenSearch indexing/merge pressure. It is not fixed in architecture. Per-tenant fair queues and global budgets prevent one rebuild or hot tenant from consuming all workers.

Workers acquire leases, load the latest required materialization, and batch by target cluster/generation while bounding documents, bytes and latency. OpenSearch writes use deterministic document ID and external projection revision. A stale or duplicate write becomes a no-op/conflict classified as success only after verifying the winning revision is equal or newer for the same incarnation policy.

Retry classes:

- transient transport, node rejection and recoverable availability errors retry with exponential backoff, jitter, bounded attempts per delivery and no loss of durable work;
- mapping, validation, oversized document and invariant errors are terminal for that materialization and enter a tenant-isolated quarantine/dead-letter record;
- generation-fence or stale-version failures stop obsolete work and schedule the correct target rather than retry forever;
- authentication/configuration failures pause the affected target and alert operators.

Dead-letter records contain canonical IDs, revisions, target generation, safe error details, attempts and remediation state. Operators can fix configuration/data and requeue idempotently. Search visibility and rebuild completion remain blocked for required failed documents. Poison work cannot block unrelated partitions.

Backpressure flows from OpenSearch to bulk concurrency, worker admission, projection dispatch and ultimately tenant ingestion rate. Already accepted work stays durable. A platform may accept within a bounded lag budget or return explicit overload before acceptance; it never acknowledges data it cannot retain.

## 7. OpenSearch interaction and scaling

API pods and OpenSearch scale independently at the deployment layer, but their capacities are coupled operationally. Adding API pods increases possible engine concurrency, connections and shard fan-out; it does not create OpenSearch CPU, heap, disk bandwidth or cache capacity. Both tiers require measured limits and coordinated admission.

### 7.1 Roles and topology

Production clusters use an odd quorum of dedicated cluster-manager-eligible nodes across failure domains. Data nodes hold search/index shards and are sized by measured storage, heap, CPU, I/O, query and merge load. Dedicated coordinating nodes are optional when measured coordination, aggregation or client fan-in justifies them; API pods may otherwise connect through a balanced list of eligible endpoints. Ingest nodes are unnecessary unless platform-owned pipelines use engine processors; canonical projection stays outside OpenSearch.

Replicas provide search/read availability and recovery capacity. Production serving generations normally require at least one replica across failure domains; the exact replica count follows availability and recovery objectives. Replica recovery consumes network/disk/CPU and must be included in qualification. Snapshots to platform-owned object storage protect index recovery but do not replace the canonical database.

Shard strategy is measured per placement/generation. Inputs include two-million-plus root items, nested-document multiplier, shard byte size, query fan-out, indexing concurrency, relocation/recovery time and tenant routing. Avoid both oversized recovery units and excessive tiny shards. Primary-shard count cannot be copied from Task 09's one-shard spike or fixed universally.

### 7.2 Placement hierarchy

| Tier | Typical use | Isolation |
|---|---|---|
| Shared generation/cluster | Many small compatible tenants | Mandatory tenant filter and routing, quotas, per-tenant admission, shared shard budgets and monitored noisy-neighbor limits |
| Dedicated generation in shared cluster | Large tenant needing shard/layout independence | Same Core/compiler, separate index/generation, tenant-specific shard/routing budget |
| Dedicated cluster/placement pool | Regulatory, extreme scale, geographic or isolation requirement | Same public and canonical contracts; control-plane placement changes endpoints/credentials, never Core customer logic |

Placement can migrate through the standard rebuild/switch lifecycle. Customer identity never selects hard-coded clusters. The serving manifest resolves tenant and environment to a compatible placement, generation and connection policy.

### 7.3 Connection and workload controls

Search API and indexer pools are separate, bounded and observable. Limits cover connections, pending acquisitions, in-flight requests, bulk concurrency and per-node targets. Requests have end-to-end deadlines and engine timeouts. Load balancing avoids a single endpoint dependency and refreshes cluster endpoints safely.

Search and indexing compete for data-node resources. Admission controllers incorporate search latency margin, search/write thread-pool queue/rejections, JVM pressure, indexing latency, merge backlog, disk watermarks and recovery activity. Rebuild traffic has the lowest priority and pauses before foreground freshness/search SLOs fail.

## 8. Multi-tenant resource isolation

Every resource is attributed to tenant and workload class. Enforce token-bucket rates plus concurrency and queued-work ceilings for search, mutation, snapshot upload, projection fan-out, indexing and rebuild. Quotas include canonical storage, journal retention, indexed bytes, root/nested documents, offers/item, custom fields, active cursors, snapshots, rebuilds and analytics retention.

Weighted fair scheduling prevents a high-volume tenant from monopolizing workers. Reserved platform capacity protects control and recovery traffic. Per-tenant lag and error budgets trigger throttling or placement review. Queries receive a compiled cost score based on clauses, facets, page size and expected shard fan-out; expensive requests consume more budget.

Routing reduces shard fan-out for shared tenants where distribution permits, but routing is not isolation. Cross-tenant authorization is enforced before engine access and in every query. Circuit breakers, heap/disk watermarks and cluster limits remain global last defenses. A tenant that repeatedly exceeds shared-tier envelopes moves to dedicated generation/cluster through configuration and rebuild, without a Core branch.

## 9. Zero-downtime rebuild and schema evolution

```mermaid
stateDiagram-v2
    [*] --> Planned
    Planned --> Building: allocate fenced generation
    Building --> CatchingUp: baseline scan complete
    CatchingUp --> Validating: change-log watermark reached
    Validating --> Ready: mapping/content/query checks pass
    Ready --> Active: atomic serving-manifest switch
    Active --> Retained: newer generation activated
    Retained --> Retired: cursor/rollback window elapsed
    Building --> Failed
    CatchingUp --> Failed
    Validating --> Failed
    Failed --> Retired
```

1. The controller creates a generation record with unique ID, schema/configuration hashes, target placement, owner lease epoch and baseline watermark.
2. It creates the physical index with explicit mapping/settings and no public alias access.
3. Rebuild workers scan a consistent partitioned view of current canonical state at the watermark and write full documents/tombstones with external projection revisions.
4. Incremental accepted changes after the watermark are dual-targeted through durable generation-specific work or replayed from canonical work/journal watermarks. No source connector replay is required.
5. Workers checkpoint partitions and resume after failure. Lease/fence tokens prevent an old controller or worker from advancing readiness or publishing.
6. Catch-up completes only when every partition reaches the activation watermark, all required work is terminal-success, quarantines are empty or explicitly waived under policy, and counts/hashes reconcile.
7. Validation runs mapping/analyzer checks, sample parity, all correctness gates, tenant isolation, same-offer tests, totals/facets and representative performance checks.
8. The control plane atomically switches the serving manifest from old to new generation. New requests pin the new generation; existing PIT/cursors remain on the retained old generation until bounded expiry.
9. The old generation stays read-only for rollback and cursor drain. Rollback is another fenced manifest switch after compatibility and health checks.
10. Retirement waits for cursor/rollback retention, no active references, successful snapshot policy and explicit controller action; deletion is never performed by a stale worker.

During rebuild, normal projection/indexing continues to the active generation and to every registered build target. Rebuild concurrency is throttled below foreground work. Configuration rollout that changes only query behavior can switch its bundle if compatible with the active generation. A generation-breaking configuration remains scheduled until its target generation validates; it cannot partially activate during indexing.

A corrupted generation is removed from eligibility. If inactive, fail its rebuild and restart from canonical state. If active, stop routing new requests to it, switch to a verified retained generation when compatible, or declare service unavailable/degraded according to the endpoint policy while rebuilding. Never repair authoritative canonical state from corrupted OpenSearch documents.

## 10. Failure and recovery model

| Failure | Detection | Recovery | Consistency and user-visible behavior |
|---|---|---|---|
| API pod failure | Health/readiness, load-balancer reset, missing heartbeat | Remove pod; clients retry within deadline and policy against another stateless pod | No accepted mutation is lost after durable acknowledgement. An interrupted pre-commit request may be retried with the same event ID. Search may return explicit transient failure. |
| Indexer worker failure | Lease expiry, missing heartbeat, work age | Another worker reclaims durable work and writes idempotently | Duplicate writes are harmless; external revision blocks stale overwrite. Visibility lag increases and is reported. |
| Projection worker failure | Lease expiry, stalled partition/oldest work age | Reclaim/coalesce and rebuild from authoritative state | No partial materialization commit. Existing searchable document remains until newer full document/tombstone succeeds. |
| OpenSearch data-node failure | Cluster health, shard unavailable, node/transport metrics | Replica promotion/reallocation; replace node; throttle rebuild/indexing | Search succeeds only under required-shard policy; otherwise explicit unavailable/partial error. Canonical acceptance may continue only within lag/storage budgets. |
| Replica recovery | Recovery state, bandwidth/disk/CPU and latency alerts | Priority/throttle coordination; restore redundancy before elective rebuild | Availability may be reduced; no false healthy declaration. Search/index SLOs measured during recovery. |
| Network partition: API↔OpenSearch | Timeouts, connection-pool failures, endpoint health | Circuit break, bounded retry if safe, remove endpoint | No unbounded query retry. Search returns transient failure; canonical ingestion acceptance is independent. |
| Network partition: worker↔database/engine | Lease/transaction failure, timeout | Abort uncommitted transaction; reclaim work; idempotent rewrite | At-least-once work, no acknowledged projection progress without durable commit. Lag is visible. |
| Partial bulk ingestion failure | Per-record receipt, chunk/manifest status | Retry failed records with stable IDs or correct and resubmit; snapshots stay staged | Successful ordinary records remain accepted; snapshot live state is unchanged until valid publication. |
| Poison projection/index document | Classified terminal error, repeated deterministic failure | Quarantine per tenant/entity/revision; repair config/data and requeue | Does not block unrelated partitions. Required visibility/rebuild completion remains blocked and status identifies failure. |
| Corrupted active generation | Validation drift, checksum/count/parity or query errors | Fence it; switch to verified retained generation or rebuild from canonical state | Never use engine contents to overwrite truth. Search is explicit degraded/unavailable if no compatible retained generation exists. |
| Configuration rollout during indexing | Bundle/generation compatibility check and revision metrics | Query-only bundle switches atomically; breaking bundle waits for its generation; obsolete jobs fenced | A response uses one bundle/generation pair. No mixed mapping or ranking behavior. |
| Canonical database leader/failure | Database health, replication lag, transaction failures | Automated failover within RPO/RTO; restore/PITR if needed; outbox resumes | No success before durable commit. Search can continue on last indexed state with freshness warning/policy; ingestion fails closed when durability is unavailable. |
| Internal broker loss | Dispatcher/broker lag and health | Recreate delivery from transactional outbox | No accepted work loss; lag rises. Broker offsets are not truth. |
| Object-storage snapshot failure | Snapshot verification/restore checks | Retry, use another verified backup, rebuild OpenSearch from canonical DB | Does not corrupt live canonical state; recovery objective may be missed and alerts remain active. |

Recovery objectives must be frozen per service tier: canonical RPO/RTO, maximum accepted-to-visible lag, search availability, rebuild deadline and replica-restoration deadline. Until measured and approved, this document makes no numerical production guarantee.

## 11. Horizontal scaling model

| Tier | Scale unit | Partitioning / coordination | Primary bottlenecks to measure |
|---|---|---|---|
| Canonical API | Stateless pod | Tenant-aware admission; transactions routed by canonical keys | DB connection/lock/commit capacity, payload validation CPU, network |
| Snapshot service | Stateless upload/validation workers | Operation/chunk ordinal and bounded scope | Object/DB I/O, validation CPU, manifest/reference checks |
| Dispatcher | Partitioned consumers | Outbox range/tenant partitions with leases | DB scan/cleanup, broker publish, hot tenants |
| Projection | Worker replicas | Tenant/item partitions and resumable fan-out cursors | Canonical reads, hot dependencies, document CPU/memory, work lag |
| Indexer | Worker replicas per placement | Tenant/item ordering locality; bulk by target generation | OpenSearch write/merge/refresh, bulk bytes, rejection/backoff |
| Search API | Stateless pod | Any pod; bundle/generation resolved from shared state | CPU, connection acquisition, OpenSearch query/facet/shard capacity |
| OpenSearch | Nodes/shards/replicas/clusters | Control-plane placement and generation manifests | Heap/GC, CPU, disk I/O/watermarks, shard fan-out, coordination/recovery |

Scale-out uses explicit capacity envelopes and preserves per-tenant ordering rules through revisions rather than sticky pods. Database partitions, queue partitions, workers, API pods and OpenSearch nodes can scale separately. Every scaling test holds other tiers observable; throughput is attributed to the saturated dependency rather than assumed linear.

Capacity planning uses Little's Law for expected concurrency only after measuring service time and arrival shape. Queue lag and oldest age matter more than consumer count alone. Rebuild capacity is reserved and throttled so a required recovery can meet its objective without permanently violating foreground SLOs.

## 12. Operational qualification plan

The minimum dataset is Task 11's **at least 2,000,000 root items**, with recorded total nested Lucene documents and bytes. It includes at least 100 tenants with overlapping raw IDs, many small shared tenants, one or more large dedicated tenants, optional groups, multi-offer tails, shared inventory references, typed attributes, category ancestry, tombstones and realistic text/cardinality/skew. Dataset seeds and generators are reproducible.

### 12.1 Workloads

- initial canonical bulk acceptance and full snapshot publication, including a one-million-record operation;
- steady and burst incremental item, taxonomy, offer, price and inventory updates with hot-key/fan-out skew;
- duplicate, stale, out-of-order and conflicting updates under every registered ordering mode;
- projection and indexing catch-up from empty, normal steady state and accumulated backlog;
- full zero-downtime rebuild with concurrent updates and searches;
- query-only and generation-breaking configuration rollout/rollback during ingestion;
- mixed search plus ingestion at Task 11's 50-QPS single-pod profiles, 100/250/500 system levels and separately measured ten-pod ≥500 QPS;
- tenant noisy-neighbor, quota/fairness and shared-to-dedicated placement migration;
- controlled API/worker/database/OpenSearch node failure, network partition, replica recovery, shard relocation, disk watermark and corrupted-generation drills;
- sustained soak and backup/restore/PITR plus complete OpenSearch rebuild from canonical state.

### 12.2 Measurements

Record accepted/rejected/conflicted mutations per second, bytes/records per batch, snapshot validate/publish duration, projection throughput, indexing throughput, oldest/percentile projection and indexing lag, accepted-to-visible P50/P95/P99, outbox/queue depth and age, retry/DLQ rate, rebuild baseline/catch-up/validation/total time, recovery/failover time and RPO evidence.

For shared dependencies record canonical DB CPU/RAM/I/O/locks/connections/replication/WAL, broker publish/delivery/lag when used, object storage throughput/errors, worker CPU/RAM/GC/leases, network bandwidth and connection pools. For OpenSearch and API retain all Task 09/11 metrics: query latency/errors, CPU/RAM/heap/GC, thread pools/rejections, shards/segments/cache/merges/refresh, disk/watermarks, recovery/relocation, API runtime/in-flight/admission and per-tenant fairness.

### 12.3 Gates

Correctness gates are zero tenant leaks; zero acknowledged mutation loss; deterministic duplicate receipts; stale/out-of-order rejection per mode; no cross-offer price/stock match; no obsolete generation activation; full reconciliation of root/tombstone counts and required document hashes after rebuild; and one bundle/generation pair per response.

Performance gates require declared service-tier ingestion/indexing/rebuild/recovery SLOs plus Task 11 query SLOs. Exact numeric ingestion, visibility, rebuild and recovery objectives remain a P0 decision and must be frozen before a PASS. A test that omits fixed resource limits, raw results, topology, dataset distribution, concurrent workload or failure state cannot qualify production.

## 13. Remaining P0 risks before implementation

1. Select the platform transactional database, HA/partitioning approach, journal payload retention and object-storage backup policy through an ADR and executable spike.
2. Freeze physical schemas and transaction boundaries corresponding to Task 07, including journal, receipts, snapshots, outbox, leases, projection materialization and generation progress.
3. Freeze concrete canonical bulk/snapshot/receipt APIs, limits, error taxonomy and resumable upload protocol.
4. Choose whether the first deployment uses database-outbox polling alone or a platform-owned broker, and qualify delivery/cleanup/failover behavior.
5. Freeze service-tier numerical ingestion throughput, accepted-to-visible lag, rebuild deadline, canonical RPO/RTO and replica-restoration objectives.
6. Benchmark shard/replica/node roles and shared/dedicated placement on the two-million-plus dataset; no current three-node or shard count is approved.
7. Define secret management, encryption, audit retention, data residency, backup/restore access and tenant deletion/export policy.
8. Produce executable failure, reconciliation, rebuild, configuration-race and 100-tenant isolation tests with raw operational evidence.
9. Resolve remaining Task 05 compatibility and unqualified primary-operation contracts before migration claims.

## 14. Acceptance answer

At the frozen architecture boundary, **yes**: 100 tenants with different databases, APIs, files or event systems can ingest, project, index, rebuild and move between shared or dedicated placement without modifying Search Core. Their differences are expressed through tenant/source registration, immutable configuration, canonical mappings and external connectors. Durable canonical state, versioned projections, generic workers and fenced generations are common to every tenant.

This is a design acceptance result. The physical data-store choice, numerical operational SLOs and two-million-item/100-tenant distributed qualification remain P0 gates. No P1 implementation has started.
