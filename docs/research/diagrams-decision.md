## 32. Architecture Diagrams

Boxes represent logical responsibilities. Query understanding, category prediction, ranking, feature assembly, and personalization are modules of the same Python search application, not separately deployed services. Lexical and vector retrieval share one OpenSearch cluster. Dashed links denote optional work or asynchronous publication where labeled.

### 32.1 High-level system

```mermaid
flowchart TB
  Client[Shop frontend and future agent] --> Gateway[Authenticated search ingress]
  Gateway --> API[Python search application]
  API --> Search[OpenSearch: lexical and vectors]
  API --> Offers[Bulk offer and feature adapter]
  Offers --> Cache[Redis: derived hot data]
  Offers --> PG[PostgreSQL: catalog, offers, config, inbox and outbox]
  API -. optional .-> Embed[Bounded CPU query encoder]
  API -. optional .-> Cache
  DotNet[.NET catalog adapter] --> Accept[API or Kafka ingestion adapter]
  Accept --> PG
  PG --> Work[Outbox and indexing workers]
  Work --> Search
  Work -.-> Cache
  Work --> Batch[Text and category batch workers]
  Batch --> Artifacts[Independent object and artifact storage]
  Batch --> PG
  Client --> Events[Behavior ingestion]
  Events --> Kafka[Existing Kafka]
  Kafka --> Analytics[Batch aggregation and training]
  Analytics --> Artifacts
  Analytics --> PG
  Admin[Authorized administrators] --> Control[Configuration control plane]
  Control --> PG
  Control -. immutable snapshot .-> API
```

### 32.2 Catalog ingestion and indexing

```mermaid
flowchart LR
  API[Catalog HTTP update] --> Validate[Common tenant and schema validation]
  Kafka[Kafka consumer] --> Validate
  Other[Future RabbitMQ adapter] -.-> Validate
  Validate --> Tx[Transaction: dedup, source versions, domain projection, outbox]
  Tx --> Receipt[Durable receipt or broker acknowledgement]
  Tx --> PG[(PostgreSQL)]
  PG --> Assemble[Assemble latest item at projection revision]
  Assemble --> Bulk[Bulk versioned index writer]
  Bulk --> OS[OpenSearch generation]
  OS --> Visible[Refresh-confirmed contiguous watermarks]
  Visible --> Status[Receipt and freshness status]
  PG --> Jobs[Content-hash derived jobs]
  Jobs --> CAS[Input and model version compare-and-set]
  CAS --> Tx
  PG --> Invalidate[Durable cache invalidation and refresh]
  Bad[Conflict or poison record] --> Quarantine[Quarantine and operator replay]
  Validate --> Bad
  Source[Source snapshot and checkpoint] --> Reconcile[Reconciliation and gap repair]
  Reconcile --> Validate
```

### 32.3 Search request lifecycle

```mermaid
flowchart TD
  Request[Search request] --> Context[Authenticate, limits, pin manifest and config]
  Context --> Understand[Safe Persian normalization and typed query plan]
  Understand --> Cache{Usable candidate cache?}
  Cache -->|yes| Candidates[Versioned candidate IDs and retrieval evidence]
  Cache -->|no| Parallel[Bounded parallel retrieval]
  Parallel --> Lex[Lexical BM25 and explicit filters]
  Parallel --> Sem[CPU embedding then filtered text ANN]
  Parallel -. later optional .-> Visual[Aligned visual retrieval]
  Lex --> Fuse[Weighted RRF and relevance evidence]
  Sem --> Fuse
  Visual --> Fuse
  Fuse --> Candidates
  Candidates --> Eligible[Bulk current offers, hard constraints and relevance gates]
  Eligible --> Trust{Sufficient trustworthy evidence?}
  Trust -->|no and deadline permits| Fallback[One bounded alternative retrieval round]
  Fallback --> Stop[Evaluate and stop widening]
  Stop --> Rank
  Trust -->|yes| Rank[Base ranking, behavior, context, optional personalization]
  Trust -->|no budget or no plausible intent| Clarify[No match or structured clarification]
  Rank --> Finish[Optional small reranker, group, diversify, validate display offers]
  Finish --> Response[Products, confidence, freshness, cursor and exposure token]
  Clarify --> Response
```

