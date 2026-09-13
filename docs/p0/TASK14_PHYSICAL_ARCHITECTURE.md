# Task 14 — Physical Architecture, Tenant Placement and Production Qualification

**Complete as a P0 design deliverable — 2026-09-13. Production qualification NOT EXECUTED.** No implementation, DDL, Kubernetes manifests or provisioning is included. Tasks 05–13 remain frozen; no concrete physical constraint invalidating them was found.

This document provides the physical architecture, tenant placement strategy, Kubernetes model, database/search topology, scaling model, observability requirements, qualification plan and remaining P1 risks. It refines [Task 13 storage](TASK13_STORAGE_ARCHITECTURE.md), [canonical API](TASK13_CANONICAL_API.md), [Task 12 data plane](TASK12_PRODUCTION_DATA_PLANE.md), [Task 11 runtime](TASK11_SEARCH_RUNTIME.md) and [Task 10 control plane](TASK10_SAAS_CONTROL_PLANE.md). Replica counts below express failure topology, not throughput guarantees. Hardware sizes and final SLOs require measurements.

## 1. Physical deployment decision

Use regional deployment cells, each spanning three failure zones, with one authoritative home write region per tenant. Kubernetes hosts APIs, isolated connector runtimes and durable-work consumers. Managed PostgreSQL and object storage use private endpoints outside Kubernetes. Prefer managed OpenSearch if it supports the frozen mapping/analyzers, external versioning, PIT, security, snapshots and allocation controls; otherwise use an operator-managed multi-node deployment on a dedicated Kubernetes node pool. Provider and version capability verification is a deployment gate. Managed services reduce operational responsibility; self-hosting requires equivalent failover, upgrade and restore drills with a named owner.

```mermaid
flowchart TB
  SRC[Customer sources] --> CON[Isolated connectors]
  CON --> ING[Authenticated ingress]
  CLIENT[Search clients] --> ING
  subgraph K8S[Regional Kubernetes across three zones]
    ING --> CA[Canonical API replicas]
    ING --> SA[Search API replicas]
    CP[Control Plane API replicas] --> DIST[Versioned bundle and placement distribution]
    DIST --> CA
    DIST --> SA
    PW[Projection workers]
    IW[Indexing workers]
    SW[Snapshot processors]
    RW[Reconciliation and generation controllers]
  end
  CA --> PG[(Canonical PostgreSQL HA)]
  CP --> CPG[(Control metadata PostgreSQL HA)]
  PG --> PW
  PW --> PG
  PG --> IW
  SW --> PG
  RW --> PG
  CA --> OBJ[(Private object storage)]
  OBJ --> SW
  IW --> OS[(Multi-node OpenSearch)]
  SA --> OS
  PG --> BACKUP[(Separate backup security domain)]
```

Canonical acceptance commits state, receipt/journal and outbox atomically. Projection commits coherent materialization and index intents; indexing records revision-matched progress. PostgreSQL durable intents connect workers, not an in-memory handoff. A broker is optional delivery acceleration only. Search does not synchronously read customer databases or canonical PostgreSQL. Control metadata has a separate database/pool; it may initially share an HA service with canonical storage, with that shared capacity/failure boundary recorded. Cross-database publication uses durable intents and reconciliation, never an assumed distributed transaction.

Separate public ingress, application, data and backup networks. Require TLS, workload identities, secret-manager references, rotation, default-deny network policies and restricted RBAC. Runtime pods are non-root; migration/backup identities are separate. Connector egress is restricted to registered sources and canonical APIs; connectors receive no direct platform storage access. Namespaces are operational boundaries, not sufficient protection against a compromised shared service. Region-wide recovery is active/passive with fencing, not active-active writes.

## 2. Tenant placement strategy

Classify tenants by canonical bytes, nested-document count, query cost, mutation/fan-out rate and recovery footprint, not source database technology or customer label.