### 32.4 Behavioral analytics and learning

```mermaid
flowchart LR
  Search[Search response with signed exposure token] --> View[Client viewport impression and click]
  Search --> Assignment[Server assignment and result-set record]
  View --> Collect[Idempotent behavior ingestion]
  Commerce[Cart, order and return server events] --> Collect
  Collect --> Kafka[Kafka durable stream]
  Kafka --> Raw[Partitioned raw events in object storage]
  Assignment --> Join[Versioned attribution and quality checks]
  Raw --> Join
  Join --> Aggregate[Bot filtering, dedup, decay, smoothing and support]
  Aggregate --> Snapshot[PostgreSQL aggregates and feature snapshot]
  Snapshot --> Online[Redis or local serving features]
  Online --> Rank[Relevance-gated rank adjustments]
  Join --> Train[Later bias-aware training and propensity diagnostics]
  Judgments[Blinded human judgments] --> Train
  Train --> Eval[Offline and live experiment gates]
  Eval --> Registry[Versioned model registry and rollback]
  Registry --> Rank
```

### 32.5 Image-processing pipeline

```mermaid
flowchart TD
  Change[Image add, update or removal] --> Queue[Durable hash and model-version job]
  Schedule[Scheduled batch, low-traffic window or model reprocess] --> Queue
  Queue --> Fetch[Allowlisted fetch, size and decode validation]
  Fetch --> Worker[Independent CPU or optional GPU worker]
  Worker --> Vision[Vision encoder and attribute extraction]
  Vision --> Features[Image embedding, color, object and confidence]
  Features --> Verify[Variant linkage and input-hash compare-and-set]
  Verify --> Store[Versioned artifact storage and metadata]
  Store --> Index[OpenSearch visual labels and separate compatible vector field]
  TextQuery[Persian or English text query] --> Aligned[Optional aligned multilingual text encoder]
  Aligned --> Index
  Index --> Fuse[Optional visual candidate branch]
  Failure[Worker or GPU failure] --> Retry[Checkpoint, retry and backlog alert]
  Retry --> Queue
  Text[Lexical and text-semantic serving] --> Continue[Continue independently of image workers]
```

### 32.6 Configuration and control plane

```mermaid
flowchart LR
  Admin[Authenticated scoped administrator] --> Draft[Draft config or knowledge change]
  Draft --> Validate[Schema, range, cost, compatibility and policy validation]
  Validate --> Preview[Golden-query preview and offline evaluation]
  Preview --> Publish[Publish immutable release and audit]
  Publish --> PG[(PostgreSQL release history)]
  PG --> Artifact[Compiled manifest with revision and digest]
  Artifact --> Load[Search replicas preload and validate]
  Load --> Canary[Stable experiment or canary assignment]
  Canary --> Snapshot[Atomic per-request config snapshot]
  Snapshot --> Search[Serving with pinned generation and models]
  Observe[Quality, error and latency gates] --> Rollback[Republish last-known-good release]
  Search --> Observe
  Rollback --> Artifact
```

### 32.7 Normal request sequence

This shows a normal cache miss; cache-hit requests reuse candidate evidence and still validate offers. Participants marked “module” execute inside the Python application. Feature requests are batched. CPU embeddings are an isolated process/pool.

```mermaid
sequenceDiagram
  actor Client
  participant API as Gateway / Search API
  participant QU as Query Understanding module
  participant Cache as Redis cache
  participant Cat as Category Predictor module
  participant Lex as Lexical Search / OpenSearch
  participant Enc as CPU Query Encoder
  participant Sem as Semantic Search / same OpenSearch
  participant Rank as Ranker module
  participant BF as Behavioral Features adapter
  participant Per as Personalization module
  participant Offer as Current Offer adapter
  Client->>API: Typed query, filters, context, optional identity
  API->>API: Authenticate, admit, pin deadline/config/generation
  API->>QU: Normalize and construct query plan
  QU->>Cat: Rules or small local category predictor
  Cat-->>QU: Candidates and confidence, or no hint
  QU-->>API: Original and interpreted query, protected constraints
  API->>Cache: Get candidates for exact compatible key
  Cache-->>API: Miss
  par Lexical branch
    API->>Lex: BM25 + mandatory filters, top 300
    Lex-->>API: IDs, versions, match evidence
  and Optional semantic branch
    API->>Enc: Cached or CPU embedding within deadline
    Enc-->>API: Vector and model version, or timeout
    API->>Sem: Filtered ANN, top 150 if vector available
    Sem-->>API: IDs, similarity, versions, or branch failure
  end
  API->>Rank: Fuse candidates and gate relevance
  par Bulk enrichment
    Rank->>BF: Query/category/item features for bounded IDs
    BF-->>Rank: Snapshot and support, or neutral defaults
  and Optional identity context
    Rank->>Per: Session/user snapshot for relevant candidates
    Per-->>Rank: Bounded contributions, or zero
  and Offer validation
    Rank->>Offer: Bulk offers, scope and required freshness
    Offer-->>Rank: Eligible offers, versions and source coverage
  end
  Rank->>Rank: Rank, optional rerank, group and diversify
  Rank-->>API: Ordered IDs, evidence and confidence
  API->>API: Validate display freshness and issue exposure token
  API-->>Client: Structured results, facets scope, freshness and cursor
  API-->>Cache: Best-effort derived candidate cache write
```

### 32.8 Degraded modes

```mermaid
flowchart TD
  Load[Deadline and admission controller] --> Search[Online search]
  BadML[Encoder, semantic branch or image branch fails] --> Lexical[Use healthy lexical retrieval]
  BadFeatures[Behavior or personalization unavailable] --> Base[Use base relevance and current query context]
  BadCache[Redis fails] --> Direct[Bounded direct retrieval and PostgreSQL offer reads]
  BadOffers[Offer coverage exceeds hard freshness bound] --> Unknown[Validate upstream in bounded bulk or suppress current claims]
  BadIndex[OpenSearch cluster unavailable] --> SafeCache{Fresh compatible cached candidates usable?}
  SafeCache -->|yes| Limited[Explicit limited cached response with valid offers]
  SafeCache -->|no| Error[Retryable unavailable response]
  Lexical --> Search
  Base --> Search
  Direct --> Search
  Unknown --> Search
  Broker[Broker unavailable] --> Buffer[PostgreSQL durable backlog, replay and reconciliation]
  Buffer --> Ingest[Indexing continues when safe or catches up later]
```

## 33. Component Matrix

Resource entries are role characteristics, not additional servers beyond Section 27. Critical means necessary to that path: a control-plane database can be critical for acceptance while briefly optional for an already-warmed search request.