| Model | Benefit and typical use | Limits and requirements | Escalation trigger |
|---|---|---|---|
| Shared storage | Small tenants amortize HA, backups and idle capacity across one PostgreSQL service and compatible shared search generations | Tenant-qualified keys, RLS, object authorization and budgets; CPU/WAL/cache/disk/recovery remain shared | Repeated fairness breach or inability to retain recovery headroom under admitted load |
| Tenant-bucket partitions | Task 13 initial high-volume layout; medium tenants retain shared economics with bounded scans/maintenance and movable units | Partitions do not add write servers or security; hot tenants still affect a writer | Maintenance, scan or retention evidence requires different granularity; bucket exceeds cluster envelope |
| Dedicated database/index | Large tenants get logical separation and separately tunable indexes | Database on same server and index on same nodes still share resources/failure; dedicated allocation/HA service needed for hard resource boundaries | Incompatible profile, sustained dominance, contractual isolation or tenant-specific restore objective |
| Dedicated cell/storage | Enterprise tenant gets PostgreSQL HA service, object bucket/key and independent OpenSearch cluster; separate account/Kubernetes when required | Highest fixed replica, backup, on-call and idle costs; authorization and qualification still apply | Security/residency requirement or measured inability to meet shared-tier envelope |

Small tenants do not get individual databases/shards by default. Medium tenants may need only dedicated indexes. Database, object and search placement can move independently. Dedicated tiers retain tenant identity in all keys; no customer-specific Core branches are introduced.

### Placement authority and isolation

A versioned control-plane manifest maps tenant to home region, stable logical bucket, canonical endpoint reference, object namespace/key policy, engine cluster/generation, bundle revision, placement epoch and lifecycle. Secrets are references. APIs derive tenant from authenticated identity, reject client-supplied physical routing and pass opaque placement handles to storage adapters. Core query/projection semantics remain unchanged.

Canonical acceptance verifies a durable local placement fence inside its transaction. Old placement rejects writes after fencing even when routers are stale. Search pins one compatible bundle/generation/placement snapshot. Caches and signed cursors carry tenant and semantic versions. Cached configuration follows Task 10 validity/revocation rules; incompatible or unknown placement fails closed. Never query both placements and merge results as a migration shortcut.

Use RLS for tenant-facing PostgreSQL paths with authenticated transaction-local tenant context, tested under pool reuse. Runtime roles must not own tables or have BYPASSRLS; apply FORCE RLS where appropriate. Tenant-qualified unique/foreign keys prevent cross-tenant references; redact constraint errors. Cross-tenant scheduling gets a narrow privileged metadata interface; payload processing uses tenant scope. RLS protects against missing predicates, not arbitrary compromise of a trusted shared service. Owner/superuser bypass and integrity-check exceptions are documented in [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html).

### Partitioning and movement