| Component | Responsibility | Recommended technology | Alternatives | State | CPU/RAM characteristics | Scaling | Critical / optional | Failure behavior |
|---|---|---|---|---|---|---|---|---|
| Ingress/API | Auth, quotas, deadlines, typed API and orchestration | Existing gateway + Python FastAPI | .NET API, other HTTP gateway | Stateless | ~2 reserved CPU and 4 GiB/API allocation initially | Replica count and admission limits | Critical serving | Route healthy replicas; return retryable error on exhaustion |
| Query understanding | Persian normalization, entities, corrections, plans | Python rules and compiled dictionaries | Native extension after profiling | Loaded immutable snapshots | Low CPU on bounded input; vocab memory measured | API replicas | Core safe normalization critical; aggressive correction optional | Original safe lexical plan; reject malformed inputs |
| Lexical + vector index | BM25, filters, facets and ANN | OpenSearch / Lucene HNSW | Vespa, Typesense; Qdrant only if splitting | Stateful, rebuildable | 8/32 or 16/64 per node hypotheses; JVM plus page cache | Nodes, replicas, measured shard count | Lexical critical; ANN optional but shared failure domain | Healthy shards/replicas; partial explicit; safe cache or 503 for cluster failure |
| Query encoder | Online text embeddings | ONNX Runtime CPU, E5-small | Alternative validated multilingual encoder | Model artifact only | Core-ms and native thread budgets dominate; 384d output | Independent bounded process replicas | Optional | Skip semantic branch; do not queue indefinitely |
| Ranker/fusion | RRF, evidence gates, bounded scoring and diversity | Python/numeric routines; later small tree ranker | Native scoring if profiling warrants | Stateless + pinned artifacts | ≤300 cheap /100 richer /20–40 heavy candidates | API CPU; isolated optional heavy process | Base ranking critical; heavy reranker optional | Deterministic base profile |
| Category predictors | Product classification and query hints | TF-IDF linear/rules, embedding prototypes | Supervised encoder classifier later | Model/taxonomy snapshots | 2K-category graph in memory; product work asynchronous | API-local query model and batch workers | Optional intelligence | No category hint; supplied category retained |
| Acceptance + projection | Durable versions, idempotency, canonical state | Python + PostgreSQL transaction | Existing MySQL if operational constraint changes | Stateful | WAL/IO and indexed transaction cost; pooled connections | Consumers and DB based on lag/contention | Critical accepting updates | Backpressure; broker offsets retained; no false acknowledgement |
| Event transport | Catalog/behavior distribution and replay | Existing Kafka | RabbitMQ adapter; PostgreSQL queue for API-only customers | Durable log | Retention/replication/partition quotas in Section 27 | Partitions and consumers | Async path; optional for immediate cached serving | Durable outbox; replay/reconciliation |
| Index workers | Assemble documents, bulk updates and cutovers | Python workers with durable leases | .NET workers | Checkpoints in PostgreSQL | Bulk IO, bounded buffers; full-doc/vector update cost | Workers up to DB/search limits | Critical freshness | Retry by revision; quarantine poison items |
| Redis | Candidate/embedding cache, hot offers/session features | Self-hosted Redis | Valkey after compatibility review; process caches | Derived state | 2–4 GiB/process initial, capped | Memory/replicas; sharding deferred | Optional accelerator | Direct reads and admission control; stale data never re-aged |
| Current offer adapter | Bulk freshness/eligibility and selected offer | PostgreSQL source projection + Redis mirror | Contracted upstream bulk validation | Durable source + derived mirror | Batch reads for ≤300 candidate IDs; no N+1 | Cache coverage, read capacity | Critical for claims of price/availability | Hide uncertain claims or reject strict request |
| Behavior collector | Exposure/impression/outcome ingestion | Python + Kafka | Existing analytics collector behind same contract | Durable event IDs/log | Batched page envelopes; peak position volume matters | Collector replicas and partitions | Optional to answer; critical to trustworthy learning | No serving block; report telemetry gaps |
| Aggregate/feature jobs | Bias-aware time windows and serving snapshots | Python batch + Parquet + PostgreSQL | ClickHouse when volume justifies it | Rebuildable aggregates | Bounded query-item cardinality; batch memory/IO | Offline workers and partitions | Optional ranking | Neutral/stale-per-policy features; replay |
| Session/personalization | Affinity profiles and near-tie boosts | Small local/Redis profiles | Embedding affinities/LTR later | Short-lived pseudonymous derived state | Top100 scoring; bounded profile dimensions | API modules/cache size | Optional | Anonymous/contextual baseline |
| Image workers | Safe image fetch, attributes and aligned vectors | Self-hosted vision encoders, CPU/optional GPU | Other validated open-weight models | Hash/version jobs and artifacts | Image decode/inference memory; independent quotas | Worker pool/batch windows | Optional | Text remains fully operational; retry backlog |
| Artifact/object store | Embeddings, models, raw behavior and backups | Existing self-hosted object store | Existing Ceph RGW or compatible operated storage | Durable independent copies | IO/storage/retention, not search heap | Storage pool | Critical recovery; optional warmed serving | Local model copies continue; pause unsafe publication/backfill |
| Config/admin | Scoped settings, knowledge, experiments, audit/rollback | Python control-plane module + PostgreSQL | Git-reviewed artifact workflow for initial operators | Durable versioned state | Small DB footprint and compiled in-memory snapshots | Few replicas; no per-query DB hop | Changes critical; warmed serving independent | Last-known-good snapshot; fail closed for invalid tenant/config |
| Observability | Metrics, traces, redacted logs, quality dashboards | Existing stack + OpenTelemetry/Prometheus-compatible metrics | Equivalent self-hosted telemetry | Bounded retained telemetry | Sampling and cardinality limits | Existing monitoring pool | Optional to answer; operationally required | Never block serving; alert on missing signals |