Task 13 already selects tenant-bucket partitioning for high-volume canonical/materialization tables; this task preserves it. Hot journal bodies use time partitions. Keep stable logical bucket mapping separate from cluster assignment. Partition count and optional entity/time subpartitions require measurements. Partitioned unique constraints must include partition keys, so physical DDL must prove logical entity/receipt uniqueness, for example with bucket-qualified keys and one authoritative bucket per tenant. Keep receipt idempotency independent of journal time expiry. See [PostgreSQL partition constraints](https://www.postgresql.org/docs/current/ddl-partitioning.html).

If an existing unpartitioned layout must migrate, use a shadow partitioned layout, consistent copy, complete change capture, validation and fenced cutover. Avoid unbounded blocking table rewrites. Measure pruning, planning/catalog overhead, index cost, vacuum and partition attach/detach lock time. Moving buckets to another HA cluster scales writers; adding partitions within one cluster does not.

Tenant/bucket movement is a durable, restartable operation:

1. **Prepare:** validate destination capacity/security/residency; persist migration ID, endpoints/epochs and retention pins. Destination is not client-writable.
2. **Copy:** capture a consistent state snapshot and change watermark. Transfer heads, domains, references, receipts, floors, scope/workflow/projection metadata and required object versions. Use qualified complete database change capture or equivalent replication; mutation journal alone misses workflow/lease transitions. Bound capture/WAL retention.
3. **Catch up:** apply changes idempotently; compare counts/hashes by tenant/entity range. Finish or fence/resume snapshots from their manifests. Rebuild candidate search if its placement changes.
4. **Fence and drain:** pause tenant acceptance with retryable responses, fence old writer/workers, stop claims and settle transactions. Record final watermark and reconcile work. Leases alone do not prevent stale engine writes; generation and revision checks remain mandatory.
5. **Validate and publish:** destination matches final watermark, receipts, floors, references and workflows. Activate new destination fence, then compare-and-swap the authoritative manifest. Source remains fenced if publication fails. Mismatched routers fail/retry rather than acknowledge two writers. Exercise crashes between each transition.
6. **Observe and retire:** resume writes and verify visibility/fairness. Retain source read-only through rollback/audit windows. Before destination writes, rollback may restore source with a fresh epoch. After new writes, rollback requires reverse catch-up and another fenced move; pointer reversal would lose truth. Delete source copies only after verification and retention release.

A bounded tenant write pause is intentional; zero-downtime canonical moves are not promised. Search-only moves rebuild/catch up/validate then publish the new generation without moving truth. Old PITs stay on their original cluster/generation until bounded expiry or return explicit cursor unavailability. Shared-index cleanup is tenant-scoped and must not delete neighbors' generations.

## 3. Kubernetes deployment model

Separate namespaces for serving, ingestion/workers, control plane, connectors and observability. Reserve serving capacity in separate node pools from snapshot/rebuild jobs. Spread replicas across zones and nodes; enforce quotas, priorities, temporary-disk limits and restricted service accounts. Managed control-plane HA and node replacement must qualify.

| Workload | Availability strategy | CPU/memory requests and limits | Scaling and shutdown |
|---|---|---|---|
| Search API Deployment | Three replicas across zones; exactly one for per-pod test | Freeze bounded CPU request/limit and memory request/limit before run; include compiler, serialization, caches, pools and in-flight buffers | HPA on CPU plus admitted QPS/in-flight pressure, capped by engine budget; stop admission, drain bounded requests, cancel calls/close pools |
| Canonical API Deployment | Three replicas across zones | Bound validation/hash CPU, body memory, DB pool and transaction concurrency; stream uploads | HPA limited by writer capacity; finish/abort transactions safely and resolve uncertain commits through receipts |
| Control Plane API Deployment | Three replicas across zones | Bound bundle validation/compilation, publication concurrency and caches | CPU/admission HPA; durable publication intents resume after pod loss |
| Projection workers | At least two consumers across nodes | Bound dependencies/items/bytes and DB connections per process | Oldest pending age and measured service time; stop claims, conditional completion or lease expiry |
| Indexing workers | At least two consumers across nodes | Bound bulk documents/bytes, HTTP concurrency and retry buffers | Index-work age with engine pressure feedback; retry per-item failures idempotently |
| Reconciliation/generation controllers | Two candidates with per-job/scope leader leases | Bounded scans and separate maintenance pool | Partition by tenant/range; durable checkpoints and epochs fence stale publication |
| Snapshot processors | At least two consumers; bounded jobs for admitted operations | Stream chunks with validation buffers and temporary storage quotas; bound publication scope | Chunk backlog within DB/object budgets; resume verified chunks and recheck fences |

No numeric hardware request is justified by current evidence. Before execution, SRE records explicit mCPU/GiB requests and limits for every workload. Derive a candidate Search API CPU budget from measured core-seconds/request at 50 QPS plus declared headroom; memory from runtime baseline, bounded caches and maximum concurrent buffers plus measured margin. Observe throttling/OOM and vary one bound per experiment. Other workloads use the same method at their declared admission envelope. An unconstrained or dynamically resized pod cannot satisfy fixed-resource qualification.

Readiness verifies local initialization, usable compatible configuration and capacity to accept work. Startup checks validate engine mappings; tenant-specific invalid bundles should not remove service for healthy tenants. Surface dependency outages as degraded/explicit errors without liveness restart cascades. Liveness checks process progress; startup probes allow initialization. Grace periods exceed bounded drain plus ingress propagation. PDBs preserve availability during voluntary eviction; set rollout surge/maxUnavailable separately. PDBs do not prevent involuntary failures or control Deployment rolling upgrades ([Kubernetes disruptions](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)).

HPA minimums preserve HA outside isolated tests. Maximums account for DB/engine connections and failover budgets; scale-down stabilization avoids oscillation. Reserve zone/node headroom: pending pods do not add throughput. CPU/custom workload scaling is supported by [Kubernetes HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/); the chosen metrics adapter needs qualification.

Claim work using short skip-locked/conditional lease transactions, process outside the transaction, and renew/complete conditionally on tenant, revision, generation, epoch and expiry. Expired work retries with backoff/jitter. Poison records enter tenant-scoped quarantine and block affected completeness. Weighted tenant scheduling reserves interactive update capacity while allowing bounded bulk/rebuild progress. Coalescing preserves required-through revisions and deletion/incarnation floors; it must not falsely report visibility.

## 4. PostgreSQL production architecture

Each canonical placement uses one primary, a synchronous standby in another zone and a further failover candidate in the third zone. Accepted commits wait for durable synchronous WAL acknowledgement. Fence the old primary and promote only an eligible sufficiently caught-up candidate; do not promote an asynchronous lagging copy while claiming no loss. If synchronous durability is unavailable, stop acknowledging writes rather than silently downgrade. This is a local durability objective, not a proven regional RPO. PostgreSQL streaming defaults to asynchronous, so verify acknowledgement settings explicitly ([standby documentation](https://www.postgresql.org/docs/current/warm-standby.html)).

Use managed writer discovery with bounded reconnect/backoff. Interrupted commit means unknown outcome: retry the same event identity and inspect the receipt. Conflict decisions and snapshot fences read the primary. Optional replicas serve only watermark-consistent rebuild/export reads; lag/replay conflict can restart a scan. Read replicas do not scale writes or replace backups.

Separate transaction pools for canonical API, workers, control metadata and operations. Sum maximum replicas times per-pod connection caps, jobs, rollout surge and administrative/failover reserve below the qualified backend budget. Transaction pooling needs transaction-local tenant context and verified driver/prepared-statement behavior. Bound pool wait, statement, lock and idle-transaction timeouts. Search does not open a canonical DB connection per request.

Encrypt base backups and continuous WAL archives in a separate backup security domain. Schedule base backups from measured restore duration and replay volume. Monitor archive age/failure, slot retention and disk growth; retain complete chains for every promised PITR window. Restore sampled timestamps in drills. Moves cannot retain WAL indefinitely. Regional DR uses asynchronous copies plus independent backups; effective RPO includes object and configuration coverage. PITR needs both base backup and subsequent WAL ([PostgreSQL recovery](https://www.postgresql.org/docs/current/continuous-archiving.html)).

| Sizing input | Measurement and decision |
|---|---|
| Write throughput | Mutations/s, transaction duration, commit/fsync latency, WAL bytes/mutation, reference fan-out and projection amplification; identify CPU/IO/lock bottleneck before resizing |
| Storage | Row/payload/index bytes, receipt/journal retention, materialization generations, bloat, migration copies and restore reserve |
| Working set | Buffer/cache behavior, RSS, temp spills, hot keys and active-query memory across sessions |
| Hot tenant | Scope/entity lock waits, pool occupancy, WAL share and fan-out; quota, smaller admitted scopes, then tenant movement |
| Index strategy | Tenant/logical keys, reverse references, scope/revision ranges, partial pending-work indexes; justify each index against write/WAL cost, avoid blanket payload indexing |
| Maintenance | Vacuum/dead tuples, XID age, analyze freshness, bloat, partition lifecycle and backup overlap; reserve I/O and track replication impact |
| Recovery | Promotion, restore bytes/s, replay and catch-up under traffic; recovery limits may require separation before CPU saturation |

Use expand/backfill/validate/switch/contract schema evolution with bounded batches, lock timeouts and old/new worker compatibility. Qualify online index operations and partition locks. Separate DDL identity; drop only after rollback, worker and retention references expire. Keep tenant atomic invariants on one writer. Vertical scaling buys headroom, partitioning improves maintenance/pruning, and moving tenants/buckets to independent clusters adds write capacity. No cross-shard atomic canonical scope is assumed.

## 5. Object storage architecture

Use managed regional object storage with private access, TLS, KMS encryption and versioning where recovery requires it. Verify multipart, checksum, version and lifecycle behavior for the chosen S3-compatible provider.

| Bucket class | Layout/content | Lifecycle |
|---|---|---|
| Staging | Environment/region/cell bucket with opaque tenant/operation/chunk keys for bulk and snapshot uploads | Abort multipart after promised resume window; remove expired/failed artifacts only after metadata eligibility |
| Artifacts | Tenant-scoped validated snapshots, exports and reports | Retain for recovery/audit/remediation windows; legal hold overrides deletion |
| Journal archive | Immutable tenant/closed-range segments with count/hash manifests | Tier verified segments; remove hot payload only after archive validation; retain online receipts/floors independently |
| Backups | Separate account/project or equivalent security domain, placement/base/WAL and optional engine snapshots | Separate keys/admin identities, recoverable chains and immutability where required; shared DB backups are never tenant-downloadable |

Prefixes alone do not authorize access. API and workload policies constrain exact tenant objects; presigned access is short-lived and exact-key/operation-scoped, with server-side size/checksum/ownership verification. Customers cannot list shared buckets. Dedicated buckets/keys are placement policy. Keys cannot be deleted before hold/backup expiry.

Required retention fields remain explicit policy inputs: upload resume, failed report, published inputs, hot journal, idempotency, cold archive, PITR, generation/cursor rollback and legal hold. Lifecycle deletion requires released metadata references and all applicable windows. Inventory reconciliation detects missing versions and orphans without unbounded list jobs.

Cross-region replication obeys residency and exposes lag. Restore DB/config manifests then verify referenced object versions/hashes before resuming snapshot publication. Orphans can wait; missing required payloads block recovery. Current canonical state must rebuild search without archived journal, but missing authoritative external payloads are a truth-recovery failure. Tenant restore from a shared physical backup uses an isolated recovery database and fenced tenant transfer; never rewind neighbors.

## 6. OpenSearch physical topology

Qualify three dedicated cluster-manager nodes across three zones, data capacity distributed across zones and at least one replica per serving primary. Zone allocation awareness separates copies. One replica is the initial single-failure candidate, not a capacity or multi-failure promise. Select data-node count/resources and additional replicas from degraded-mode/recovery measurements; no production single-instance topology is accepted. [OpenSearch cluster architecture](https://docs.opensearch.org/latest/tuning-your-cluster/) describes the node roles and coordinating-only option.

Data nodes execute query/index work and store shards. Initially coordinate through data nodes behind private load balancing; add at least two dedicated coordinating nodes if scatter/gather, aggregation memory or connection pressure warrants it. Managers receive no application traffic. Coordinators do not isolate shared data-node CPU. Customer transformation remains in connectors/projection, not engine ingest scripts.

| Placement | Protection and use | Migration |
|---|---|---|
| Shared generation/cluster | Compatible small tenants; tenant filters, qualified document IDs, caches/cursors, cost/rate budgets; routing is optimization only | Rebuild tenant into dedicated candidate, catch up, validate and publish manifest |
| Dedicated index/shared cluster | Larger tenant with separate shards, admission/index budgets and optional dedicated node allocation; shared infrastructure still couples load | Rebuild on new allocation or independent cluster with same generation protocol |
| Dedicated cluster | Independent managers/data, credentials, budgets and recovery | Rebuild/restore candidate, validate canonical watermarks, publish placement and retain old cursor generation |

Shard selection measures primary bytes, nested Lucene documents, offer/attribute tails, query fan-out, hot routing, merge/refresh and recovery time. Avoid tiny per-tenant shards. A hot tenant routed to one shard may need a dedicated generation distributed across shards. Extra nodes do not subdivide existing primaries; use a qualified resize or generation rebuild. Replicas increase redundancy/read alternatives and write/storage cost.

Lifecycle: allocate -> build -> catch up -> validate -> publish -> retain -> retire. Reserve active/rebuild/rollback generations, replicas, translogs/merges, relocation and disk-watermark headroom. Validate mappings/bundles, canonical range coverage, tombstones, latest revisions and visibility after refresh, not just bulk acknowledgement. Publish through authoritative manifest; cross-cluster aliases are not an atomic switch. Retire after cursor/rollback and work fences release the generation.

Query admission bounds tenant rate/concurrency/complexity/results/deadlines. Separate indexing bulk-byte/concurrency budgets react to per-item rejection and pressure. Prioritize live updates and throttle rebuild during recovery. Required-shard failures/timeouts cannot return complete success. Shared indexes cannot promise hard resource isolation through filters alone; noisy-neighbor tests decide placement. Engine snapshots accelerate recovery but never replace canonical truth.

## 7. Scaling model

| Plane | Independent scaling unit/signals | Shared ceiling/backpressure |
|---|---|---|
| Search API | Stateless pods; each retained primary operation/profile must qualify >=50 QPS on one bounded pod | Engine CPU/heap/IO/fan-out, ingress/network, pools and cold caches; reject before unbounded queues |
| Ingestion | API validation pods, bounded transactions, streaming chunks; records/s and bytes/s | Writer/WAL/locks, quota and retained-work capacity; reject new work before durability/freshness budgets exhaust |
| Projection | Disjoint tenant/item claims; documents/s and dependency/fan-out work | Canonical reads, revision contention and materialization writes; safe coalescing |
| Indexing | Bulk streams by generation/cluster; documents/bytes per second through visibility | Merge/refresh/replication pressure; reduce concurrency on rejections rather than blindly add workers |
| Database | Vertical resize, partition tuning, tenant/bucket movement and separate HA clusters | Single-writer transactions, hot scopes, IO and restore time; replicas only offload safe reads |

Record offered, admitted, completed and failed rates separately. Queue depth needs oldest age, retry age and arrival/service rates. Approximate drain time is backlog/(service rate - arrival rate) only when service exceeds arrival; skew/fan-out/coalescing require weighted-work measurements. Accepted durable work is never dropped to clear a queue.

API scaling does not automatically scale the system. Compare 1/2/3/5/10 pods with unchanged workload/engine, then change workers and engine independently. Cache-disabled, cold and warm runs expose hit-rate changes as pods grow. Pool limits include HPA maxima, surge, retries and node loss. Tenant/global quotas must hold across replicas, through a qualified distributed limiter or conservative leased budgets with an explicit outage policy.

## 8. Observability requirements

Use centralized metrics, structured logs/audit and OpenTelemetry-compatible trace collection. Backend selection is an implementation choice. Metric dimensions are bounded cell/placement/service/operation/tier/outcome. Detailed tenant usage belongs in access-controlled usage records or bounded diagnostic views, not unlimited tenant-ID labels. Raw queries/entity IDs/generation IDs stay out of metric labels and secrets stay out of all telemetry.

| Area | Measurements | Operational signal |
|---|---|---|
| API | Offered/admitted/completed QPS; P50/P95/P99/max; errors/429/timeouts; tenant usage; CPU/RSS/GC/throttling; pool wait/in-flight/cache | Deadline burn, admission or pool saturation |
| Ingestion | Accepted/failed/rejected mutations, duplicates/conflicts, bytes, receipt latency, accepted-to-projected/indexed/visible | Oldest pending accepted revision, stalled receipts or backlog growth |
| Indexing | Bulk/per-item latency, queue depth/age, failures/retries/dead letters, rebuild range coverage/catch-up | Poison work, stalled watermark or invalid activation attempt |
| PostgreSQL | CPU/memory, connections/waits, locks/deadlocks, fsync/IOPS, WAL rate/archive age, slot retention, replication lag, disk/vacuum/XID | Archive gaps, writer/standby loss, storage runway or recovery lag |
| OpenSearch | Heap/GC/CPU, shard health/allocation, query latency/fan-out, queues/rejections, indexing pressure, merges/refresh, disk/recovery | Required shard failure, pressure or stalled replica recovery |
| Objects/control | Missing/corrupt versions, upload/KMS errors, replication lag, bundle propagation age, stale fence rejection | Unrestorable artifacts, invalid cached state or stuck move |

Link request traces through ingress/API/database and asynchronously via receipt/event into projection/index/visibility. Authorized diagnostics retain tenant/source, revision/incarnation, epoch, bundle and generation. Visibility probes correlate accepted revision to active-generation searchability; indexing acknowledgement is insufficient. Redact payloads, sample normal traces and retain error/security/transition evidence by policy.

Page immediately on tenant leakage, accepted-data loss, dual writers or corrupt backup chains. Availability/freshness use multi-window budget burn once objectives exist; capacity alerts use measured runway/recovery time. Include telemetry gaps. SRE owns incident response, data-plane owner owns stuck work, search owner owns engine health, security owns isolation incidents. Each alert needs an exercised runbook.

## 9. Production qualification plan

No execution or result is claimed here. Use production-intended Kubernetes, private networking, ingress/TLS/auth, compiler/middleware, HA PostgreSQL, object policies, multi-node engine replicas and backup/telemetry. Pin versions, plugins, images, schema and configuration hashes. Independent load generators must have calibrated CPU/network headroom and synchronized clocks; workstation loopback is insufficient.

### Dataset and run protocol

Minimum **2,000,000 root items and 100 tenants**, plus a larger stress tier selected from measured limits. Include many small shared tenants, medium dedicated-index tenants and a large dedicated-placement tenant; run balanced and dominant-tenant skew with overlapping raw IDs. Use at least two customer database/transport shapes, including standalone/grouped items, multiple offers, unversioned and snapshot-only sources through connector/configuration changes only.

Persist seed and distributions: items/tenant, groups/size, zero/one/many offers and long tails, inventory references/fan-out, typed attributes/cardinality, taxonomy depth, Persian/multilingual text length, tombstones/recreation floors, price/currency/availability, payload bytes and retained journal/receipt ages. Record nested Lucene count separately from roots. Add maximum permitted shapes, judged Persian relevance and accepted Task 05 compatibility fixtures; synthetic structure alone cannot prove relevance.

Before execution, freeze numeric pod resources, workload mix, mutation/byte rates, thresholds, durations, repetitions, retention, fault timing and abort rules in a versioned manifest. Candidate protocol: 10-minute warm-up, 30-minute steady stages repeated three times and a 24-hour mixed soak; extend to cover maintenance/recovery cycles. These are test durations, not SLO promises. Do not change thresholds after a run and call it a pass.

Use open-loop scheduled arrivals and coordinated-omission-safe latency. Report offered/achieved load, late/missed launches and all errors including overload. Generator saturation invalidates a phase. Preserve raw histograms/resource series, topology, correctness/receipt comparisons, fault timelines and checksums. Stop on isolation/corruption and diagnose before resuming.

| Campaign | Execution | Required evidence |
|---|---|---|
| Correctness first | All Task 08 cases plus cross-tenant, bundle/generation, retries/incarnations and promotion eligibility | Zero semantic/isolation violations; cross-offer match, mixed bundle, lost accepted update or obsolete activation immediately fails |
| One bounded pod | Each retained primary operation/profile >=50 QPS, fixed resources, HPA disabled; lexical/filter/sort/facet/group/page individually | Achieved offered rate within predeclared generator tolerance and accepted latency/error gates, with all required semantics |
| System search | Mixed 100/250/500 QPS, 1/2/3/5/10 pods with fixed engine; separate ten-pod >=500 test | Measured scaling efficiency and dependency saturation; optional 1,000 QPS breakpoint |
| Cache/extremes | Disabled cache, realistic warm reuse, cold process and separately cold engine/page-cache recovery; rare/common/empty/zero-result and maximum-cost requests | Exact cache state, per-profile and per-tenant tails |
| Ingestion | Bulk import, one-million-record snapshot split into admitted atomic scopes, continuous price/inventory/metadata changes, duplicate/conflict/retry bursts | State/receipt/journal/outbox agreement, no half scope publication, throughput/freshness/bulk completion |
| Independent scale | Vary workers with fixed API/engine, then nodes/replicas/shards with fixed API/workers | Arrival/service/backlog drain, pool/IO limits; distinguish node addition from shard rebuild |
| Noisy neighbor | Dominant query/hot-write/rebuild tenant while neighbors run reserved workload | Neighbors meet declared budgets or shared placement fails; quotas hold across replicas |
| Placement movement | Shared/dedicated DB/index/cluster moves and reverse, failure at each state | One writer, matching hashes/receipts/floors, bounded pause and cursor behavior; rollback after new writes |
| Soak/maintenance | Search + updates + rebuild + backup/archive/vacuum + configuration rollout | Stable memory/pools, forecast storage growth, queue recovery and no correctness drift |

Task 09's P95 <400 ms/P99 <800 ms remain existing product-search benchmark gates, not newly promised SaaS SLOs. Other retained operations need accepted latency/error criteria before pass/fail. Task 09's conditional pass used 100,000 roots, an unbounded API process and one engine node with no replicas; it does not qualify this environment.

### Fault and recovery matrix

| Injection under traffic | Expected behavior and proof |
|---|---|
| API kill/drain | Other replicas serve, bounded retry, same receipt for interrupted mutation; error and drain timeline |
| Worker kill after engine write before checkpoint | Lease reclaim/revision checks converge; no lost work or stale progress |
| PostgreSQL primary loss/network split | Old writer fenced, eligible promotion, reconnect/receipt retry; compare every acknowledged mutation and measure outage |
| Synchronous standby loss | Safe synchronous replacement or explicit write interruption, no silent durability downgrade |
| Engine data/manager node or zone loss | Required-shard policy, quorum behavior, replica recovery and measured degraded capacity |
| Rebuild/relocation under traffic | Live update priority, validated catch-up, old generation until safe switch, disk/merge reserve |
| Configuration rollout/distribution outage | Coherent pinned responses, Task 10 cache validity, no mixed configuration, verified rollback |
| DB/engine network latency/partition | Bounded pools/retries, explicit backpressure, no restart storm, backlog drains |
| Disk watermark/poison document/missing object | Explicit quarantine/failure, no false completion/publication; neighbors continue within budgets |
| PITR/regional recovery | Isolated restore of DB/config/object versions; old region fenced; receipts/floors verified; engine rebuilt solely from canonical truth; effective RPO/RTO measured |

Backups must be restored, not just listed. Regional recovery includes auth/KMS/network/bootstrap and search rebuild time. Quantify loss against acknowledged receipts and the accepted disaster objective. Engine-only snapshots do not pass truth recovery.

## 10. SLO preparation and final P0 readiness gates

| Category | SLI and measurements before choosing final objectives |
|---|---|
| Search latency | Eligible end-to-end latency per operation/tier, P95/P99/deadline success under normal/peak/degraded load; declare measurement boundary |
| Availability/errors | Contract-correct successful responses / eligible requests; include platform timeouts, required-shard failures and in-budget overload; define invalid/auth/quota exclusions explicitly |
| Freshness | Durable acceptance to visibility in active generation, including queue/refresh/cache; retain stalled/unobserved records as failures/censored observations |
| Bulk completion | Acceptance through validated publication and searchable completion by records/bytes/source shape, including failed records |
| Rebuild | Start to validated active/caught-up generation at declared dataset/update/search load, including retries |
| Recovery | Detection through safe write/search restoration and restored redundancy; separate node/zone/region |
| Backup restore | Start through verified canonical/object/config state and usable rebuilt search; recoverable-point gap against acknowledged writes |

Product and SRE select windows, eligibility, budgets, freshness and RPO/RTO from repeated measurements and requirements. Accept values before issuing a production verdict; observations alone are not promises.

| Gate | Current status | Owner and closure evidence |
|---|---|---|
| P0-A physical/frozen-boundary design | Defined here | Architecture review of cell, topology, placement and movement |
| P0-B security/provider/recovery policy | Design defined; choices/values open | SRE/security capability matrix, identity/KMS/residency, retention and isolation tiers |
| P0-C implementation contract handoff | Open | API/data/search owners: OpenAPI/JSON Schema, DDL/RLS/partition uniqueness, bounded limits, query/analyzer artifacts and movement protocol |
| P0-D qualification acceptance | Plan defined; run manifest/criteria open | QA/product/SRE representative fixtures, every primary operation's criteria, fixed resources and load/fault schedules |
| PROD-A correctness/isolation | Not executed | Zero leaks, cross-offer errors, lost accepted state, obsolete publication or dual writes across placement models |
| PROD-B performance/fairness | Not executed | >=50 per bounded pod/operation, 100/250/500 system, ten-pod >=500, noisy-neighbor and soak evidence |
| PROD-C durability/recovery | Not executed | Failover, move rollback, PITR, object reconciliation and canonical-only rebuild within accepted objectives |
| PROD-D operations | Open | Dashboards/runbooks, capacity/cost envelope, rotation, upgrade/canary/rollback and accountable on-call |
| Legacy migration | Open, inherited | Integration/product: Task 05 decisions and all retained-operation evidence before full Searchia retirement |

P0 design completion is separate from P1 authorization and production qualification. This task does not authorize implementation. Resolve implementation-blocking contracts/provider/security assumptions and accept qualification criteria before P1; execute production gates on the implemented platform before exposure. Unbuilt-system tests cannot be marked passed.

Remaining P1 risks: partition/idempotency enforcement, pooled tenant-context leakage, stale-router fencing, complete workflow capture during moves, snapshot scope lock duration, nested/fan-out amplification, shared-engine noisy neighbors, provider gaps, mutually consistent DB/object/config recovery and missing non-product-search contracts. They map to the gates above. No arbitrary hardware purchase, final SLO or full replacement approval follows from this document.

## 11. Final acceptance answer

**Yes at the architecture level; production capability remains unqualified.** Different catalog structures, databases and traffic profiles enter through connectors and canonical contracts. Stable tenant identity, versioned placement handles, bounded workers and compatible generations support horizontal API/worker scaling and shared-to-dedicated movement without modifying Search Core. Predictable performance depends on measured admission budgets, fairness, dependency capacity and recovery headroom. The gates above define the evidence needed before claiming that capability in production.