## 37. Final Recommended Architecture

Adopt **OpenSearch with integrated Lucene lexical and HNSW text-vector retrieval**, backed by a **Python modular search application and asynchronous workers**. This is the final recommendation; alternatives above explain the decision and future scale triggers.

| Decision | Selected architecture |
|---|---|
| Primary search/index | Three-node self-hosted OpenSearch cluster, initially three primary shards/one replica; explicit Persian/identifier fields and typed filters, blue/green generation manifests |
| Vector strategy | 384d E5-small text vectors in the product generation; CPU query encoding; filtered ANN and application-side RRF; lexical always available when optional encoding/retrieval fails |
| Python responsibilities | API, query understanding, correction/aliases, fusion, ranking, ingestion adapters, durable jobs, category models, analytics, model/vision pipelines and control plane |
| Event architecture | Service-owned PostgreSQL transactional inbox/projection/outbox, existing Kafka transport, at-least-once processing with domain versions and tombstones; RabbitMQ adapter only when needed |
| Cache architecture | Optional Redis with exact compatible candidate/embedding keys, bounded TTL and durable invalidation; current offer validation and fresh reranking; personalized final response caching off initially |
| Behavior storage/processing | Durable event stream into partitioned object storage; Python batch aggregates in PostgreSQL and compact Redis/local feature snapshots; no dedicated analytics cluster in V1 |
| Category prediction | Product-side TF-IDF/rules baseline plus evaluated embedding prototypes; query-side rules/prototypes and later supervised classifier; calibrated soft influence, supplied category preserved |
| Personalization | Baseline → global behavior → session context → optional decayed user affinity; bounded reranking among relevant candidates, with opt-out and neutral missing-data behavior |
| Image processing | Hash/versioned asynchronous jobs on CPU or optional independent GPU, extracted attributes with provenance, and a separate aligned multilingual text-image space; never synchronous image inference for text search |
| Configuration | PostgreSQL immutable revisions, compiled per-request snapshots, scoped settings constrained by hard policy, audits, preview/canary and manifest rollback |
| Deployment | Existing Kubernetes with explicit resource/failure isolation; modular application with independent online, indexing, inference and batch workloads; no new service per ranking signal |
| Minimum infrastructure | Three 8-vCPU/32-GiB search nodes plus two 10-vCPU/32-GiB combined application/state hosts: 44 vCPU/160 GiB, qualification target 250 QPS; existing event/backup/telemetry resources budgeted separately |
| Recommended infrastructure | Three 16-vCPU/64-GiB search nodes, three 12-vCPU/32-GiB API/inference hosts, PostgreSQL primary/standby, small replicated cache and 4-vCPU worker pool: 100 vCPU/344 GiB allocation, qualification target 500 QPS |

The reason for this combination is control over Persian lexical relevance and commercial filter correctness without building a database or operating two retrieval systems. At this catalog size, raw vectors are modest; query inference, text/offer index shape, update churn, and failure headroom are the larger uncertainties. Size from measured workload curves, and add CPU inference capacity if full-hybrid miss traffic needs it. The minimum topology is explicitly economical with manual fenced database failover; the recommended topology separates durable writes from online inference.

Establish human-judged relevance, durable integration contracts, observable freshness, and rollback before adding intelligence. Every optional ML stage has a neutral fallback and a measured release gate. The result is useful at the lexical milestone and extensible to the complete hybrid, behavioral, category, and image-aware platform without paid runtime APIs.
