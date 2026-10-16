# Tapsi Shop Search Platform — Production Architecture

> Baseline design retained for review. Architecture changes are planned as of 2026-10-16; this document describes the previous design direction. Start with the [architecture overview](ARCHITECTURE.md) and [project status](STATUS.md).

Architecture V0.9 • Approved by the user as the architectural direction • Sources checked 6–7 September 2026 • P0 in progress; no search engine implementation authorized or included.

Approval establishes the architectural direction, not validation of the numerical assumptions. Hardware, shards, candidate counts, models, offer projection, caching, freshness, and inference capacity remain subject to evidence collected during P0. No architectural decisions were changed when recording this approval.

**P0 capacity amendment — 2026-09-07:** the reported explicit ingress baseline is 967,407 requests over seven days (138,201/day; 1.59955 RPS). The original 2M searches/day is **UNVERIFIED / NOT SUPPORTED BY CURRENT EXPLICIT SEARCH INGRESS DATA** and must not drive initial sizing. Require ≥50 product-search QPS per API pod; use 100 QPS for normal multi-pod qualification, 250 for campaign/growth qualification, 500 for extreme stress, and optional 1,000 for breaking-point characterization. Earlier hardware tables are retained historical illustrations, not procurement requirements. This amendment governs capacity wording throughout this document; component choices, catalog assumptions and correctness policies are unchanged. See the [P0 baseline](p0/BASELINE_REPORT.md), [decision register](p0/ARCHITECTURE_DECISION_REGISTER.md) and [benchmark specification](p0/BENCHMARK_SPECIFICATION.md) for evidence, limits and test definitions.

**P0 integration/scope amendment — 2026-09-09:** the supplied backend source investigation confirms two independent Searchia adapters. Prefer existing callers → existing service/handler contracts → compatibility behind GeneralData and Catalog `ISearchiaService` → new platform. Preserve caller routes/DTOs and required behavior where practical; broad backend changes need a concrete reason that cannot reasonably be contained in these adapters. Searchia's wire protocol need not be preserved internally. Full replacement includes product/store search, suggestions, recommendations and Catalog admin product/image matching. A lexical milestone is a partial cutover until those contracts pass acceptance. Insight is an asynchronous **DATA_DEPENDENCY**; export into Searchia's `views` field remains unknown. This amendment governs affected integration/scope wording and diagrams; it does not redesign the selected engine, models, data stores or deployment. See [replacement scope and compatibility](p0/REPLACEMENT_SCOPE.md) and [P0 decisions](p0/ARCHITECTURE_DECISION_REGISTER.md). The subsequent E04 update records additional-route observations and remaining verification; no P1 work is started.

This document specifies the first deployment for Tapsi Shop and the boundaries of a reusable search service. Numerical settings, capacity estimates, and quality gates are proposed starting points to validate in Phase 0, not measured results. Technology links support capabilities; they do not establish performance on Tapsi Shop data. Pin and verify engine, plugin, model, and license versions before implementation. All runtime components and model inference are self-hosted.

**P0 route-evidence update — 2026-09-09:** E04 supplies seven days of minute counts for seven QuickCommerce routes: 967,389 observed requests (138,198.43 per calendar day; 1.599519 RPS), with zero observed on the five additional BFF routes. The investigator describes E01's earlier 967,407 total as path-only; E04 adds method constraints. Its suggestion prefix still needs exact-path verification, and the five-route zero-total query was not attached. All CSV coverage is `observed`, not certified log completeness. The combined minute maximum remains 285; nearest-rank minute P99 is 207 versus E01's reported 206, whose estimator is unknown. Historical E01 numbers remain identified as that extraction; E04 does not revise the approximately 20-request reported second or supply full-week seconds. Scope, adapter compatibility, qualification bands and procurement deferral remain unchanged. See [baseline E04](p0/BASELINE_REPORT.md#e04--quickcommerce-seven-route-minute-export).

**P0 exact-route closure — 2026-09-12:** E05 reconciles every E04 route total and reports zero prefix-only suggestion matches. Task 03a is complete; no minute CSV replacement is required. The earlier E04 predicate/provenance gaps are closed for the observed host/window. Telemetry completeness, direct GeneralData/Catalog demand and actual provider attempts remain unverified. See [E05](p0/EXACT_ROUTE_VERIFICATION.md).

**Governing P0 direction — R03, 2026-09-12:** minimum practical TapsiShop backend change is a **hard migration requirement**. Preserve current controllers/handlers/routes/DTOs and both independent GeneralData/Catalog `ISearchiaService` boundaries where practical; translate behind them. No backend consumer needs OpenSearch, ML, ranking, index, storage or topology knowledge. Every retained primary synchronous API operation must individually qualify at **≥50 QPS on one Search API pod**, with its own payload and latency/error SLOs; mixed 50/100/250/500/optional 1,000-QPS and measured scaling tests are additional obligations. Current traffic evidence is sufficient for architecture and is a baseline, not a ceiling. Defer further logging/count discovery unless a concrete decision depends on it and qualification scenarios cannot answer it. A clean native API supports future internal consumers; do not build tenant management, billing, complex quotas or elaborate per-consumer isolation now. This direction governs older product-only capacity, exhaustive-baseline and tenancy interpretations throughout the document. See [decisions](p0/ARCHITECTURE_DECISION_REGISTER.md), [benchmark specification](p0/BENCHMARK_SPECIFICATION.md) and [readiness review](p0/READINESS_REVIEW.md).

**Governing SaaS boundary — R04:** TapsiShop is a first integration, not the Core domain. Customer connectors push public authenticated canonical ingestion/snapshot APIs; Core never consumes native customer Kafka/RabbitMQ/CAP events or reads customer databases. Core is multi-tenant, source/transport/customer-database agnostic, with optional item groups and multiple seller offers. Sources without monotonic versions and snapshot-only sources have explicit supported concurrency/coverage modes. Tenant isolation and source provisioning are required now; billing/self-service may remain deferred. Task 06 is frozen for Tapsi connector design only. R04 supersedes conflicting R03 tenancy deferral and older direct customer-bus/mandatory-version wording. See the [boundary audit](p0/SAAS_BOUNDARY_REVIEW.md) and [canonical ingestion contract](p0/CANONICAL_INGESTION_CONTRACT.md). No P1 implementation is started.

**Contents**

- [1. Executive Summary](#1-executive-summary)
- [2. Requirements & Assumptions](#2-requirements--assumptions)
- [3. Search Quality Goals](#3-search-quality-goals)
- [4. Recommended Technology Stack](#4-recommended-technology-stack)
- [5. Technology Alternatives & Trade-offs](#5-technology-alternatives--trade-offs)
- [6. High-Level Architecture](#6-high-level-architecture)
- [7. Data Model](#7-data-model)
- [8. Catalog Ingestion](#8-catalog-ingestion)
- [9. Indexing Architecture](#9-indexing-architecture)
- [10. Query Understanding](#10-query-understanding)
- [11. Persian Search Architecture](#11-persian-search-architecture)
- [12. Lexical Retrieval](#12-lexical-retrieval)
- [13. Semantic Retrieval](#13-semantic-retrieval)
- [14. Hybrid Candidate Generation](#14-hybrid-candidate-generation)
- [15. Category Intelligence](#15-category-intelligence)
- [16. Ranking Pipeline](#16-ranking-pipeline)
- [17. Behavioral Learning](#17-behavioral-learning)
- [18. Personalization](#18-personalization)
- [19. Multimodal/Image Search](#19-multimodalimage-search)
- [20. Cache Architecture](#20-cache-architecture)
- [21. Configuration Platform](#21-configuration-platform)
- [22. API Architecture](#22-api-architecture)
- [23. LLM/Agent Integration Interface](#23-llmagent-integration-interface)
- [24. Failure & Degraded Modes](#24-failure--degraded-modes)
- [25. Observability](#25-observability)
- [26. Security](#26-security)
- [27. Infrastructure & Capacity](#27-infrastructure--capacity)
- [28. Latency Budget](#28-latency-budget)
- [29. Search Evaluation](#29-search-evaluation)
- [30. Benchmark Against Existing Search](#30-benchmark-against-existing-search)
- [31. Migration Strategy](#31-migration-strategy)
- [32. Architecture Diagrams](#32-architecture-diagrams)
- [33. Component Matrix](#33-component-matrix)
- [34. Risks and Open Questions](#34-risks-and-open-questions)
- [35. MVP](#35-mvp)
- [36. Development Roadmap](#36-development-roadmap)
- [37. Final Recommended Architecture](#37-final-recommended-architecture)
- [Where We Start Building](#where-we-start-building)

## 1. Executive Summary

Use **OpenSearch as the single lexical and vector retrieval engine**, with a Python search application that owns Persian query understanding, candidate fusion, ranking, and machine-readable APIs. Use a service-owned PostgreSQL database for the accepted catalog projection, source versions, ingestion inbox/outbox, configuration, and compact behavioral aggregates. Expose public canonical ingestion APIs to external customer connectors. Use platform-owned durable inbox/outbox work; optional internal Kafka is a private platform deployment choice, never a customer-bus dependency. Redis accelerates derived data but is not a source of truth. Keep expensive document, category, and image inference in asynchronous workers. Query embeddings run in a bounded CPU inference pool with a lexical fallback.

Deploy a modular application, not a fleet of services for each ranking stage. Query understanding, category prediction, feature lookup, ranker, and personalization are modules in the search deployment. Separate deployable workloads only where resource or failure isolation matters: online search, ingestion/indexing, CPU query inference, batch analytics/ML, and later image workers. The minimum deployment can colocate inference with search while reserving its resources.

The architecture serves exact names, Persian text, brands, and identifiers through lexical retrieval; semantic retrieval improves recall for paraphrases and weak lexical matches. It preserves explicit user constraints, restricts popularity and personalization to relevant candidates, and stops with a structured clarification response when results are not trustworthy. The same API serves the .NET application and future agents without requiring an LLM.

A trusted lexical production release is an intentional intermediate milestone. The complete requested platform includes gated hybrid retrieval, both forms of category prediction, behavioral learning, and later optional personalization and image search. Shipping every ML feature at once would delay establishing a reliable relevance baseline.

Retain the replicated search design and independent scaling boundaries. Initial CPU/RAM allocation remains open pending measured API, OpenSearch and inference throughput, catalog size, update rates, latency, redundancy and campaign headroom. Qualify each retained primary API operation individually at ≥50 QPS on one Search API pod and measure scaling across 1/2/3/5 replicas; 250/500 QPS are campaign and stress levels, not observed normal traffic. The former 8-vCPU/32-GiB and 16-vCPU/64-GiB search-node examples remain historical sizing illustrations. Include cache misses, index updates, restrictive filters and failures in qualification. Reuse reliable shared infrastructure.

## 2. Requirements & Assumptions

| Area | Design interpretation and boundary |
|---|---|
| Catalog | Approximately 2M **sellable variants** and 2K category nodes. Audit whether the supplied product count actually means parent products; variant, offer, and image multiplication changes sizing. |
| Traffic | Latest E04 method-constrained export: 490,548 SearchView v3 and 476,841 suggestion-labeled requests; 967,389 observed/week, 138,198.43 per calendar day, 1.599519 RPS. Five additional BFF routes show zero observed counts. E05 reconciles all exact-route totals and reports zero prefix-only suggestion matches; coverage is `observed`. Combined aligned-minute maximum 285; E01's approximately 20-request second remains reported only. E01's 967,407 is historical path-only evidence. The old 2M/day and 500K/six-hour assumptions remain unsupported. |
| Capacity | ≥50 QPS individually for every retained primary synchronous operation on one API pod is a qualification minimum, not an observed load; mixed tests are additional. Two pods target near 100; three near 150; five characterize 250. 100 QPS is normal multi-pod qualification; 250 campaign/growth; 500 extreme stress; 1,000 optional breaking-point testing. Measure efficiency and downstream bottlenecks; no perfect-linear-scaling assumption. |
| Latency | Measure at the search ingress, including application processing and internal network, excluding the user's mobile Internet and UI rendering. Target P50 under 100–150 ms, P95 under 400 ms, P99 under 800 ms for admitted interactive requests. Report cache-hit, miss, degraded, and rejected traffic separately. |
| Availability | Proposed 99.9% monthly search success initially: a valid useful response within the contract, including safe lexical degradation. Optional feature availability and result completeness are separate SLIs. Never count a fabricated empty response as success during a search outage. |
| Freshness | Propose offer index visibility P95 ≤5 s and P99 ≤15 s after durable acceptance under normal load; source-to-acceptance lag is measured separately. A configurable 30 s maximum age for a verified current price/stock claim applies to the source coverage checkpoint, not merely the time the search service read its cache. |
| Ownership | Customer catalog owns commercial truth. Search owns its accepted projection and derived retrieval data; checkout owns final price, inventory reservation, and payment. Search never writes predicted categories back silently. |
| Integration | Preserve existing GeneralData/Catalog Searchia caller contracts where practical; translate behind both independent adapters to the platform's versioned HTTPS JSON API. Keep existing backend hydration responsibilities. Customer-specific source connectors translate into public canonical ingestion APIs. Core has no customer database or event-bus connection; query compatibility adapters retain current backend hydration. |
| Locale | Persian first, mixed Persian/English, explicit locale, market, currency, and delivery context. Initial IRR integer monetary amounts; display in toman only through an explicit tenant conversion policy. Never guess the unit of an unlabeled budget. |
| Deployment | Single region, preferably three independent failure domains. Platform-operated Kubernetes/storage are deployment options independent of customer infrastructure; plain container/VM deployment remains possible. No customer broker is required. Cross-region active/active is deferred. |
| Updates | Producer supplies monotonic versions and snapshot/checkpoint semantics. Update rate, offer fan-out, document lengths, and image count are unknown inputs to Phase 0. |
| Privacy | Pseudonymous identifiers and bounded retention; optional user history requires an agreed purpose and preference/consent contract. No customer PII is needed in the search index. |

Distinguish a service objective from a contractual SLA. The targets above become contractual only after the measurement boundary, client deadlines, maintenance policy, and error budget are agreed. A 2M-document count alone cannot establish an end-to-end latency promise.

For the availability denominator, an **eligible request** is valid offered traffic within its contracted tenant quota, whether admitted or not. Capacity-induced rejection, timeout, mandatory-backend failure, and inability to fulfill a required freshness contract count as failures. Invalid, unauthorized, and genuinely over-quota requests are excluded and still reported. This prevents admission control from artificially improving the availability SLO. Measure latency on successful requests alongside failure/timeout histograms and completion rates; success latency alone cannot establish service health.

## 3. Search Quality Goals

The first ranking obligation is matching intent and explicit constraints. Next come trustworthy availability, useful diversity, and behavioral improvements. Revenue is an experiment outcome, not permission to rank an irrelevant item first.

Maintain graded judgments on a stratified Persian benchmark: head/torso/tail queries; exact SKU/model; title/brand; mixed scripts; aliases/Finglish; misspellings; broad category; attribute/budget; rare categories; negative constraints; semantic paraphrases; and unanswerable queries. Evaluate new items and anonymous users separately so improvements cannot hide cold-start regressions.

Judge product relevance on 0–3 grades, separately recording attribute contradiction, wrong category, and offer eligibility. NDCG@10 is the primary ordering metric; Recall@100/300 tests the candidate generators; MRR tests navigational queries. Report correction precision and destructive-correction rate, category recall and calibration, and false-positive rate on unanswerable queries. Human labels take priority over raw clicks as relevance truth.

Use a monotonic policy: hard constraints first; trustworthy relevance next; bounded business, behavior, session, and user contributions last. A blue Pentel pen is not a satisfactory answer to an explicit red-pen filter. A query-inferred color of uncertain meaning may remain a soft signal with an exposed interpretation. Requests with no relevant result should communicate that rather than inflate apparent coverage with recommendations.

## 4. Recommended Technology Stack

Use **one self-hosted OpenSearch cluster** for lexical and vector retrieval. Use BM25 over explicitly mapped Persian, mixed-language, and identifier fields, plus a Lucene HNSW vector field containing one 384-dimensional text embedding per sellable variant. Perform bounded candidate fusion and final ranking in a Python search application. Product embeddings are prepared asynchronously. Keep query embedding inference in a separate CPU process with a bounded queue; at the minimum topology this process shares an application host with reserved CPU resources. It never shares the search JVM heap or performs synchronous product/image inference.

OpenSearch supplies configurable analyzers, distributed indexing, replicas, filters, and vector retrieval under Apache 2.0. Its Persian analyzer is a useful foundation, not the complete Persian ecommerce pipeline: brand aliases, Finglish, keyboard correction, product identifiers, and conservative query expansion remain platform responsibilities. OpenSearch documents efficient filtering within Lucene HNSW queries, which avoids relying exclusively on post-filtering a globally retrieved vector list. [OpenSearch licensing](https://opensearch.org/faq/), [Persian analyzer](https://docs.opensearch.org/latest/analyzers/language-analyzers/persian/), [efficient k-NN filtering](https://docs.opensearch.org/latest/vector-search/filter-search-knn/efficient-knn-filtering/).

| Choice | Purpose and why selected | Resource/operating characteristics | Failure and alternatives | Timing |
|---|---|---|---|---|
| OpenSearch with Lucene BM25 + HNSW | One indexed document, one filter schema, one replica/cutover strategy; tunable Persian fields, lexical recall, CPU ANN, later image vector field | Stateful; JVM heap, page cache, NVMe; shards and merge behavior need operations ownership | Cluster failure affects both retrieval branches; snapshots and replay recover it. Separate Qdrant is justified only by measured vector isolation/scaling needs | Production foundation; vectors enabled after quality/performance gate |
| Python, FastAPI/Pydantic, OpenSearch client | Independent API and modular query/ranking/ingestion code; clean HTTP boundary to .NET | Stateless API, asynchronous I/O; native inference kernels run outside the event loop; no microservice for every ranking stage | Multiple replicas; .NET is a valid implementation alternative if staffing changes, not an integration requirement | V1 |
| PostgreSQL owned by search platform | Durable normalized catalog projection, offers, source versions, tombstones, inbox/outbox, configuration history, job leases, aggregate feature snapshots | Stateful; transactions simplify idempotency and publication recovery; narrow indexed tables and pooled connections | Primary plus standby; unavailable writes return retryable errors and retain external offsets; serving uses index and last-known-good configuration. Existing MySQL can implement the boundary but PostgreSQL is the selected store | V1 |
| Platform-owned durable work transport | Canonical API acceptance writes PostgreSQL inbox/projection/outbox; optional internal Kafka for measured scale | Customer-bus consumption and database reads occur only in external connectors | Durable retry/replay behind public receipts; internal transport cannot change canonical customer contracts | API-first V1; internal bus optional |
| Redis Open Source, used optionally | Candidate IDs, query embeddings, session features and hot offer projection reduce repeated CPU/IO work | Memory capped; bounded keys; cache entries reconstructible; separate freshness policy for offers | Fail open to uncached retrieval and authoritative search-owned offer store, with rate limits. In-process caches suffice initially; Valkey is a replacement candidate after compatibility checks | Recommended at production traffic, never required for correctness |
| multilingual-e5-small and ONNX Runtime CPU | Initial multilingual retrieval baseline with manageable vector footprint and local inference | 384 dimensions; offline batch document inference, short query inputs, capped native thread pools; quantization must pass relevance tests | Timeout/overload skips semantics; alternative multilingual models compete on Persian judgments and core-ms per query | Hybrid phase |
| Python batch workers, Parquet/object storage, PostgreSQL aggregates | Durable behavioral history and reproducible feature/model computation without an analytics cluster | Batch IO and bounded group-by processing; workers scale independently and run off-peak | Retain raw events and replay; stale aggregates fall back to base relevance. Add ClickHouse only when measured analytics volume/interactive needs justify it | Events in V1; learned features later |
| Containers on existing Kubernetes | Deployment, resource reservations, restart, rollout, anti-affinity and secrets integrate with the existing environment | Reuse current control plane; StatefulSets/PVs for state; capacity includes requests and memory beyond JVM | VM/systemd/container deployment is valid for a customer without Kubernetes; no need to build Kubernetes solely for search | V1 deployment |
| Existing metrics/log/tracing stack with OpenTelemetry | Stage traces, counters, lag, resource and relevance visibility | Bound label cardinality and sampling; separate telemetry retention from product index | Telemetry outage must not stop serving; buffer/drop explicitly and alert on missing data | V1 |

The model card describes a 12-layer, 384-dimensional model, includes Persian among its languages, declares MIT licensing, requires query/passage prefixes, and limits inputs to 512 tokens. That is capability evidence, not proof of Persian shopping relevance. Version and checksum the weights, tokenizer, pooling, normalization and exported graph. Model revision plus export revision identify one embedding space. A quantized export is a candidate model revision requiring parity validation, not an automatic free speedup. [Model card](https://huggingface.co/intfloat/multilingual-e5-small/raw/main/README.md), [ONNX Runtime quantization](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html).

Pin an evaluated OpenSearch release, matching plugins/client and runtime images after Phase 0 compatibility tests; do not deploy a floating latest tag. The design requires features already documented in Lucene HNSW and does not require an experimental ANN engine, proprietary plugin, managed model hosting, or paid tokens. Record an SBOM and the license of the exact distributions/model artifacts selected. Redis licenses differ by release: its official page lists Redis 8+ with an AGPLv3 option alongside other licenses; do not assume all Redis releases have the same license. [Redis licensing](https://redis.io/legal/licenses/).

The ML strategy is deliberately incremental:

| Capability | First method | Later method only if justified | Release requirement |
|---|---|---|---|
| Query understanding | Rules, typed parsing, dictionaries and script statistics | Small supervised entity/intent classifier | Preserve explicit constraints and expose uncertain interpretations |
| Query correction | Reviewed aliases plus vocabulary-constrained edit/layout candidates | Statistical noisy-channel or supervised correction | High correction precision and no destructive identifier changes |
| Text semantics | Pretrained multilingual embeddings, CPU inference | Domain adaptation with reviewed and bias-audited pairs | Persian relevance gain and measured CPU/ANN budget |
| Product categories | Supervised linear TF-IDF classifier plus rules | Embedding prototypes or trained encoder; image evidence later | Grouped-label validation, calibration, supplied category preserved |
| Query categories | Rules and embedding/keyword prototypes | Supervised query classifier with abstention | Recall-safe soft influence and calibrated category confidence |
| Behavioral ranking | Statistical smoothing, support thresholds and time decay | Bias-aware supervised tree LTR | Valid exposure/outcome joins and non-regressing relevance |
| Personalization | Interpretable session and decayed brand/category/price affinities | Learned user/item representation or ranker features | Optional, privacy-compatible, bounded within relevance tiers |
| Images | Paired CLIP-family embeddings; curated concept-label similarity and conservative foreground-color rules | Evaluated segmentation/detection or supervised attribute models | Variant linkage, calibrated visual precision and separate embedding space |

No unsupervised clustering or neural architecture is required just to satisfy a checklist. Clustering may later help reviewers discover aliases or category errors, but it cannot publish catalog truth or search rules without the specified validation.

## 5. Technology Alternatives & Trade-offs

The following assessment concerns this workload and team, not a universal engine ranking. No product is excluded because it cannot handle two million records; the decision is driven by Persian lexical control, ranking flexibility, HA, update behavior, free self-hosting, and operations together. For unselected engines, reliable hardware numbers require the same document/query/update benchmark; invented cross-engine QPS figures would obscure the choice.

| Option | Strengths relevant here | Cost, failure, and resource trade-off | Decision |
|---|---|---|---|
| **OpenSearch** | Lucene analyzers/BM25, filtered HNSW, explicit schema, replicas; one serving engine | JVM/segments/page-cache operations; price/offer updates rewrite documents and add vector/index merge work; shared failure domain | **Selected**; application performs fusion and explainable staged ranking. [Vector engines](https://docs.opensearch.org/latest/mappings/supported-field-types/knn-methods-engines/) |
| Elasticsearch | Similar Lucene capabilities and extensive ecosystem; a technically credible choice | Feature eligibility and exact distribution/source licensing must be checked. Free source has an AGPLv3 option since 2024; default distribution remains ELv2. Do not inaccurately describe all Elasticsearch as non-open-source | No sufficient workload advantage demonstrated over selected OpenSearch to prefer its licensing/feature packaging. [Elastic licensing FAQ](https://www.elastic.co/pricing/faq/licensing) |
| Meilisearch | Convenient typo handling, relevance rules and integrated semantic/hybrid search | Its sequential ranking rules differ from BM25-style programmable feature scoring. Official documentation places distributed replication/sharding in Enterprise Edition v1.37+; verify packaging instead of assuming a free HA cluster | Excellent simpler search candidate, but rejected for this no-paid-runtime, deeply configurable HA platform. [Ranking](https://www.meilisearch.com/docs/resources/internals/ranking), [replication/sharding](https://www.meilisearch.com/docs/resources/self_hosting/sharding/overview) |
| Typesense | Ecommerce-friendly filters, typo tolerance, hybrid vector queries and HA clustering | Search indexes are memory resident; RAM grows with searchable data. Persian-specific analysis and feature/ranking controls need a concrete acceptance test | Strong runner-up for simpler ranking requirements; choose OpenSearch for analyzer/ranking control. [Vector/hybrid search](https://typesense.org/docs/28.0/api/vector-search.html), [memory model](https://typesense.org/docs/guide/system-requirements.html), [HA](https://typesense.org/docs/guide/high-availability.html) |
| Vespa | Combines lexical and dense retrieval with expressive phased ranking and tensor features; compelling future sophisticated ranking | More schema/query/rank-profile learning and serving-platform expertise; its advantages are not needed to ship the initial staged ranker | Credible alternative if complex LTR/model serving becomes central; do not migrate without a demonstrated quality/cost win. [Hybrid retrieval and ranking](https://docs.vespa.ai/en/querying/nearest-neighbor-search-guide) |
| PostgreSQL FTS + pgvector | Fewest database products; SQL joins, transactions, HNSW/IVFFlat, native text ranking | Native FTS ranking differs from BM25; combining rich Persian lexical features and ANN at 500 QPS adds work and contention to the durable store. Approximate filtered scans need careful iterative-scan/query-plan tuning | PostgreSQL remains control/ingestion/offer storage, not primary search. Extension-based BM25 can be benchmarked later, without claiming all PostgreSQL text search is inadequate. [Native ranking](https://www.postgresql.org/docs/current/textsearch-controls.html), [pgvector filtering](https://github.com/pgvector/pgvector) |
| Qdrant | Focused dense/sparse vectors, named vectors, multi-stage fusion and filters; logical candidate for independent vector scale | Standalone vector role adds deployment, indexed filter duplication, change synchronization and result-version reconciliation alongside a lexical engine | Best split-engine fallback candidate if vector workloads outgrow the shared cluster; unnecessary V1 infrastructure. [Hybrid query API](https://qdrant.tech/documentation/search/hybrid-queries/) |
| Milvus | Large-scale vector infrastructure; current documentation also includes BM25 full-text retrieval | Disaggregated architecture introduces components and deployment decisions; Persian commerce lexical/ranking behavior still needs proof | More platform than this initial vector count warrants; do not incorrectly call it vector-only. [Architecture](https://milvus.io/docs/architecture_overview.md), [BM25](https://milvus.io/docs/bm25-function.md) |
| Weaviate self-hosted | Built-in BM25/BM25F + vectors with configurable hybrid fusion | Valid one-engine contender, but Persian analysis and advanced commerce ranking still require workload validation and custom policy code | OpenSearch offers the preferred lexical tuning foundation; no unsupported claim that Weaviate needs paid embedding APIs. [Hybrid search](https://docs.weaviate.io/weaviate/concepts/search/hybrid-search) |
| FAISS library | Efficient CPU/GPU exact/ANN implementations; useful offline ground truth and retrieval experiments | Not a replicated search service: application must own filter semantics, persistence lifecycle, concurrency, deletes, distribution, recovery and API; model memory does not equal whole-service memory | Use offline for ANN quality checks if useful; do not build a new vector database around it in V1. [FAISS index structures](https://github.com/facebookresearch/faiss/wiki/Faiss-indexes) |
| Custom inverted index / direct Lucene or Tantivy | Maximum control and potentially lean serving for a narrow problem | Team inherits replication, segment management, filtering, recovery, schema migration and operational tooling; engineering risk dominates any unproven RAM saving | Reject a bespoke engine. Lucene is a library already packaged into the selected service. [Lucene core](https://lucene.apache.org/core/) |
| Separate lexical engine + vector engine | Independent ANN memory/CPU and failure isolation; vector-only outages can preserve healthy lexical infrastructure | Two index generations, two replay/cutover procedures, stale-filter mismatches, extra network/fan-out and operations; increases baseline stateful topology | Postpone. Split only after measured vector CPU/merge contention or multimodal scale prevents the single engine from meeting cost/latency gates |

**One engine decision and its limits.** Keep lexical and text-vector fields in the same versioned product document. Both retrieval branches apply the same tenant, status, explicit category and offer constraints. Application-side fusion makes feature weights and explanations independent of a particular hybrid query plugin and supports branch timeouts. A semantic timeout can fall back to lexical; an OpenSearch cluster outage cannot. One cluster therefore provides fewer failure modes to operate but does not provide complete infrastructure isolation between optional and mandatory retrieval.

Use fixed ANN concurrency limits and priority for lexical retrieval; skip ANN during overload, and throttle indexing before starving queries. Normalized candidate IDs contain the document generation/version, so they can be revalidated. A future split remains possible behind the retrieval interface, but it is a deliberate architecture change with dual-write/reconciliation costs, not a toggle with no consequences.

Frequent offer writes are the most important reason to challenge a unified product-vector document. A price/stock update that changes an indexed product document causes Lucene document replacement and segment/graph churn even when the stored text embedding is unchanged. Coalesce offer updates for at most the agreed freshness window, initially at most one second; immediately update the durable offer projection. Benchmark realistic hot-item distributions, not just uniformly random updates. If sustained churn makes index freshness or search P95 fail, first reduce unnecessary updates and tune refresh/bulk schedules, then benchmark a separate offer index or separate vector index. Offer filtering/join semantics must be redesigned explicitly before splitting; do not trade write savings for incorrect price/stock filters.

## 6. High-Level Architecture

**R03 operating constraint:** current backend callers retain their controller/handler/service flow into the two compatibility adapters. No search-specific logic moves into QuickCommerce, and no unrelated service directly depends on retrieval or inference infrastructure. Prefer no caller change, then localized adapter/configuration changes. Any above-adapter proposal must name the unsupported requirement, failure without change, exact affected callers and why translation cannot reasonably avoid it. The native platform remains independently deployable and horizontally scalable; future consumers may use its versioned API directly.

**Current integration, confirmed by the supplied report:** Client → QuickCommerce Gateway/BFF → GeneralData Web API → Searchia handler → GeneralData `ISearchiaService` → Searchia. The BFF calls GeneralData, with distributed runtime provider selection. Catalog has a separate `ISearchiaService` for admin product/matching/image flows. Production provider selection is still unverified. Preserve these caller boundaries and translate behind each adapter; the synchronous path below describes the new platform after that boundary. See the [source and contract record](p0/REPLACEMENT_SCOPE.md).

The synchronous path is: ingress → authentication and admission → immutable request configuration → query understanding → shared candidate cache → parallel lexical/semantic retrieval on a cache miss → fusion → bulk feature/offer enrichment → ranking → deduplication/diversity → final eligibility check → response. Offer enrichment happens before scoring when needed, and validation is repeated for final results if its validity window has expired. No per-result remote call is allowed.

The asynchronous path is: producer API/event → durable acceptance → service-owned catalog projection and outbox → indexing workers → OpenSearch. Separate outbox jobs update derived caches, text features, category predictions, and image features. Batch behavioral processing builds bounded feature snapshots, then publishes versioned snapshots to online consumers. Config and model artifacts are loaded ahead of requests.

| Boundary | Owns | Explicitly does not own |
|---|---|---|
| External customer source connector | Customer schema/bus/database credentials, ID/domain/version translation, source export and reconciliation; pushes public canonical APIs | Core storage/index/ranking internals; bypassing canonical validation |
| Existing GeneralData and Catalog search adapters | Independent caller-contract compatibility: ordered IDs, grouping, totals/facets, tokens, null/errors and matching semantics; translation to new platform, with existing handlers retaining hydration | A mandatory global backend interface refactor or Searchia wire clone |
| Python search application | Public API, typed query plan, correction policy, fusion, ranking, feature assembly, debug trace | Customer database joins, online image inference |
| Ingestion/indexing workload | Validation, durable versions, tombstones, projection, retries, reindex checkpoints | Synchronous search availability |
| OpenSearch | Analyzed fields, BM25, filtered ANN, aggregations, stable engine pagination | Customer truth, personalization identity, model training |
| Control plane | Config drafts/releases/audits, knowledge rules, model manifests, experiments | A synchronous dependency for every query |
| Offline workers | Embeddings, category learning, analytics, later vision/LTR | An availability dependency for lexical search |

Every stored key and request context includes tenant identity. Core supports multiple tenants from the first design even when only Tapsi is initially provisioned. Minimum tenant/source registration, scoped credentials, revocation and isolation are required; provisioning may initially be manual/configuration-driven. Platform configuration resolves indexes and policies; callers cannot choose physical indexes. Billing and elaborate onboarding UI remain deferred, not tenant correctness. A backend abstraction describes candidate IDs, scores, evidence, filters, and watermarks. Avoid a lowest-common-denominator query language; preserve engine capabilities behind that boundary and record portability costs honestly.

## 7. Data Model

**Task 08 index freeze:** [canonical search/index contract](p0/SEARCH_INDEX_CONTRACT.md) governs the concrete lexical document, strict mappings, offer-correlated filters/sorts/facets, grouping and snapshot count semantics. Its [acceptance cases](p0/TASK08_INDEX_ACCEPTANCE.md) precede benchmark qualification. Task 05 compatibility and Task 07 durable boundaries are unchanged.

**Task 07 freeze:** the [canonical contract](p0/CANONICAL_INGESTION_CONTRACT.md), [two-source validation](p0/TASK07_CANONICAL_VALIDATION.md) and [durable projection boundary](p0/INGESTION_PROJECTION_BOUNDARY.md) govern identity, ownership, incarnations, inventory references and snapshot concurrency. The table below is a summary, not customer-derived DDL.

Store four kinds of data independently: authoritative accepted catalog state; rebuildable search documents; versioned derived model/behavior features; and append-only bounded-retention events. The service-owned PostgreSQL projection makes reindexing and replay independent of the customer database. It contains the fields needed by search, not a wholesale copy of the commerce database.

| Entity | Key and essential fields | Persistence / indexing |
|---|---|---|
| Catalog item | tenant, opaque item_id, optional group_id, accepted domain revision, title, descriptions, identifiers, brand, typed attributes, categories, lifecycle | PostgreSQL canonical accepted projection; OpenSearch retrieval document |
| Offer | tenant, offer_id, item_id, optional seller/source-party identity, market, pricing/commercial state, inventory scope/ref, optional source version, accepted revision, validity/coverage | PostgreSQL current projection; Redis derived mirror; bounded nested index fields when multiple offers exist |
| Inventory state | tenant, inventory_id, incarnation, availability, optional quantity/unit, observation coverage | PostgreSQL owned domain; explicitly referenced by offers; no implicit seller stock sharing |
| Group | tenant, optional group_id, incarnation, lifecycle, presentation metadata | PostgreSQL canonical identity; no ownership of item lifecycle |
| Category | tenant, category_id, parent_id, path IDs, localized names, aliases, ancestor IDs, taxonomy version, status | PostgreSQL; 2K-node in-process graph; denormalized paths in item documents |
| Derived feature | tenant, entity_id, input hash, model/artifact digest, feature schema, calculated_at, confidence, provenance | PostgreSQL metadata and object storage artifacts; selected fields in OpenSearch/online feature snapshot |
| Ingestion state | tenant, source_id, entity domain/key, ordering mode, optional source version, expected/accepted revision, payload hash, event_id, projection_revision, accepted_at, outcome | PostgreSQL unique constraints, inbox/outbox, tombstones and reconciliation checkpoints |
| Behavior aggregate | tenant, time bucket, item/category/query key, impressions/examinations/clicks/carts/net purchases, support, decayed scores, feature version | Hour/day aggregates in PostgreSQL; compact serving snapshots; raw events in object storage |
| Configuration | tenant/scope, immutable revision, parent revision, schema, environment, audit, activation state | PostgreSQL plus signed/hashed compiled artifacts cached in-process |

One retrieval document represents a canonical independently searchable item: a standalone SKU, variant or configured customer unit. Optional `group_id` relates items; no parent hierarchy is required. Each item may have zero-to-many seller offers/commercial states. Source table cardinality does not constrain Core. Bound indexed offer fan-out operationally and retain canonical identity/cardinality independently of internal index layout. If offers are multiple, use nested offers so seller, stock, location, and price predicates apply to the **same offer**; independently matching flattened arrays is incorrect. Choose the best eligible current offer for display. Do not store every seller description or user event in the index. A large marketplace offer fan-out triggers a separate offer projection/index design after measurement, not an unbounded nested array.

The following is a synthetic grouped-item lexical document from the Task 08 reference fixtures, not a customer schema or production record. Standalone items omit group identity and use singleton group keys. Later vectors require a new compatible generation and pinned model/mapping; the initial lexical mapping has no vector placeholders.

```json
{
  "schema_version": "item-search-v1",
  "tenant_id": "t-a",
  "item_id": "a:101",
  "incarnation": 1,
  "projection_revision": 10,
  "lifecycle": "active",
  "searchable": true,
  "group_key": "G5:a:g10",
  "grouping_revision": "group-v1",
  "title": "خودکار قرمز",
  "description": "Synthetic contract fixture",
  "brand_id": "brand-1",
  "brand_name": "Example",
  "category_ids": [
    "stationery"
  ],
  "category_ancestor_ids": [
    "stationery",
    "catalog"
  ],
  "category_labels": [
    "Stationery"
  ],
  "identifiers_exact": [
    "a:101"
  ],
  "identifiers_normalized": [
    "a:101"
  ],
  "attributes": [
    {
      "key": "color",
      "kind": "categorical",
      "value_ids": [
        "red"
      ],
      "value_labels": [
        "Red"
      ]
    }
  ],
  "offers": [
    {
      "offer_id": "a:o101:7",
      "incarnation": 1,
      "seller_id": "a:s7",
      "market": "market-1",
      "lifecycle": "active",
      "commercial_eligible": true,
      "price_amount": 150000,
      "currency": "IRR",
      "amount_scale": 0,
      "commercial_revision": 2,
      "commercial_valid_from": "2026-09-12T00:00:00Z",
      "commercial_valid_until": "2026-09-13T00:00:00Z",
      "commercial_verified_until": "2026-09-12T10:00:30Z",
      "inventory_id": "a:o101:7:inventory",
      "inventory_incarnation": 1,
      "inventory_revision": 3,
      "stock_state": "in_stock",
      "quantity": "4",
      "quantity_unit": "each",
      "stock_verified_until": "2026-09-12T10:00:30Z",
      "service_area_ids": [
        "area-1"
      ],
      "payment_methods": [
        "card",
        "pay_later"
      ],
      "delivery_methods": [
        "shipping",
        "pickup"
      ],
      "condition_codes": [
        "new"
      ],
      "delivery_minutes": 45,
      "discount_bps": 0
    }
  ],
  "created_at": "2026-09-01T00:00:00Z",
  "assembled_at": "2026-09-12T10:00:00Z",
  "normalizer_revision": "norm-v1",
  "feature_revision": "none",
  "content_hash": "synthetic-content-a:101",
  "dependency_manifest": {
    "item_incarnation": 1,
    "content_revision": 1
  },
  "group_id": "a:g10",
  "group_incarnation": 1,
  "projection_hash": "7b1d2810879afa620430bed67c7280e677c33aa86f5ca48464ee61fc831cf12e"
}
```

Keyword/doc-value fields cover tenant, IDs, availability, currency, market, brand, category ancestry, and allowlisted facet attributes. Numeric/date fields cover price, dimensions, ranking aggregates, and freshness. Text fields have raw/exact and analyzed forms where useful. Store display fields in `_source`; omit vector arrays from normal API responses. Use fixed typed attribute definitions and limits on count/value length; reject uncontrolled dynamic mappings. Description length is capped for indexing and a shorter content recipe feeds embeddings. Sparse business metrics need not be copied into every field variant.

The category tree has a single parent per category in V1; product membership may be multiple. Validate cycles, missing parents, cross-tenant references, and depth limits. Store ancestor paths in documents for efficient subtree filters. Compute descendants in the small graph rather than copying every descendant into every item. Category aliases, keyword lists, embedding references, query associations, and category-level behavioral counts live in category/knowledge tables, not recursively expanded into every document. Reparenting produces a taxonomy revision and a resumable fan-out update. Deletion either reparents affected products under an explicit rule or marks the category inactive; it never silently drops the products.

## 8. Catalog Ingestion

The only customer ingestion boundary is the public authenticated canonical API. External connectors consume customer events/webhooks, read approved databases/APIs/exports and map them before calling it. Core has no customer credentials, native broker consumers, CAP parser or customer event/type handlers. Customer transport/database changes require connector changes only. Platform-internal queues, if used, carry canonical accepted work and are not integration surfaces.

Acceptance authenticates tenant/source ownership, validates schema/mode, deduplicates and applies the declared concurrency policy. It durably commits accepted domain state, platform revisions and outbox work in one transaction before returning `202` with a receipt. This means durable acceptance, not search visibility. Track accepted, projected, indexed, visible, derived-pending, rejected/conflict and quarantined outcomes separately. A connector acknowledges its native source message only after the required platform receipt is durable; this acknowledgement logic is outside Core.

Illustrative full commercial replacement for an existing offer registered in monotonic-version mode (other modes may omit source_version). Its item/seller relationship was established at creation; stock is supplied through its separately authorized inventory entity/reference, not this commercial payload:

```json
{
  "schema_version": "1.0",
  "event_id": "evt-01842-offer-492",
  "tenant_id": "tenant-a",
  "source_id": "catalog-connector-1",
  "entity_type": "offer",
  "entity_id": "offer-492",
  "item_id": "sku-bl77-red",
  "domain": "commercial",
  "operation": "replace",
  "incarnation": 1,
  "authority_generation": 1,
  "scope_epoch": 1,
  "source_epoch": "catalog-1",
  "source_version": 941,
  "occurred_at": "2026-09-06T07:30:00Z",
  "payload": {
    "price_amount": 1850000,
    "currency": "IRR",
    "amount_scale": 0,
    "eligible": true,
    "market": "ir",
    "seller_id": "seller-12"
  }
}
```

Canonical operations cover item/group/offer/inventory/category/image create, owned-domain replace, preconditioned patch, visibility state, delete and explicit recreate, plus snapshot/coverage operations. Task 07 requires lifecycle/head and incarnation fencing; patches have field masks and exact base revisions. Snapshot publication compares captured scope epochs/mutation revisions and conflicts on intervening writes; it never silently overwrites live state. The durable acceptance transaction is atomic within bounded admitted scopes; index visibility remains eventual. `Product`, `ProductPricing`, `InventoryItem`, concrete publish/unpublish event names and CAP headers are Tapsi connector inputs only. The API uses canonical meanings; it does not register customer event-name aliases. IDs are opaque strings scoped by tenant/source mapping. Optional `group_id` and zero-to-many offers support standalone and marketplace customers.

Register authoritative ownership per tenant/source/entity/domain. Transport is not authority. Multiple sources must own separate domains or resolve conflicting truth outside Core; version numbers from different authorities cannot establish a winner. An event ID is a deduplication key, not a chronological version. One native source event fan-out uses deterministic per-mutation IDs, preserving idempotency without conflicting payloads.

Ordering is explicit rather than universally requiring a customer aggregate version:

1. **Native monotonic mode:** source_version is comparable only within its declared entity/domain/epoch. Equal version/equal payload is duplicate, equal/different is conflict, lower is stale. Full domain replacement may supersede gaps with reconciliation; patches require a matching base. Native opaque ETags or arbitrary message IDs are not numeric ordering.
2. **Platform-revision CAS/refresh-reconcile mode:** a source without monotonic versions omits source_version and supplies an expected platform domain revision. The connector serializes authoritative refresh/reconciliation, resolves conflicts by re-reading and avoids replaying stale partial webhook payloads as current truth. CAS prevents lost platform writes but does not prove the source's temporal order. If authoritative refresh/order is unavailable, declare weaker coverage and reconcile; strict freshness claims must degrade rather than be fabricated.
3. **Snapshot-only mode:** connectors stage scoped canonical chunks/manifests and publish a verified complete generation. Platform publication is fenced/serialized, with observation age/coverage declared by the connector. A later upload cannot by itself prove a newer source snapshot. Partial or failed imports never imply deletion of absent entities.
4. **All modes:** Core allocates monotonically increasing domain and assembled item projection revisions under transactional serialization. Workers index only the latest assembled view; they never compare independent price/stock/source sequences as one total order. Derivation uses input-hash/model compare-and-set, with deletion checks before publication.

Same `(tenant, source_id, event_id)` with the same payload hash returns the original outcome; a different payload conflicts. Retain durable tombstones and epoch/incarnation fencing appropriate to each mode so old events/snapshots cannot resurrect deletions. Visibility-state changes are distinct from removal. Re-creation is explicit, not an accidental late upsert. OpenSearch uses the platform projection revision for external version comparisons, never an assumed Tapsi AggregateVersion. [OpenSearch external versioning](https://docs.opensearch.org/latest/api-reference/document-apis/index-document/).

Indexing and asynchronous work drain platform-owned durable outbox/leases. An optional platform-owned internal bus can distribute this work at measured scale; source Kafka/RabbitMQ/CAP brokers remain outside. No customer broker is required for ingestion, recovery, behavior collection or reindexing. Native offsets/checkpoints are connector-owned and may cross only as opaque declared coverage evidence, not executable Core bus configuration.

**Bootstrap:** the connector reads an approved source and creates a tenant/source/domain-scoped snapshot operation, pushes hashed/count-checked canonical chunks, and completes/publishes a manifest. Core finalizes only a validated complete authoritative scope; partial exports cannot delete unseen live items. The connector bridges concurrent source updates using native replay/checkpoints where available or serialized snapshot/refresh/reconciliation otherwise. Core rebuilds solely from its accepted projection and internal history. No Core source-database export, direct CDC or source-bus replay is required.

A coverage assertion must describe the state actually observed/applied, including deletion scope. A liveness ping proves neither source completeness nor stock freshness. Sources unable to prove strict progress remain ingestible, but expired/unknown commercial claims are labeled/suppressed under endpoint policy. Source refresh occurs in the connector and is pushed through ingestion; Core does not call a customer database to validate a query. Public receipt/snapshot/coverage details and the different-customer acceptance matrix are defined in the [canonical contract](p0/CANONICAL_INGESTION_CONTRACT.md).

## 9. Indexing Architecture

Task 08 writes full documents with strict external platform projection revisions, including same-ID compact tombstone documents through the lifetime of live/rollback generations. Equal-version retries verify identity/hash; physical deletion is not the sole resurrection fence.

Incremental work is assembled from the current canonical projection, analyzed, enriched with available valid derived features, and bulk-written using its projection revision. Missing embeddings do not delay lexical visibility. Batch sizes are bounded by bytes and count; tune initially around 250–1,000 documents/bulk, with separate priority lanes for stock/deletion, normal metadata, and low-priority backfills. Coalesce repeated changes for the same item for at most one second under the offer freshness target. Acknowledged indexing is distinct from search refresh visibility; maintain refresh-confirmed progress watermarks, not just broker consumed offsets.

For a registered ordered stream, coverage tracking represents a **contiguous completed prefix of its declared canonical sequence**, retaining holes. CAS/reconciliation and snapshot sources track accepted revisions, publication generations and declared observation coverage instead; no native partition is mandatory. An unordered maximum offset is not proof of freshness. If source domains share an index document, the document retains each source version as well as the internal projection revision. Visibility probes compare selected known versions through search. Publish effective stale age from producer coverage through accepted/projected/index-visible checkpoints; refresh time alone cannot identify upstream lag.

OpenSearch document updates can rewrite document/vector index structures; frequent price/stock changes therefore cost more than a tiny scalar database update. Limit included offer fields, coalesce safely, and benchmark realistic update rates while serving. Initially accept this cost to keep a single retrieval engine. If updates cause sustained merge pressure or freshness/latency misses at measured loads, first tune bulk/refresh settings and isolate indexer CPU; then consider separating volatile offers or vector retrieval behind the existing interfaces. Do not claim Redis hydration solves candidate completeness.

Full builds use blue/green generations such as `tenant-a-items-g0001` and `g0002`. A release manifest pins document schema, analyzer/normalizer, taxonomy basis, embedding model/dimension/content recipe, query model artifact, and compatible ranking/config versions. The serving request pins a physical generation from this manifest; an alias is an operational pointer, not permission to mix a new query encoder with an old vector index.

Rebuild protocol:

1. Register a new generation and a replay starting checkpoint before the snapshot. Export a consistent service-owned canonical projection snapshot. Customer bootstrap/export happens only in a connector via the public snapshot API. Keep enough event/outbox history to cover the build and rollback window.
2. Bulk-load the snapshot with stored projection revisions and checkpoint completed ranges. Workers resume from durable checkpoints, avoiding duplicate GPU work with content-addressed embeddings. Use separate resource quotas so reindexing cannot exhaust serving nodes.
3. Replay changes from the captured checkpoint into the new generation. A replay older than the snapshot is harmless because projection revisions and tombstones reject stale writes. If connector input lacks a consistent snapshot/change handoff, use its declared refresh/reconciliation or fenced snapshot publication protocol before claiming freshness; Core does not pause/query the customer database itself.
4. Continue feeding both generations, using each generation's analyzer and model pipeline. Compare counts, missing/deleted IDs, per-domain revision checksums, mode-appropriate coverage checkpoints, facet correctness, golden queries, and offline relevance. Warm query/model caches and ANN pages at a controlled rate.
5. Verify fresh coverage and model completeness, then atomically publish a compatible serving manifest. Swap engine aliases in one alias operation for operational tools. Requests already holding the old manifest finish on the old generation; do not demand a cross-system atomic transaction between config and aliases.
6. Canary the new generation, then route all new requests. Keep the old generation current for an initial 48-hour rollback window and until live cursor TTLs expire. Roll back by republishing the old manifest; if the old generation fell behind, catch it up before returning traffic. Release old data only after audited checks and retention approval.

Budget for both generations, replicas, temporary segments, snapshot storage, and potentially both query-model artifacts. Embedding migrations never compare cross-version vectors. Analyzer changes require rebuilds; query-time weight/knowledge changes generally do not. Category prediction, rankers, and vision features follow the same model manifest/canary/rollback rules, although a ranker-only migration need not reindex.

## 10. Query Understanding

A typed query plan separates raw input, safe normalization, alternative interpretations, explicit filters, inferred soft constraints, entities, intent, language/script evidence, category candidates, and confidence. The plan records rule/model versions and transformations. It is usable without an LLM.

Processing order matters:

1. Authenticate and apply limits: initially ≤256 Unicode characters, ≤32 meaningful tokens, bounded filter/facet count. Reject excessive bodies and pathological inputs; offer a structured error rather than silently truncating a model identifier. Keep the original query for authorized short-retention debugging.
2. Decode Unicode, normalize safe character variants and whitespace, remove forbidden controls from retrieval text, and retain a reversible transformation record. Detect protected spans such as model codes, units, decimals, hyphenated standards, quoted phrases, and brand names before aggressive changes.
3. Segment mixed scripts; identify exact SKUs/GTINs, brands, known product phrases, and typed attribute/unit expressions. Parse explicit structured filters directly. Explicit natural-language constraints require high-confidence parsing; ambiguities remain exposed interpretations.
4. Classify intent with rules and statistics: identifier lookup, product/category search, attribute search, informational/unsupported, empty/browse, or ambiguous. Predict categories from this safe representation, using locally loaded models.
5. Build the original lexical plan plus approved contextual aliases. Generate bounded alternatives for corrections, keyboard layout, morphology, and transliteration; select at most two high-value alternatives. A correction candidate needs catalog/query vocabulary support and must preserve protected entities/numbers.
6. Embed the safe query representation, including high-confidence canonical brand aliases where evaluated. Do not concatenate every speculative synonym into the embedding. Dispatch retrieval under a common deadline.
7. Use returned evidence to decide whether one bounded fallback round is warranted. Preserve the original query in the response, and expose any applied correction.

An allowlisted parser handles colors, dimensions, units, negation, category, brand, and simple budget phrases. For "black wireless mechanical keyboard under X", extract product type and attributes only when recognized in that category schema. An unknown X or missing currency prompts clarification. The platform promises structured search, not general natural-language reasoning. Unsupported clauses are returned in `unparsed_constraints` instead of quietly ignored.

## 11. Persian Search Architecture

Use a versioned shared normalization specification and fixtures for both ingestion and query processing. OpenSearch provides Persian and Arabic normalization components, decimal-digit handling, and a Persian analyzer. Customize the field analyzers because broad default stopword removal and normalization may damage ecommerce identifiers and short phrases. NFC/ICU capabilities are available; ICU requires its plugin and a matched engine/plugin version. [Persian analyzer](https://docs.opensearch.org/latest/analyzers/language-analyzers/persian/), [ICU normalization](https://docs.opensearch.org/latest/analyzers/character-filters/icu-normalization/).

| Problem | Primary representation | Controlled alternative / safeguard |
|---|---|---|
| ي/ی and ك/ک | Canonical Persian ی and ک in shared normalized text | Raw display/identifier field retained; engine token normalizers must produce equivalent query/document tokens even if their internal canonical character differs. |
| Persian/Arabic/Latin digits | Convert digit values to ASCII for matching and typed parsing | Preserve raw string; decimal separator, thousands separator, magnitude and unit remain semantic. `۱۲۸GB` must not match `256GB` through normalization. |
| Unicode / copy-paste controls | NFC; normalize NBSP/whitespace; remove bidi formatting controls from retrieval text | Do not blanket NFKC/case-fold exact identifiers. Add a compatibility-folded recall field only after fixtures establish safe behavior. Escape controls in logs. |
| ZWNJ / نیم‌فاصله | Preserve canonical display; main tokenization treats ZWNJ as a word boundary | Add a compact compound alternative for known forms so `نوشت‌افزار`, `نوشت افزار`, `نوشتافزار` meet. Do not join every whitespace boundary globally. |
| Punctuation | Normalize quotation/dash variants; tokenize sentence punctuation | Protect `USB-C`, `C++`, `A52`, `0.7`, `20W`, `S24+`, and negative phrases; retain exact/compact identifier fields. |
| Arabic marks/tatweel | Remove decorative marks in a recall representation | Keep raw and strict forms; no indiscriminate merging of distinct letters or category terms. |
| Mixed Persian/English | Per-token script handling, lowercase Latin lexical fields | Preserve case-sensitive exact codes if catalog declares them; avoid English stemming of model/brand tokens. |
| Transliteration / Finglish | Curated brand/product aliases, e.g. `Pentel`, `پن تل`, approved spelling variants | Vocabulary-constrained transliteration candidates. Generic transliteration is ambiguous; keep original English/Finglish path and demand evidence. |
| Keyboard-layout mistakes | Map plausible keyboard sequences only as alternatives | Require substantial improvement in dictionary/entity coverage and calibrated correction confidence; never rewrite a valid model code. |
| Repeated characters / garbage | Detect implausible repetitions and non-content spans | Collapse only an alternative token, retaining valid brand words and codes; completely nonsensical input can remain unanswerable. |
| Typos | Edit distance 1 for plausible ≥4-character words | At most distance 2 for ≥7-character words in a fallback with sufficient support. Start with ≤20 expansions/token and two suspect tokens; tune on Persian fixtures. No fuzzy numbers/SKUs/short brands by default. |
| Plural / morphology | Conservative suffix alternatives such as category-appropriate ها/های forms | No universal aggressive stemming; retain full tokens, curated exceptions, and phrase meaning. |
| Abbreviations / colloquial words | Reviewed scoped vocabulary, unit and ecommerce phrase dictionaries | Low-confidence inferred mappings are boosts/suggestions; don't turn brand names into generic product classes. |

Maintain the knowledge layer in the control plane with rule ID, direction, equivalent/expansion/exclusion type, scope, locale, confidence, owner, provenance, review state, activation interval, and revision. For example `USB-C`, `Type-C`, `تایپ سی` may map to a canonical connector concept. `mobile`, `گوشی`, `تلفن همراه` is scoped to phone intent; `airpods` must not automatically mean all wireless headphones, because a brand-specific request is different.

V1 compiles reviewed multiword aliases into bounded phrase/entity query clauses so updates can activate with a config snapshot. It does not need to distribute mutable synonym files to every search node. If engine-side synonym analysis is later chosen, use query-time graph-aware handling for multiword aliases and test rollout compatibility; token graphs are meaningful for query phrase relationships. [OpenSearch synonym graph filter](https://docs.opensearch.org/latest/analyzers/token-filters/synonym-graph/).

Manual curation starts the dictionary. Reformulation and click/purchase pairs later suggest additions; ML suggestions enter a review queue. Validate expansions against a negative-query suite, prevent rule cycles and combinatorial fan-out, and version every release. Exclusion mappings encode contextual disambiguation or explicit user negation; they cannot become global product suppression by accident. Index-time word/analyzer changes require rebuilding; query-time knowledge changes use a new configuration/cache namespace.

Correction policy initially requires an estimated correct-interpretation probability ≥0.90 and a ≥0.15 advantage over the original for automatic replacement; these are calibration targets, not universal model-score thresholds. Between those bounds show "did you mean" or merge a limited alternative with provenance. Until enough labels exist, only reviewed equivalences auto-apply; statistical corrections remain suggestions. Report destructive correction rate on valid-query controls, not only recovery on intentionally misspelled queries.

## 12. Lexical Retrieval

Use OpenSearch/Lucene inverted indexes and BM25 with field-aware query boosts. Start with an exact identifier path, a high-precision title/brand/phrase path, and a broader analyzed title/category/attribute path. Require meaningful query-term coverage for multiword queries and allow only a measured relaxation in fallback. Phrase and brand/entity agreement are separate signals, not just duplicate copies of the same boosted text.

Initial **tuning values**, all config controlled:

| Field / signal | Relative weight / policy |
|---|---|
| Exact item/model/GTIN | Dedicated intent path; protected exact match, no fuzzy mutation |
| title / normalized title | 5.0; avoid counting identical raw and normalized matches twice |
| phrase match | Additive relevance evidence within bounded query scoring |
| brand canonical/approved alias | 3.0 when brand intent exists |
| structured searchable attributes | 3.0; explicit filters remain hard constraints |
| assigned category label/ancestry | 2.0; avoid broad ancestor text dominating |
| curated keywords/tags | 1.5 |
| description | 0.5; long seller text cannot dominate short exact titles |
| seller text | 0 by default; keyword seller filter supported |
| image-derived labels | Separate provenance/weight, off until validated |

Do not adopt BM25F by name if merely using field boosts. Begin with the engine's BM25 baseline and measured boosts; tune BM25 length normalization only on evidence. Explanations identify matching fields and query clauses.

Autocomplete is a separate endpoint and query profile: a small curated suggestion/title-prefix index with edge n-grams or completion, minimum useful prefix length, and aggressive expansion limits. Avoid full description n-grams and leading wildcard scans over 2M documents. Prefix/fuzzy expansion can become expensive, so cap terms/candidates and reserve it for suitable queries. [OpenSearch autocomplete trade-offs](https://docs.opensearch.org/latest/search-plugins/searching-data/autocomplete/).

For bounded reranking/hybrid sessions, default lexical top-K is 300 item IDs with compact match evidence, after tenant, deletion, catalog-policy, and explicit structured filters. Task 08 deterministic lexical/field-sort profiles operate on the declared full indexed match set and are not limited to that candidate pool. Facets come from a separately scoped engine aggregation over the defined lexical match set, not a pretend count of all semantic neighbors. Disjunctive facets deliberately remove their own facet filter while retaining other hard constraints; label whether counts are approximate and what data snapshot they represent.

## 13. Semantic Retrieval

Start with self-hosted `intfloat/multilingual-e5-small`, 384 dimensions, as the specific model to benchmark and adopt only if it clears Persian relevance and CPU gates. It uses `query:` and `passage:` prefixes, normalized embeddings, and a bounded input length; the model card describes multilingual coverage and warns about weaker low-resource performance. These are reasons to test Persian ecommerce, not assume it works well. Export a pinned artifact to ONNX Runtime, compare FP32 with calibrated INT8 on the target CPU, and validate ranking drift before quantization rollout. [Model card](https://huggingface.co/intfloat/multilingual-e5-small).

Document text recipe: canonical title, brand, compact assigned category labels, curated attributes, and a bounded useful description. Exclude price, stock counts, boilerplate, seller SEO repetition, and behavioral scores; those change independently and should not trigger embeddings. Truncate predictably by field priority, retaining product identifiers and key attributes. Deduplicate jobs by content hash plus model/tokenizer/recipe revision. Keep original English model names beside Persian labels to improve cross-script alignment.

The CPU query pool runs outside the async event loop, with fixed thread counts, a short bounded queue, optional microbatches only when they fit the latency budget, warmed models, and deadline cancellation. Cache embeddings by tenant policy, safe normalized query, locale, interpretation/normalizer revision, exact model digest, and content recipe. Approved identical query representations can share embeddings; approximate semantic cache reuse is disabled initially because nearby vectors may differ in color, negation, or model number.

Store one text vector per item in the same generation as its lexical document. Use Lucene HNSW with cosine similarity on normalized vectors, beginning with graph parameters such as M=16 and construction effort=128, verified against the pinned engine's supported controls. Runtime search effort is engine-specific: benchmark supported query candidate/oversampling parameters instead of assuming another backend's `ef_search` semantics apply. Start with 150 returned semantic candidates. For narrow filter subsets, benchmark exact vector scoring versus filtered ANN; exact scoring over millions is forbidden.

ANN retrieval must apply mandatory tenant, deletion, explicit category, offer, and attribute predicates inside retrieval where supported, followed by final current-state validation. Postfiltering only 150 global neighbors can destroy recall under restrictive filters. Measure Recall@K against exact search on representative subsets and filter selectivities. Missing or incompatible vectors cause lexical-only results for those items; report embedding coverage by category and age.

Do not train a new embedding model in V1. Later alternatives are evaluated through the same interface against latency, memory, language quality, and license requirements. Query and document encoders share one embedding space/version. A model migration creates a new generation or explicitly separate versioned field; never silently mix dimensions or use cosine similarity across models.

## 14. Hybrid Candidate Generation

Run lexical retrieval and the query-embedding→ANN branch in parallel under an absolute request deadline. Exact identifiers may skip semantic work. Candidate-cache hits bypass both branches but retain source evidence and require eligibility/freshness checks. The default miss retrieves lexical 300 plus semantic 150, deduplicates by item ID (≤450), and retains exact identifiers before truncating to at most 300 scoring candidates. A later visual branch returns up to 100 candidates within the same bounded total budget; it does not grow every downstream stage unboundedly.

Fuse candidate ranks with weighted Reciprocal Rank Fusion initially: `F(d) = Σ_g w_g / (60 + rank_g(d))`, absent branches contributing zero. Start lexical weight 1.0, text semantic 0.7, visual 0 until enabled; tune against judgments. RRF avoids directly adding unrelated BM25 and cosine scales. RRF score is neither a relevance probability nor sufficient evidence that a top ANN neighbor is relevant. Preserve each branch's raw score, rank, matching terms/entities, and model version for later ranking/confidence.

The query plan first applies hard constraints to each generator. After fusion, validate item/offer state, collect cheap relevance evidence, and reject contradictions. The ranker operates on that bounded eligible set. Inferred category boosts influence order; low-confidence category guesses never restrict every generator. A configured related-category branch always keeps the user's explicit category constraint unless the user chooses a visibly suggested broader search.

Fallback is **one budgeted second round**, not eight sequential network searches:

| Level | Action | Trust / stopping rule |
|---|---|---|
| 0 | Safe normalization, approved aliases, normal lexical+semantic | Stop if sufficient relevant candidates exist; a small result set can still be excellent. |
| 1 | Up to two plausible typo/layout/compound alternatives and contextual synonym expansions, batched into bounded queries | Original retained; reject identifier/number changes and unsupported expansions. |
| 2 | Remove inferred category preference; expand parent/child or related subtree and semantic search effort within configured caps | Never drop explicit budget, exclusion, availability, tenant, or user category filters. |
| 3 | Optional validated visual branch or a broader *suggestion* | Run only when enabled and time remains; do not consume the full latency budget to avoid an honest empty result. |
| Stop | Return trustworthy subset or clarification/no-match state | No evidence threshold met, alternatives disagree, remaining time insufficient, or quality would regress. |

In practice select the most promising Level 1–3 action from evidence; do not run all levels. Permit one extra retrieval only if roughly 100–120 ms remain; otherwise return safe results with suggested alternatives. Optional branches can be disabled immediately. User hard constraints never relax automatically.

Relevance confidence is separate from interpretation confidence and completeness/freshness. For each candidate estimate `P(human relevance grade >= 2 | term coverage, exact entities, phrase evidence, attribute contradictions, lexical/semantic agreement, calibrated similarity, correction confidence, category agreement)`. Train a small calibrated logistic model when labels exist; until then use an auditable ordinal rule gate and return `confidence_kind=heuristic`, not an unearned probability. Calibrate per query family where enough data exist, and validate with reliability plots, Brier score and unanswerable-query false acceptance. Popularity, stock, and user affinity cannot create relevance confidence.

Proposed calibrated decision policy: accept candidates with probability ≥0.65; require ≥0.80 plus adequate key-constraint evidence for a high-confidence top answer. Values must be tuned to judged precision. Answer confidence summarizes eligible top evidence and interpretation agreement; it is not the maximum cosine score. A meaningful query with no available item is `no_match`; nonsense or conflicting interpretations is `clarification_required`; a timed-out backend is `unavailable`/`partial`, not low relevance.

## 15. Category Intelligence

Implement **both** product-side and query-side predictors through distinct versioned interfaces. They share the taxonomy and training pipeline, not necessarily identical models.

Product-side V1 starts with rules/brand-attribute cues and a regularized linear classifier over word/character TF-IDF features trained on catalog-assigned categories. This is CPU-efficient and useful when labels are adequate. Compare it with cosine similarity to category prototypes formed from labeled product embeddings; use whichever adds measured value, or combine confidence-calibrated signals. Handle severe class imbalance with hierarchy-aware evaluation, per-class support thresholds, and parent fallback. Later supervised embedding-based models or image features are additions, not prerequisites.

Store predicted top three categories/path IDs, confidence, model/taxonomy version, input hash, and provenance separately from `assigned_category`. A high-confidence disagreement creates an admin review suggestion; it does not overwrite the supplied category. If no catalog category exists, a tenant policy may assign a *provisional search category* with a confidence threshold and clear provenance, while the original remains null. Retrain on reviewed/catalog labels and monitor mislabeled training data.

Query-side prediction begins with phrase/alias rules and category keyword/prototype similarity, followed by a small query classifier when judged/query-click evidence is sufficient. Keep inference in-process; reuse the query embedding if available rather than requiring a second neural model. Category embeddings are 2K small vectors that fit in memory, so no separate category-vector database is needed. A category model outage simply removes the boost.

| Setting | Initial policy |
|---|---|
| enabled / max candidates | true / 3 where model data exists; rules-only otherwise |
| soft boost threshold / cap | calibrated confidence ≥0.70, bounded category contribution ≤0.10 in normalized base relevance |
| hard predicted filter | Disabled by default; explicit user category filters always apply |
| optional hard-filter threshold | At least 0.98 **and** validated slice precision/recall; still retain an unfiltered lexical recall branch for inferred intent |
| ancestor expansion | Usually include the predicted subtree's parent for fallback, depth ≤1 |
| child expansion | Descendants of a predicted parent through ancestry filters, bounded by taxonomy |
| sibling expansion | Off by default; suggested/soft fallback only, top two related siblings |
| unavailable / uncertain | No prediction boost/filter; lexical+semantic continue |

The 0.98 number alone is insufficient: use calibrated held-out evidence, ambiguous-query controls, and a recall budget. If narrow retrieval has too few relevant items, remove inferred constraints before broad semantic expansion. Track product macro-F1, hierarchical distance, top-three recall, query category precision/recall, coverage, and calibration by category. Parent predictions are often more useful than false precision among 2K leaves.

## 16. Ranking Pipeline

| Stage | Size | Work and cost policy |
|---|---|---|
| Retrieval | 300 lexical + 150 semantic (later visual ≤100) | Index lookup/ANN; no model across the catalog during a request |
| Fusion and relevance evidence | ≤450 unique normally, capped to 300 | RRF plus exact/phrase/entity evidence; compact fields only |
| Eligibility and cheap ranking | ≤300 | Bulk current offer/feature lookup; vectorized/compiled numeric scoring, typed constraints, no N+1 RPC |
| Behavior/context/user adjustments | Top 100 | Smoothed time-decayed features, local session/profile snapshot, bounded boosts |
| Optional LTR | Top 100 | Small tree ranker in CPU process; only after feature logging and evaluation |
| Optional cross-encoder | Top 20–40 | Off by default; permit only if measured latency/quality trade-off wins; shed first under pressure |
| Grouping/diversity and final display | Default 20, API maximum 100 | Keep desired variants, cap excessive near-duplicates, hydrate/check selected offers and serialize |

V1 scoring uses explicit evidence tiers rather than a universal sum of raw scores. First reject hard-filter violations, deleted/banned items, and clear attribute/category contradictions. Exact identifier matches occupy a protected tier for identifier intent. Other candidates must pass a relevance gate. Within the same tier, calculate a normalized base-relevance score from configurable lexical evidence, calibrated semantic evidence, attribute/phrase agreement, and bounded category evidence. Initial relative weights (to tune) are lexical 0.55, semantic 0.25, attribute/phrase 0.10, category 0.10. If semantics are unavailable, use the lexical profile and its own thresholds; do not penalize all results by dropping a feature to zero without renormalization.

Add bounded signed contributions only within a relevant tier: global behavior ±0.08, freshness/context ±0.03, optional personalization ±0.05, curated merchandising ±0.03 on a 0–1 base scale. Missing behavior/profile contributes neutral zero. Caps are safe starting proposals, with a final combined adjustment cap ±0.12. A minimum relevance floor, protected exact-match tier, contradiction gates, and constrained near-tie movement together prevent popularity from defeating obvious relevance. Do not rely only on one numerical cap if base-score calibration changes. Paid placement, if ever added, needs an explicit separate labeled policy; it is off.

Use item ID as deterministic tie-breaker and record all feature/weight versions. A debug response identifies each tier, raw field evidence, normalized relevance components, behavior support/decay, user contribution, rule ID, penalties, final score, branch omissions, and eligibility removals. This is an auditable additive explanation for V1; a future tree ranker exposes features and model attribution without pretending BM25 is the entire final score. Engine `_explain` is sampled/admin-only because it adds cost.

Deduplicate at sellable-item ID across branches, then group by product_group_id for presentation. A red-item query must retain the red variant when a family also contains blue. Diversification starts with configurable group/seller caps and small near-tie adjustments; semantic MMR is postponed until there is evidence it helps broad exploratory queries. Do not diversify away an exact requested SKU. Pagination pins ranking inputs as described in the API chapter.

**Worked request — `خودکار قرمز پنثل`.** These are synthetic catalog examples and scores, not observed Tapsi products. The catalog has A: red Pentel pen with structured ink-color red; B: a Pentel BL77 whose title lacks color but a verified variant-specific image supplies red appearance; C: red pen of another brand; D: blue Pentel pen; E: red tablet stylus. A body color alone does not prove ink color, so B needs clarification of the color concept or adequate additional evidence before an explicit ink-color filter can match it.

1. The API resolves tenant, market/currency, safe config `fa-1/rank-1`, and request ID. The anonymous request works with no identity/profile.
2. Normalize script variants/ZWNJ if present; this actual input needs no digit conversion. Extract `خودکار` as pen concept and `قرمز` as red. `پنثل` is not silently treated as an existing brand. A curated/validated spelling candidate proposes Pentel/`پن تل`/`پنتل`, retaining the original token.
3. Assuming catalog vocabulary and context give the correction high confidence, expose `interpreted_query=خودکار قرمز پن تل` and its reason. Query category prediction proposes pens/gel pens, say 0.93 calibrated confidence, as a soft boost. Color from free text is `color=red` with provenance; the caller can confirm `ink_color=red` as a hard filter.
4. A cache miss starts lexical 300 and semantic 150 in parallel. Lexical retrieves A and C by product type/color, A/B/D through approved Pentel aliases; semantic helps B despite a short English title. When enabled, the aligned visual branch or indexed visual metadata adds B, with source/confidence recorded. E does not become relevant merely because it is red.
5. Fusion joins IDs and evidence; current offer filters remove unavailable/budget-violating offers. Ranker rejects D for an explicit red requirement and E for wrong product type. C remains a lower-tier alternative only if brand was inferred, not an explicit brand filter.
6. Illustrative scores: A base 0.92 + behavior 0.03 = 0.95; B base 0.88 + behavior 0.04 = 0.92; C base 0.68 + behavior 0.06 = 0.74. B's red evidence is lower-confidence than A's catalog attribute. If visual evidence is unavailable, B may remain a weaker text match or be absent; textual search still works.
7. A known user who recently chose EnerGel can receive a bounded +0.04 for B: B 0.96 versus A 0.95. This is permitted near-tie reranking among relevant products. No history means no adjustment; C cannot jump above A solely through popularity or preference. Long-term blue preference never overrides the red query.
8. Return structured products, matched features, applied correction, categories/facets, answer confidence, offer freshness, and a signed result token. Admin debug shows the numeric decomposition; public output contains only the safe explanation fields. If no red item is trustworthy, return fewer results and clarification rather than making up a match.

**Low-confidence request — `ززژ ۱۲ ؟؟`.** Safe normalization yields repeated rare letters plus `12`; preserve the number. Token vocabulary coverage is weak, no supported model identifier is found, and category predictions disagree. Try at most the supported layout/correction alternatives; none passes the correction gate. A normal ANN query may still return neighbors, but no lexical/entity evidence and low calibrated relevance prevent treating neighbor rank one as a good answer. Suppose the highest relevance estimate is 0.18 and alternatives remain below 0.30: stop, return `clarification_required` with no primary results, reason `unrecognized_intent`, and safe suggestions to specify a product type or model. These numbers are illustrative outputs of a future calibrated model; rules-only V1 returns ordinal `low` with `confidence_kind=heuristic`. Do not invent category options from pure noise. For meaningful but ambiguous `قلم`, provide supported category candidates such as writing pen, drawing tool, and tablet stylus with evidence and facets. The agent receives this structured ambiguity through Section 23, not HTML.

## 17. Behavioral Learning

**Existing evidence:** Insight ProductViewEvent reaches a GeneralData subscriber, Mongo UserProductView and scheduled aggregation into product-view counters. This is a **DATA_DEPENDENCY**, with no confirmed synchronous Insight call in online SearchView. Whether those counters reach Searchia's `views` field used by MostVisited is **UNKNOWN**. Support equivalent asynchronous ranking inputs if confirmed; the proposed event/feature design below is not evidence that the current pipeline already implements it. The discovered aggregation and recommendation-cache jobs make zero direct Searchia calls. [P0 scope](p0/REPLACEMENT_SCOPE.md).

Behavior improves an already relevant result set. It does not create catalog truth, prove relevance, or justify admitting an otherwise irrelevant product. Start with reliable collection and hourly aggregates; activate a bounded behavioral boost only after logging quality and offline relevance pass their gates. Learning-to-rank is a later consumer of the same versioned evidence.

### 17.1 Event contract and ownership

Use a versioned `BehaviorEvent` envelope independent of HTTP or Kafka. Every envelope has `schema_version`, `event_id`, authenticated `tenant_id`, `event_type`, `occurred_at`, `received_at`, `producer`, `producer_version`, and `consent_scope`. IDs are opaque, and times are UTC RFC 3339. The collector supplies receipt time and authenticated tenant identity; client claims cannot replace these. Retries reuse the event ID. Deduplication uses `(tenant_id, event_id)` and the documented replay window, while order-line outcomes have additional business keys so a retried purchase under a new event ID does not double-count revenue.

| Group | Fields and meaning |
|---|---|
| Search association | `search_request_id`, `search_session_id`, optional `parent_search_request_id`, `query_raw_redacted`, `query_normalized`, `query_fingerprint`, `normalizer_version`, `query_interpretation_id` |
| Identity | Optional tenant-scoped `subject_token`, `identity_epoch`, short-lived `anonymous_session_token`; no phone number, email, address, account name, or raw customer primary key |
| Presentation | `result_set_id`, `impression_id`, `item_id`, `product_group_id`, `offer_id`, absolute one-based `rank`, `page_rank`, `page_number` or cursor generation, `layout`, `surface`, `visible_fraction`, `visible_duration_ms`, `sponsored` |
| Reproducibility | `config_version`, `ranking_version`, `feature_snapshot_version`, `index_generation`, `experiment_id`, `variant`, `assignment_unit`, optional exploration policy and assignment probability |
| Context | Language, device class, application version, coarse market/region required for availability, explicit category context, detected category IDs/confidences; never precise location by default |
| Offer state at presentation | Integer `price_amount`, `currency`, `availability`, `offer_source_version`, `offer_verified_through`, eligibility state and selected seller; copy from the issued result snapshot rather than a later catalog lookup |
| Actions | `action_id`, `dwell_ms`, `quantity`, integer `line_value_amount`, currency, opaque order/order-line attribution token, `previous_search_request_id`, `next_query_fingerprint`, optional cancellation/return reason class |
| Data quality | Client clock offset estimate, `sampling_probability`, collection completeness, bot score class, producer trust class, join status, attribution-rule version |

`event_type` includes `search_requested`, `search_served`, `result_impression`, `result_click`, `product_dwell`, `cart_add`, `cart_remove`, `wishlist_add`, `wishlist_remove`, `purchase`, `purchase_cancelled`, `purchase_returned`, `query_reformulated`, `search_repeated`, `category_navigated`, and `session_ended`. Derive `zero_click_search`, `search_abandoned`, and `skipped_result` in aggregation; clients cannot reliably know these at search response time.

An architectural example of a click contract follows. Fields not applicable to the action are omitted; an absent value is different from a measured zero.

```json
{
  "schema_version": "behavior.v1",
  "event_id": "evt_01J_example",
  "event_type": "result_click",
  "tenant_id": "tapsi-shop",
  "occurred_at": "2026-09-06T09:15:02.140Z",
  "received_at": "2026-09-06T09:15:02.230Z",
  "producer": "shop-web",
  "search_request_id": "sr_7ea",
  "search_session_id": "ss_d28",
  "anonymous_session_token": "anon_opaque",
  "consent_scope": "anonymous_analytics",
  "query_normalized": "خودکار قرمز پنثل",
  "normalizer_version": "fa-norm-3",
  "result_set_id": "rs_942",
  "impression_id": "imp_813",
  "item_id": "pen-bl77-red",
  "group_id": "pen-bl77",
  "offer_id": "offer_42",
  "rank": 4,
  "page_rank": 4,
  "layout": "mobile-list-v2",
  "price_amount": 850000,
  "currency": "IRR",
  "availability": "in_stock",
  "offer_source_version": 831,
  "config_version": "cfg_104",
  "ranking_version": "rank_rules_4",
  "index_generation": "items_20260904_2",
  "sampling_probability": 1.0
}
```

Use one document per sellable variant throughout these contracts. Preserve `product_group_id` so training and metrics can aggregate related variants without confusing a red pen impression with a blue pen purchase. Where several sellers exist, price, inventory, seller filters, impressions, and purchases refer to the same selected offer.

An impression means the client measured visibility, initially at least 50% of a result for 500 ms, with the threshold versioned by surface. `search_served` records what the server returned and is not a substitute for exposure. A click may arrive before its batched impression; join with a grace window rather than rejecting valid late evidence. Bind click/impression fields to a signed result token to detect fabricated products, prices, positions, and tenant IDs. The token improves integrity but does not make browser behavior trusted. Accept purchase and cancellation facts only from the authenticated commerce backend. Client purchases remain untrusted diagnostics.

### 17.2 Collection, processing, and storage

The public canonical behavior collector validates tenant-scoped batches, applies limits and acknowledges only after its platform-owned durable inbox commit under the declared durability policy. On durable-store failure return a retryable status; connectors/SDKs retain bounded retries. An optional internal bus distributes already accepted work; no customer Kafka is required. Search responses never wait for the behavior collector. Server-side search audit events use a bounded asynchronous buffer: overflow produces a measurable telemetry-loss counter, never an unbounded memory queue. This means analytics completeness must be monitored; claims of exactly-once end-to-end browser telemetry are inappropriate.

Platform-owned durable acceptance/outbox history supports replay; append canonical validated events to compressed Parquet in platform object storage partitioned by tenant/date/hour. Keep internal acceptance positions/event IDs and object manifests so replay/compaction do not duplicate rows. Optional platform-internal Kafka offsets are implementation metadata, never customer requirements. A Python batch worker reads hourly windows, deduplicates IDs, joins impressions/actions, excludes bots, builds session facts, and publishes versioned aggregate snapshots transactionally to PostgreSQL. DuckDB can execute bounded Parquet aggregation inside the worker when appropriate; it is a batch library here, not a new always-on analytics service. Serving uses compact in-process snapshots and optional Redis caches; search does not join raw events or scan analytical tables.

| Derived table or snapshot | Key | Main values / starting cadence |
|---|---|---|
| Item behavior | Tenant, item, time bucket | Visible impressions, clicks, carts, verified purchases, quantities, net returns; hourly |
| Query-item behavior | Tenant, query fingerprint, item, locale | Eligible exposure and actions, propensity metadata, support count; hourly, only supported pairs |
| Category-item behavior | Tenant, category, item | Category-conditioned tendencies and trends; hourly/daily |
| Query/session outcomes | Tenant, query fingerprint, date, treatment | Zero results, zero clicks, reformulation, successful sessions, latency and evidence completeness |
| Serving feature snapshot | Tenant, feature version, item or supported pair | Smoothed/clipped/decayed features, `generated_at`, source watermark, confidence and support |
| Training manifest | Tenant, dataset version | Input partitions, consent/deletion epoch, attribution definition, feature times, label maturity window, transformations, judgment-set version |

Do not retain every query-item pair forever. Begin with minimum support of 50 measured impressions from at least 20 distinct sessions within 28 days, tune with data, and retain only active supported pairs. Rare queries fall back to category and item priors. If daily scan time exceeds the hourly publication budget or analysts require continuous large arbitrary queries, evaluate ClickHouse then; V1 does not need another stateful cluster for this volume.

### 17.3 Position bias, labels, and bounded influence

Raw CTR is confounded by position, interface, eligibility, price, brand familiarity, presentation, and the current ranker. Record all of these available factors. Estimate examination propensity by rank and surface using a small, reviewed exploration treatment: for example, random adjacent swaps among similarly relevant organic results on 0.5–1% of eligible sessions. Never swap blocked products or bypass explicit constraints. Log actual assignment probabilities and keep a baseline holdout. Until this experiment has adequate support, use position-stratified reporting and conservative smoothed behavior; do not advertise fully unbiased learned relevance.

For offline counterfactual learning, a clicked label can receive weight `min(w_max, 1 / max(p_examination, p_min))`; begin testing `w_max = 10`, with effective sample-size and variance checks. Use self-normalized estimators where appropriate and evaluate propensity sensitivity; clipping trades variance for bias. Never divide by the numeric rank. The propensity model corrects a specified observation mechanism, not every source of selection bias, and counterfactual evaluation needs overlap between logging and proposed ranking policies. This follows the counterfactual learning framework of [Joachims, Swaminathan, and Schnabel](https://arxiv.org/abs/1608.04468).

Start production features with Bayesian-smoothed, surface/position-aware rates and support-dependent shrinkage toward category priors. Use independent signals for purchases per eligible impression, cart actions, and recent trends rather than a single opaque popularity number. Dwell is clipped and ignores background tabs; a long open tab does not prove satisfaction. An unclicked result is only a weak negative if likely examined, and returns may reflect fulfillment problems rather than relevance. Maintain gross and cancellation/return-adjusted outcome counts separately. Purchase quantity and monetary value are clipped per session/order to prevent one wholesale transaction from dominating.

Decay can use `weight(age) = 2^(-age / half_life)`: initial candidate half-lives are 7 days for clicks/carts, 28 days for purchases, and 2 days for trends; also publish 1/7/28-day windows. All are configuration, not universal truths. Sparse products get neutral priors, so cold items are not punished solely for lacking history. Behavioral contribution is bounded by the ranking policy and applied within the admitted relevance tier; an exact brand/model match cannot be displaced by an irrelevant popular item. Log raw feature, transformed value, support, and applied contribution in authorized explain output.

Attribution defaults are last eligible search click within the same session for carts, and last eligible search click within 24 hours for purchases. Preserve these as an explicit reporting convention, not a causal claim. Deduplicate order lines and keep adjustment events rather than overwriting purchase history. Wait 48 hours before calling purchase labels mature, and backfill late adjustments for 30 days. Other window choices belong in versioned attribution config. Split training/evaluation by time and query/product groups as appropriate; features must be reconstructed as available before the action, never using future popularity or prices.

### 17.4 Privacy, retention, and quality controls

Proposed operational defaults, subject to product/privacy policy approval: identity-free request diagnostics 14 days; pseudonymous raw events 30 days; identity-bearing training examples at most 30 days; session profiles expire after 30 minutes of inactivity with a 24-hour maximum; opted-in long-term preference profiles 90 days since last activity; non-identifying sufficiently aggregated statistics 13 months. Query text may itself contain PII. Redact it before durable diagnostics, cap its length, and use a tenant-keyed fingerprint for grouping; hashes of common queries are not anonymization. Restricted short-lived debugging is a separate permission and retention class.

An erasure job records a tenant/subject deletion epoch, immediately disables reads and profile updates, deletes Redis/PostgreSQL profiles, and schedules affected Parquet partition rewriting and training-set regeneration. A short-lived restricted subject-to-partition index locates raw evidence; it is itself erased after completion. Do not put identity-bearing raw files under immutable retention that prevents required deletion. New replay checks the deletion ledger so deleted profiles cannot reappear. Backups age out under their documented retention; restoration must replay deletion records before serving. Record completion by store and backlog age. Derived aggregates may be retained only where policy permits sufficiently non-identifying statistics; otherwise recompute affected aggregates. Suppress rare query reports. Model artifacts need lineage and an assessed retraining/removal policy, rather than a claim that deleting raw rows automatically erases trained models.

Publish join rate, valid visible-impression rate, duplicate rate, client clock anomalies, purchase trust-source coverage, position coverage, bot exclusions, and dropped batches before activating behavior. Stable experiment assignment is an HMAC of tenant plus opted-in subject or session and experiment ID; versions and enrollment time are recorded. Holdout and treatment must share the same telemetry definitions.

## 18. Personalization

The production baseline works with no identity and no feature lookup. Apply four layers: baseline lexical/semantic relevance, global behavior, current session context, then optional consented user preferences. The same candidate set supplies anonymous and known-user searches; personalization initially changes order within relevance tiers rather than retrieving a separate private catalog universe.

Use a small interpretable profile, not a neural recommendation service: category and brand affinities, broad log-price bands conditioned on category/currency, recent intent tokens/categories, timestamps, support counts, profile version, consent scope, and expiry. Purchases inform preferences but do not blindly exclude purchased goods; consumables and repeat orders differ from durable devices. An explicit query such as “red Pentel pen” overrides an inferred blue-pen affinity. Explicit filters and hard eligibility always win. Use recent session actions more strongly than old preferences when intent changes.

Profile construction is asynchronous from consented events. Session updates may populate Redis shortly after an action with a TTL; durable known-user profiles live in PostgreSQL and are copied into bounded serving caches. Key every profile by tenant, pseudonymous subject, and identity epoch. A search makes at most one bulk/bounded feature request concurrently with retrieval, with a small stage deadline. Cache miss or timeout yields neutral features; it must not cause a synchronous database reconstruction or an upstream customer-service call. Initial coefficients are tuned on held-out judgments and online experiments, and the combined behavior/personalization cap is enforced after all rules are compiled.

| Situation | Behavior |
|---|---|
| Anonymous first search | Full lexical/hybrid relevance and global/category priors; no consent needed for a persistent identity that is never created |
| Anonymous active session | Use permitted short-lived session intent; expose `personalization_mode=session` |
| Known user, consent absent/withdrawn | Use baseline and permitted session context; suppress long-term profile reads/writes |
| Known user, consent present | Apply explainable category/brand/price affinity within relevance tiers, with confidence/support shrinkage |
| Profile unavailable, obsolete, or corrupt | Ignore it and record degradation; return globally ranked results |
| Explicit category or price constraint | Obey the request even when it conflicts with past behavior |

An initial safety gate allows personalization only on the top 100 eligible candidates, with contribution capped as specified by the ranking stage and no promotion across a stronger protected relevance tier. Compare cohorts by anonymous/known identity, category, price band, and session maturity. Monitor exposure concentration and loss of catalog discovery alongside CTR. Authorized explain output shows “recent stationery intent” or “brand affinity” with contribution and age; public responses avoid disclosing a user’s purchase history. Clients can disable personalization through a supported request flag; an untrusted client cannot enable a scope the tenant or subject has disabled. V1 production may leave personalization off while the contract and event foundation are present.

## 19. Multimodal/Image Search

**Existing replacement obligation:** Catalog admin image matching already calls Searchia through the Catalog adapter and returns product IDs with similarity scores. Preserving that contract is required before full Searchia retirement. The optional enrichment roadmap below does not defer this current workload. Its replacement endpoint, score calibration and resource isolation remain P0 compatibility decisions; this amendment does not choose a new image-serving design or place image inference on ordinary text requests.

Add visual features as an asynchronous enrichment and optional candidate branch. Textual search remains operational throughout backfills, model migration, broken image links, or GPU failure. CPU query serving never calls a GPU image worker.

### 19.1 Model and feature design

Evaluate the self-hosted `sentence-transformers/clip-ViT-B-32-multilingual-v1` text encoder paired with its specified CLIP ViT-B/32 image encoder as the first visual baseline. Its model card lists Persian (`fa`) among the aligned languages and states that its text vectors align with the CLIP image space. This is evidence of model support, not proof of quality on Persian commerce queries. Pin exact weights, preprocessing, tokenizer, dimension, similarity metric, and license manifest; benchmark Persian color/object/brand phrases before enabling it. [Model card](https://huggingface.co/sentence-transformers/clip-ViT-B-32-multilingual-v1).

Keep a distinct 512-dimensional visual vector field/model space when this baseline is selected. The 384-dimensional multilingual E5 text embedding cannot be compared to CLIP image embeddings, even if dimensions were projected to match. A future translation bridge is acceptable only if it is self-hosted, preserves color/model constraints, and passes Persian validation; it is not a hidden paid API fallback. Limit image slots per variant, initially one primary plus at most two approved alternative views; record slot coverage. Avoid averaging arbitrary seller images into one vector, which can erase the variant color signal.

For the first enrichment baseline, compare image embeddings with a reviewed category-specific concept/prompt bank for labels, and compute color only on a verified product region where reliable. A similarity to the prompt “red pen” is not automatically a calibrated object/color probability; use judged positive/negative examples and abstain for clutter, packaging, background or uncertain crops. Add a separate self-hosted segmentation/detection model only if those failures justify its maintenance and processing cost.

Index useful image-derived attributes separately: `visual.color_candidates`, `visual.object_candidates`, `visual.concepts`, confidence, image checksum, source slot, model version, and verified product/variant association. Keep `catalog.attributes.color` and `derived.visual.color` distinct. Seller/catalog attributes remain authoritative for strict filters. High-confidence visual evidence may expand recall and contribute a bounded boost; lower-confidence attributes provide suggestions or soft evidence. Never assert “red variant” from a photograph showing a whole multicolor pack or a red background without validated object-region evidence.

### 19.2 Resumable pipeline

1. The normalized image-change event updates desired image references and content version in the catalog projection, then emits a durable outbox job. Scheduled inventory scans also enqueue missing/outdated model versions; tenant policy sets immediate, batch, or low-traffic priority.
2. An isolated fetch worker validates the origin and file, computes a content checksum, records dimensions/media type, and stores an approved derivative in object storage. Reuse an identical checksum/model result only within authorized sharing boundaries; no cross-tenant information leak through public cache responses.
3. A CPU image preprocessing job normalizes orientation, bounds dimensions, and assigns the correct variant. Low-quality or ambiguous variants can be quarantined for review. Rules may compute dominant foreground color where reliable; neural labels require calibrated confidence.
4. Optional GPU batch workers run the pinned visual encoder and approved attribute extractors. A slower CPU encoder is a supported low-volume/backlog fallback, with rate limits; if it cannot keep up, backlog grows while text search continues.
5. Persist output under `(tenant, item, image_checksum, preprocessing_version, model_version)`. A compare-and-set publication accepts it only if the current desired image checksum/version still matches. A delayed red-image job cannot overwrite a newer blue variant image.
6. The index projection worker incorporates the accepted features under its monotonically increasing `projection_revision`. Failures retry with capped exponential backoff and jitter; poison images enter a quarantine queue with a reason and replay action. Leased jobs carry heartbeats and checkpoints so worker death permits resumption.

Do not create a second vector database initially. Store the capped visual fields in the same OpenSearch product index when the multimodal phase is approved; measure RAM and indexing impact before rollout. For several image vectors, use supported separate fields/branches under the pinned engine schema, retrieve per field with a bounded total candidate budget, and collapse by `item_id`. Do not assume arbitrarily nested multi-vector ANN works identically across engine/version choices.

At query time, deterministic Persian understanding extracts “pen” and “red.” Visual metadata is lexically searchable with provenance. An optional CPU multimodal text encoder emits a vector in the matching visual model space; query vectors are cached by canonical query, preprocessing, and model version. The visual branch executes concurrently under its own deadline and returns a limited candidate set, e.g. 50–100, fused by rank rather than adding incomparable E5 and CLIP cosine scores. It cannot defeat explicit stock, budget, seller, or variant filters. If its CPU cost fails the budget, start with indexed visual attributes only, and enable vector retrieval on supported query classes once measured.

### 19.3 Rollout and evaluation

Maintain model coverage, invalid images, backlog age, visual precision by attribute/category, Persian text-to-image Recall@K, and harm cases such as background colors and wrong variants. Build a judged set with incomplete titles, red/blue otherwise identical variants, mixed-language brands, packs, and misleading backgrounds. Activate metadata first, then shadow visual retrieval, then a bounded treatment. The model manifest binds text encoder and image encoder as a pair. Build new vectors in a new index generation or compatible new field, backfill and validate coverage, then atomically select the new manifest and index alias. Retain the old generation for rollback. GPU workers scale independently and can be scheduled into low-traffic windows; inference throughput and images per product determine their capacity, not search QPS.

## 20. Cache Architecture

**Existing upstream cache boundary:** GeneralData can cache final hydrated search responses in Redis, suppressing both product and store calls; suggestion Redis and fresh-within-one-day recommendation Mongo entries can also bypass the provider. Production enablement, TTLs and hit ratios are unverified. The policies below describe new-platform caches. They cannot alone establish caller-visible freshness, isolation or invalidation when an existing handler serves a cached result without reaching the adapter. P0 must validate that combined path and record any necessary narrow integration change before claiming the end-to-end contract; preserving callers does not waive correctness requirements. [P0 baseline E03](p0/BASELINE_REPORT.md).

Caches store derived data and are optional for correctness. Separate reusable candidates from current eligible offers and user reranking. A cached list must never be treated as proof that price filters, stock filters, facets, or global price ordering are still correct.

### 20.1 Layers and initial policy

These are starting policies for validation, not proven optimal TTLs. Each entry carries a source/model/config version and both `soft_expires_at` and `hard_expires_at` where relevant. Use TTL jitter, size limits, negative-result short TTLs, single-flight refresh, and per-tenant memory budgets.

| Layer | Contents and key determinants | Starting refresh/staleness policy |
|---|---|---|
| Normalization | Raw-query fingerprint, locale, normalizer/knowledge version → canonical form and alternatives | Bounded per-process LRU; 24-hour TTL; immutable-version keys |
| Query embedding | Canonical text, exact encoder/tokenizer/preprocessing revision, model space → vector | LRU plus optional Redis; 1–7 days; no reuse across model spaces |
| Candidate pool | Tenant/index generation, query interpretation, locale, market/visibility, canonical filters, retrieval mode/config/knowledge versions, lexical/vector budgets → IDs and branch evidence | Soft 15–30 seconds; hard 60 seconds for unfiltered discovery after validation; strict dynamic-filter modes bypass |
| Product presentation | Tenant/item/metadata revision → title, brand, image URLs, category | Event invalidation; soft 5 minutes, hard 30 minutes; removal/visibility deny checks still apply |
| Current offer overlay | Tenant/item/offer/market, source version → price, stock and eligibility | Event update; short 1–5 second local/Redis cache; effective trusted age at most configured 30 seconds |
| Behavioral features | Tenant/feature version, item/query/category → compact signals | Hourly publication; soft 1 hour, hard 24 hours; then neutral behavior |
| Session/user profile | Tenant/subject/identity epoch/profile version | Session TTL and consent policy; user feature cache ~5 minutes, bounded by profile expiry; immediate invalidation on consent change |
| Final personalized response | Full query context plus profile/session/feature versions and current offers | Disabled initially; later only short-lived request repetition with the same security context and hard offer checks |
| Category/knowledge/config | Tenant, immutable version → compact compiled artifacts | Preload on publish; hourly safety poll; version pinning, not blind TTL-based correctness |

Popularity windows and metadata deadlines are independently configurable. Category taxonomy changes invalidate by taxonomy version and trigger descendant projection updates; category knowledge version in candidate keys avoids accidentally using old alias interpretation. Product changes do not require a full query-cache flush.

### 20.2 Invalidation, membership, and freshness

The catalog transaction writes the new projection plus an outbox invalidation event. Consumers update offer/item entries by monotonic version and optionally evict hot candidate keys from a bounded item-to-cache-key reverse map. Missing invalidation is repaired by periodic version checks, source checkpoints, and hard expiry. Redis keyspace notifications are unsuitable as the sole correctness mechanism because their Pub/Sub delivery is fire-and-forget and events can be lost during disconnects. [Redis documentation](https://redis.io/docs/latest/develop/pubsub/keyspace-notifications/).

The reverse map is a hit-rate optimization only: a newly created or newly eligible item was never in the old cache result, so reverse invalidation cannot discover all affected queries. Use short candidate lifetimes, targeted category/market epochs for low-rate structural changes, and bypass caches for strict membership modes. Do not bump a tenant-wide epoch for each inventory update; at realistic update rates that defeats caching entirely.

On a candidate-cache hit, rerun visibility/tombstone checks, bulk-fetch the current offer overlay for the bounded pool, evaluate offer-correlated constraints, hydrate presentation, and rerank with the request’s feature snapshot and profile. If filtering leaves too few results, perform at most one fresh bounded retrieval/refill within the deadline. This improves discovery but does not prove exhaustive membership. A product moving from out of budget to in budget can still be missing from old candidates. Therefore dynamic price/availability filters, exact lexical price sorting, and exact indexed facets bypass candidate caches and run against a declared index snapshot. Hydration may still suppress newly invalid offers; expose the resulting snapshot/approximation semantics rather than silently calling counts exact.

For an unchanged offer, `last_updated_at` is not a freshness clock: a pen may keep the same price for weeks. Verification depends on the registered ingestion mode. An ordered source connector may declare complete observation coverage; Core advances its verified-through time only after the contiguous declared sequence is applied. For CAS/refresh-reconciliation sources, use connector-declared authoritative observation coverage and applied platform revisions; a successful CAS alone proves neither source recency nor completeness. Snapshot-only sources use the published snapshot's declared observation coverage, not upload time. Missing or unverifiable coverage remains unknown. Core does not require customer partitions or heartbeats, and does not contact the customer database to repair coverage. The 30-second default actionable-offer hard bound is a provisional serving policy against verified observation age, not a universal ingestion prerequisite, Redis TTL or last price change. Sources unable to meet it can still ingest; actionable offers are suppressed or exposed as unknown under the configured product policy.

Maintain applied/verified-through watermarks independently for PostgreSQL, the Redis offer/suppression projection, and every OpenSearch generation. A value and the checkpoint authorizing its freshness must belong to the same completed projection snapshot. Redis advances its checkpoint only after preceding relevant writes are applied or stale keys invalidated, with atomic publication of the completed batch/epoch; requests verify that epoch when reading. A PostgreSQL checkpoint must never make an older Redis price appear fresh after a dropped cache update. On mismatch, read the durable projection within its own freshness contract or fail the required claim.

Price and stock require no stale-while-revalidate beyond their hard bound. Bulk-read the search-owned PostgreSQL offer projection when the Redis overlay is unavailable; do not fan out to the customer database or one API per item. Bound batch size and connection concurrency, reserve database capacity for ingestion, and shed excess load if the cache outage would exhaust the fallback. If offer progress is too old or both projections fail, either suppress actionable offers or render discovery-only items with `availability=unknown`, `price=null`, and `purchasability=unverified` according to endpoint contract. Under strict `availability=in_stock` return no unverified items and expose the degradation, not a false semantic zero-result claim. Checkout always revalidates the authoritative offer and stock; search never reserves inventory.

Metadata, descriptions, visual features, and popularity may use stale-while-revalidate within independent hard bounds. Product removal, tenant authorization, and suppression rules are safety constraints: a stale title cache or old index generation cannot bypass the tombstone/visibility gate. If the current suppression snapshot cannot be trusted, fail closed for the affected scope rather than serving an item known only from an old cache.

### 20.3 Pagination and cache integrity

Canonicalize filter order and types before hashing; preserve query tokens that carry meaning. Cache keys include tenant, market, locale, visibility policy, experiment treatment, retrieval/knowledge/model versions and index generation. They do not trust user-supplied tenant values. A category- or ACL-dependent query cannot share a public candidate pool unless the permission context is identical. A semantic-neighbor “similar query” cache is postponed: similar embeddings do not establish equivalence for negation, color, quantities, brands, or budget.

For hybrid relevance pagination, freeze a bounded ranked ID pool and its base/model/config snapshot for a short cursor lifetime, initially 2 minutes. Use a signed opaque cursor tied to tenant, query fingerprint, authenticated subject/session identity epoch, personalization mode, and permission/visibility digest; each page rechecks current eligibility and can have fewer items. Reject cursor reuse after an identity, consent or relevant permission change. Once the pool is exhausted, return `has_more=false` for that pool or explicitly start a new search; do not imply an exhaustive catalog total. The bounded session pool is distinct from caching personalized response bodies. It may live in Redis; loss returns an explicit expired-cursor response, while a new first-page search remains available.

For ungrouped deterministic lexical/filter sorting across indexed matches, use a point-in-time snapshot plus `search_after` with stable `item_id` tie-break; cap active contexts and lifetime. OpenSearch recommends PIT with `search_after` for consistent pagination. PIT preserves indexed ordering, not live commerce correctness, so current offer validation can remove items and invalidate assumptions about fresh global price order. A client requesting a fresh order must restart against a newer snapshot. Task 08 grouped relevance/price ordering uses bounded collapse with offset pagination; it does not assume collapse supports arbitrary multi-sort search_after. Exact group totals are separate from raw hits and require complete key enumeration or an explicit approximate contract. [OpenSearch pagination documentation](https://docs.opensearch.org/latest/search-plugins/searching-data/paginate/).

## 21. Configuration Platform

Configuration is a control plane in the same Python codebase with PostgreSQL persistence, not a new mandatory request-time microservice. Search processes hold a validated immutable compiled snapshot. Every request pins one snapshot at entry; stages must not read unrelated “latest” versions midway through execution. A network partition in configuration must not stop search.

### 21.1 Schema, scope, and invariant boundaries

| Configuration family | Examples | Application class |
|---|---|---|
| Query understanding | Individual normalization flags, typo thresholds/edit limits, keyboard/Finglish correction, expansion budget, synonyms/aliases, confidence gates | Hot snapshot if query-time; indexed analyzer changes require new index |
| Retrieval | Lexical/semantic/image toggles, branch candidate budgets, field weights, phrase/prefix/fuzzy settings, ANN search effort, RRF constants/weights, exact-match protection | Hot within validated resource and compatibility limits |
| Category | Model/knowledge version, product/query classifier flags, thresholds, top categories, soft-boost strength, parent/child/sibling expansion, explicit hard-filter eligibility | Hot rules; new classifier requires artifact validation/backfill when applicable |
| Ranking | Behavioral and personalization caps, field and feature transforms/weights, freshness functions, dedup/diversity, manual boosts/demotions, model manifest | Hot only for loaded compatible artifacts; approved model rollout otherwise |
| Learning | Event/attribution schema version, trust rules, action weights, half-lives, support minima, windows, propensity version | New aggregate/training version; no reinterpretation of existing data without backfill |
| Cache/freshness | Layer TTLs, SWR permission, refresh priority, offer hard bound, cache size, source-observation coverage tolerance | Hot inside enforced privacy/correctness ceilings |
| Images | Allowed inputs, slot cap, enqueue policy, batch window, worker concurrency, model pair, visual thresholds | Scheduling hot; encoder/vector change needs versioned enrichment and index migration |
| Fallback | Allowed progression, expansion count, confidence stop condition, optional stage deadlines, clarification policy | Hot inside total query resource budget |
| Privacy/security | Consent requirements, retention ceilings, allowed fields, authorization/rate classes | Privileged policy changes only; cannot be weakened by relevance tuning or query rules |

Resolution is global safe defaults → environment → tenant → explicit category scope → experiment patch → bounded query rule. Apply category retrieval settings only for a client-selected category whose meaning is already known. Predicted categories may select category-specific ranking features after inference; they do not recursively change the retrieval configuration that generated their prediction. Where multiple categories apply, choose the deepest explicit common ancestor and record the rule; never merge arbitrary sibling settings.

The hierarchy is not permission to override invariants. Hard tenant filters, authorization, tombstones, currency rules, privacy ceilings, maximum candidate/expansion budgets, and offer hard freshness limits are enforced outside relevance overrides. Experiment-controlled fields are locked against query-rule changes unless the experiment explicitly includes that rule interaction; otherwise treatment assignment is meaningless. Runtime request overrides are an allowlist such as page size, explicit filters, and personalization disablement, not arbitrary settings injection. Manual/sponsored rules, if introduced later, are labelled, expire, have support tickets and ownership, and cannot bypass eligibility or relevance floors.

The settings schema exposes branch flags for diagnostics and offline comparisons, but production interactive profiles require a working lexical path: reject a release that disables lexical retrieval and leaves vector-only serving. Optional ML flags can all be disabled independently. Coefficients may be signed for explicit demotions; validation checks permitted signs and the final combined bounds rather than rejecting every negative value.

An architectural configuration record:

```json
{
  "schema_version": "search-config.v1",
  "config_id": "cfg_104",
  "tenant_id": "tapsi-shop",
  "environment": "production",
  "parent_version": "cfg_103",
  "state": "approved",
  "artifact_manifest": {
    "index_generation": "items_20260904_2",
    "normalizer": "fa-norm-3",
    "knowledge": "knowledge-18",
    "text_encoder": "multilingual-e5-small@approved-sha",
    "ranker": "rank_rules_4"
  },
  "retrieval": {"lexical_enabled": true, "semantic_enabled": true},
  "personalization": {"enabled": false},
  "freshness": {"offer_hard_max_age_seconds": 30},
  "change_reason": "Validated Persian brand-alias tuning",
  "created_by": "operator_opaque",
  "approved_by": "reviewer_opaque",
  "checksum": "sha256:manifest-example"
}
```

### 21.2 Publish and rollback

Edits create a draft with optimistic concurrency via `If-Match`/base version. Validation checks schema, types, ranges, permitted coefficient signs and contribution bounds, expansion cycles, category IDs, forbidden fields, hard-filter rules, the critical-path deadline envelope, and actual artifact/index compatibility. Compile synonyms and rule automata before publication, check adversarial query cost, and run a curated Persian golden-query diff plus shadow benchmark. Model dimensions, normalization, tokenizer, and metric must match index fields exactly. A syntactically valid config can still be unsafe; cost and relevance checks are required.

Approval permissions distinguish editor, relevance reviewer, production publisher, and security-policy administrator. Begin with one-person changes in development and audited reviewer approval for material production ranking/schema/privacy changes. These are platform role designs for later implementation, not a request for permission to finish this document.

Publish a checksum-addressed bundle and transactionally update the active version pointer with an outbox event. Instances fetch, verify, preload required artifacts, then atomically swap pointers; they report readiness and effective version. A cohort may briefly serve old and new versions during rollout, but a single request cannot mix them. Route only ready instances into a configured rollout cohort and report coverage before widening. Rollback reselects a known compatible previous manifest; it is not guaranteed if the old index/model was already deleted. Keep retention for at least the rollout/rollback window and active cursors.

When the control plane is down, existing replicas use last-known-good snapshots; fresh replicas load an approved boot bundle and declare readiness only after validating compatible index/model access. Configuration dissemination uses durable outbox events plus periodic polling; Redis notifications may speed propagation but do not make it reliable. Emergency switches can disable semantic/image/personalization without redeploying, with actor, reason, timestamp, prior value, target version, and rollback information in append-only audit storage.

## 22. API Architecture

**R03 API evolution:** current TapsiShop callers need not adopt this native contract immediately. Both existing adapters translate into it. Future backend services, internal applications and commerce consumers can adopt it without depending on legacy Searchia route names. R04 requires tenant/source registration, scoped credentials and enforced multi-tenant data/resource isolation from the first design. Query adapters can supply authenticated tenant context without new Tapsi caller DTOs. Minimum provisioning may be manual; billing, elaborate onboarding UI and advanced placement remain deferred. Tenant IDs are required security context, not merely reserved future fields.

**Migration interpretation:** the API below is the new platform's native interface, reached through the two existing backend adapters for current Tapsi Shop callers. It does not mandate new BFF routes/DTOs, cursor-only caller pagination, altered hydration or generic replacement of legacy null/error outcomes. Preserve those semantics through translation where practical. Searchia-named GeneralData routes/provider settings and Catalog caller-built filter expressions remain known compatibility leaks; retain and translate them until a necessary change is demonstrated. No Searchia URL/header/bulk-array clone is required inside the new platform.

The draft endpoint list is not yet a complete replacement contract for store search, recommendation or Catalog product/image matching. In particular, the current recommendation adapter requests up to 1,000 IDs; the ordinary search response cap below cannot silently truncate that flow. P0 must resolve bounded operation-specific contracts, grouped totals, page depth and matching-score semantics through fixtures before approving complete compatibility. No new endpoints or broad backend refactor are selected by this amendment. [Compatibility record](p0/REPLACEMENT_SCOPE.md).

Expose an OpenAPI-described versioned JSON interface through the customer backend/API gateway. Authentication maps credentials to a tenant and permitted scopes. The .NET application uses this service through HTTP and transport adapters; no contract exposes the MySQL schema or OpenSearch DSL. Structural breaking changes require a new API/event version; additive optional fields are compatible. Reject unknown filter operators and arbitrary script expressions.

### 22.1 Endpoint responsibilities

| Endpoint family | Contract and semantics |
|---|---|
| `POST /v1/search` | Natural text plus validated structured constraints; ranked items, interpreted query, confidence, freshness, facets and opaque cursor |
| `POST /v1/search/interpret` | Optional machine-oriented interpretation without full retrieval; deterministic rules/models, alternatives and ambiguities; not an LLM call |
| `POST /v1/suggest` | Bounded prefix/category/brand suggestions under tenant visibility rules; independent cache and resource cap |
| `POST /v1/catalog/items:batch` and category equivalent | Canonical upsert/state/remove envelopes with stable dedup IDs and registered source-version/CAS/snapshot mode; durable acceptance |
| `POST /v1/catalog/offers:batch` and `/v1/catalog/inventory:batch` | Multiple seller offers and scoped pricing/inventory state with domain preconditions; no direct index or customer database access |
| `POST /v1/catalog/images:batch` | Versioned image association/replacement/removal; controlled media references, checksums and variant linkage; triggers asynchronous jobs |
| `POST /v1/catalog/snapshots` and `/{snapshot_id}:complete` | Register source epoch/checkpoints, immutable chunk manifest/counts/checksums and deletion policy; finalize only after all chunks validate, then reconcile/import through normal version rules |
| `POST /v1/catalog/checkpoints` | Authenticated mode-specific source coverage/snapshot observation, optional opaque connector checkpoint; freshness advances only for declared applied coverage |
| `GET /v1/operations/{operation_id}` | Ingestion/rebuild progress: accepted, projected, indexed, visible, derived-pending, quarantined or failed; item-level reasons and checkpoints; acceptance is not search visibility |
| `POST /v1/behavior:batch` | Validated trusted/untrusted action envelopes, per-event acceptance/rejection and retry hints; separate analytics quota |
| `/v1/admin/configs`, `/validate`, `/publish`, `/rollback` | Draft/version lifecycle, dry-run effective config, immutable published history; production roles |
| `/v1/admin/knowledge`, `/categories`, `/rules` | Auditable aliases/synonyms/exclusions and category knowledge; validates against same configuration compiler |
| `/v1/admin/search:explain`, `/compare` | Restricted reproducible stage traces and ranking/config comparison on a bounded item set |
| `/v1/admin/indexes:rebuild`, `/jobs/{id}`, `/jobs/{id}:retry` | Versioned rebuild and enrichment operations with progress/cancel policy, explicit resource budget |
| `/v1/privacy/subjects/{token}:erase` | Authenticated tenant-scoped consent/erasure workflow with job status; not a public self-asserted subject ID |
| `/health/live`, `/health/ready` | Process health versus ability to serve the minimum safe lexical path; optional ML outage does not remove every instance |

The asynchronous catalog/event endpoint returns `202` only once its declared durable inbox commit succeeds. Repeating an idempotency key with the identical request returns the original result; a different body returns `409`. Batch responses identify rejected elements and have an explicit atomicity mode; V1 uses independent per-element commits with a batch operation summary. Maximum batch count/bytes is fixed by tenant policy. External source connectors submit the canonical envelope through these same public APIs. They cannot bypass acceptance or implement a customer-specific Core indexing path. Source versions are optional according to the registered mode; CAS and snapshot-only sources are first-class.

### 22.2 Search contract

```json
{
  "query": "کیبورد مکانیکی بی سیم مشکی مناسب بازی",
  "locale": "fa-IR",
  "market": "ir-default",
  "constraints": {
    "category_ids": ["keyboards"],
    "attributes": {"color": ["black"], "connectivity": ["wireless"]},
    "price": {"max_amount": 25000000, "currency": "IRR"},
    "availability": "in_stock"
  },
  "sort": {"field": "relevance"},
  "page_size": 20,
  "cursor": null,
  "context": {"session_token": "opaque-session"},
  "personalization": "allowed_if_consented",
  "consistency": "bounded",
  "include": ["interpretation", "facets", "confidence"],
  "timeout_ms": 350
}
```

Initial limits are query length 256 Unicode code points after bounded input acceptance, page size 1–50, top-K at most 100 for an authorized machine request, a bounded number of filters/attribute values and candidate budgets, and a server-enforced maximum deadline. Apply byte limits before Unicode work and token/expansion limits afterwards. Empty queries require an explicit browse mode; arbitrary garbage must not become an unbounded match-all query. Tenant identity comes from authentication, not the body. Session/subject tokens are validated by the identity boundary; they cannot select another user’s profile.

Money uses integer IRR in the initial tenant contract; no binary floating point. The query parser converts an explicitly recognized تومان amount to IRR by ×10 only under the configured Tapsi market policy. Unqualified numbers with ambiguous unit/currency remain an interpretation requiring confirmation rather than silently applying a budget. Preserve provenance of each extracted constraint: client explicit, confidently parsed, or suggested. Explicit constraints dominate inferred ones.

Responses contain `search_request_id`, `result_set_id`, `items`, `interpreted_query`, `confidence`, `degraded`, `freshness`, `pagination`, `facets`, and `versions`. Each item has variant/group/offer IDs, permitted structured product metadata, canonical/display title, catalog category path, attributes and provenance, selected offer, confidence/reason codes, and an impression token. Offer fields carry source version and verified-through time. The response reports correction/expansion choices and whether results are exact matches, related alternatives, or unverified discovery. Do not expose arbitrary raw scores as probabilities.

```json
{
  "search_request_id": "sr_7ea",
  "result_set_id": "rs_942",
  "items": [{
    "item_id": "pen-bl77-red",
    "group_id": "pen-bl77",
    "title": "خودکار ژله‌ای پنتل EnerGel BL77 قرمز",
    "category_ids": ["ballpoint-gel-pens"],
    "attributes": {"color": {"value": "red", "source": "catalog"}},
    "offer": {
      "offer_id": "offer_42",
      "price_amount": 850000,
      "currency": "IRR",
      "availability": "in_stock",
      "purchasability": "verified_within_policy",
      "source_version": 831,
      "verified_through": "2026-09-06T09:15:00Z"
    },
    "reason_codes": ["product_type_match", "brand_alias_match", "color_match"],
    "impression_token": "signed-opaque-token"
  }],
  "interpreted_query": {
    "original": "خودکار قرمز پنثل",
    "canonical": "خودکار قرمز پنتل",
    "entities": [{"type": "brand", "value": "Pentel", "confidence": 0.91}],
    "attributes": [{"name": "color", "value": "red", "source": "query"}],
    "category_candidates": [{"id": "ballpoint-gel-pens", "confidence": 0.89}]
  },
  "confidence": {"level": "high", "basis": "calibrated-v3", "clarification_required": false},
  "degraded": [],
  "freshness": {"mode": "bounded", "index_generation": "items_20260904_2", "offer_verified_through": "2026-09-06T09:15:00Z"},
  "facets": {"scope": "indexed_lexical_matches", "counts_relation": "snapshot"},
  "pagination": {"next_cursor": "signed-opaque-cursor", "total_relation": "candidate_pool"},
  "versions": {"config": "cfg_104", "ranker": "rank_rules_4"}
}
```

This second example shows an illustrative result for the Persian red-Pentel-pen query; its price and scores are synthetic. A successful result body must not contradict its confidence, counts, or degradation indicators. `verified_within_policy` describes search freshness only and does not reserve stock or guarantee checkout availability.

### 22.3 Sort, facet, and consistency semantics

| Mode | Guarantee and behavior |
|---|---|
| Hybrid relevance | Rank a bounded lexical/semantic union; total is `candidate_pool` or a lower bound, never the count of all semantically relevant catalog items |
| Price/date sort over lexical matches | Engine applies mandatory correlated offer filters and global sort across the declared indexed lexical match set; bypass candidate cache, use deterministic ties and snapshot cursor |
| Price sort within hybrid pool | Allowed only with explicit `sort_scope=candidate_pool`; cannot promise globally cheapest semantic matches |
| Facets | Return their domain: indexed lexical matches, browse/filter snapshot, or candidate pool. ANN candidates do not justify exact catalog counts. Revalidated removals may make indexed counts approximate relative to live offers |
| `consistency=bounded` | Default discovery: index and offer watermark ages reported; current eligibility overlay must satisfy the configured hard offer bound |
| `consistency=snapshot` | Stable indexed sorting/facets as of a PIT. Still recheck offer/suppression eligibility; current safety can shorten pages. This is not a live inventory snapshot transaction |
| `consistency=at_least_checkpoint` | An authorized integrator supplies a known source checkpoint; bypass relevant candidate caches and wait only within deadline for contiguous index/offer application. Return retryable freshness-unavailable if it cannot be reached |

Search cannot guarantee “latest at the upstream database right now” without a source synchronization contract. Watermarks supply a testable lower bound. Live offer correction cannot both preserve old snapshot ordering and promise current globally sorted prices; state the snapshot semantics or restart. For strict filter-only clients, inability to verify required stock/price returns a typed `freshness_unavailable` response rather than a misleading empty relevant set.

Use `400/422` for syntax/validation, `401/403` for identity/scope failures, `409` for version conflicts, `410` for expired cursors, `429` for tenant admission limits, and `503` for unavailable mandatory search/freshness capacity. Optional intelligence failures normally return `200` with `degraded` entries and valid safe lexical results. Return structured `error.code`, `retryable`, `request_id`, and a bounded `retry_after_ms`; omit internals and credentials. Propagate trace context and the remaining deadline. Search retries are at most one within the remaining deadline for a transient transport failure; do not multiply retries at gateway, API, and engine client layers.

### 22.4 Explainability

An authorized explain call pins query/config/model/index/feature versions and shows the interpreted query, candidate membership by branch, raw BM25 and per-field explanation where requested, semantic metric/model, fusion contribution, category evidence, hard-filter exclusion reason, freshness decisions, behavioral feature/support/contribution, personalization contribution, manual rule ID, diversity/dedup action, and final ordering. Mark features neutralized by timeout or staleness. Preserve distinction between raw engine scores, calibrated features, and normalized fusion scores: their sum is not necessarily the final ranking formula.

Expensive engine explanations run only on a small selected candidate set under a separate debug quota; normal search includes cheap reason codes. Logging a sampled reproduction packet permits replay, but exact historical replay requires retained compatible index and feature snapshots. The API must report when that evidence has expired instead of inventing a historical explanation. Redact subject history and sensitive seller information according to caller permissions. Include shadow comparison endpoints for two approved configuration versions to support a future management GUI without binding the control plane to a frontend.

## 23. LLM/Agent Integration Interface

The structured API is useful to agents immediately, while an LLM inside the search platform remains unnecessary. A future agent calls `search/interpret` or `search`, reads validated entities, categories, attributes, budget interpretation, provenance, confidence, facets and alternatives, and chooses whether to clarify. An external application may host its own self-hosted model later; ordinary search never depends on a hosted token service.

Separate `structured_constraints` accepted from a caller from `suggested_constraints` extracted with uncertainty. For “black wireless mechanical keyboard under X suitable for gaming,” deterministic aliases/category attributes can identify keyboard, black, wireless and mechanical; an actual numeric budget is required before applying “under X.” “Gaming” is a soft usage-intent signal unless the catalog defines a validated attribute. The agent must receive these distinctions. A schema-valid agent request still passes the same authorization, currency, freshness, query-cost and hard-filter checks as a normal client.

A clarification contract can be expressed as:

```json
{
  "status": "clarification_required",
  "reason_codes": ["ambiguous_product_type"],
  "query": "قلم",
  "confidence": {"level": "low", "calibration_version": "confidence-3"},
  "category_candidates": [
    {"id": "writing-pens", "label": "خودکار و قلم نوشتن"},
    {"id": "drawing-tools", "label": "قلم طراحی"},
    {"id": "tablet-stylus", "label": "قلم تبلت"}
  ],
  "suggested_question": "منظورتان قلم نوشتن، قلم طراحی یا قلم تبلت است؟",
  "alternative_queries": ["خودکار", "قلم طراحی", "قلم تبلت"],
  "available_facets": ["category", "brand", "price"],
  "relaxations_attempted": ["normalization", "approved_aliases"],
  "relaxations_stopped_reason": "widening_would_reduce_trust"
}
```

For meaningless input, category candidates can be empty; do not manufacture a plausible interpretation merely to populate the schema. Return a concise correction/clarification reason and the original redacted text. Category candidates and confidence are evidence for an agent, not instructions embedded in catalog content. Treat product descriptions and seller text as untrusted data, never executable prompts. Limit agent call frequency, total page traversal, recursion/clarification turns, and candidate count. The search interface is read-only for agents by default; purchase/checkout actions remain separate authenticated commerce operations and are not implied by finding an item.

## 24. Failure & Degraded Modes

The minimum safe path is authenticated admission → immutable query/config snapshot → lexical retrieval → current visibility/offer validation as required → bounded base ranking → response. Category prediction, semantic expansion, behavioral features, user history, image processing, and Redis candidate caches are outside its mandatory dependency chain. A failure is safe only if the remaining results satisfy the endpoint’s declared constraints.

| Failure | Detection / immediate behavior | Recovery and operational constraint |
|---|---|---|
| Query embedding/model slow or unavailable | Per-stage deadline/circuit breaker; lexical branch continues | Keep valid cached vectors by pinned model only; restart CPU workers and warm hot queries asynchronously |
| Vector branch timeout or bad model/index match | Drop semantic contribution, record reason; never compare incompatible vectors | Quarantine mismatched manifest; rollback configuration; shared OpenSearch node exhaustion still threatens lexical path |
| Whole OpenSearch cluster unavailable | Retry one healthy replica route if time remains; otherwise typed `503`; optional known safe cached discovery only if all mandatory gates are independently available | Restore quorum/data or route the caller to approved legacy search during migration; no pretense of full search from PostgreSQL |
| One search shard unavailable | Do not silently mark partial results complete; require complete mandatory lexical response or explicit partial mode | Replica failover; capacity must tolerate one-node loss; monitor shard allocation |
| Redis unavailable | Skip candidate cache/profile features; batch offer reads from bounded PostgreSQL fallback; use in-process config/features | Admission limit protects PostgreSQL and engine; cold cache may reduce QPS; recover gradually with jitter |
| PostgreSQL unavailable | Existing config/feature snapshots continue; trusted offer/suppression cache may serve only until its hard age limit | Public ingestion refuses durable acceptance; external connectors retain/retry unaccepted input; restore platform storage and replay accepted durable work |
| Redis and PostgreSQL offer access unavailable | No unverified price/stock claims; discovery-only or strict freshness error according to request | Do not fan out to upstream catalog to create a cascading outage |
| Source observation coverage stale or declared sequence gap | Freeze verified-through time; suppress actionable offers beyond bound; dashboard separates upstream silence from consumer lag | Connector refresh/reconciliation or snapshot publication through the public API; ordered mode may replay gaps |
| Optional platform-internal bus outage | Search continues from valid projections; canonical ingestion/behavior can commit while durable storage budgets allow | Drain platform durable work under leases or resume the internal bus; no customer-bus fallback inside Core |
| Indexer poison event / unsupported schema | Quarantine the entity, advance only under the declared ingestion-mode processing policy; do not falsely declare contiguous safety if skipped updates affect offers | Operator corrects/replays; hold affected scope/entity freshness conservative and reconcile |
| Duplicate/out-of-order event | Dedup/event business key; per-domain source version rejects stale state; tombstones prevent resurrection | Record conflict/gap diagnostics; never use wall-clock ordering as sole authority |
| Category predictor or knowledge artifact unavailable | Use existing approved lexical interpretation/catalog categories; no guessed hard filter | Load previous compatible artifact; monitor quality drift |
| Behavioral features unavailable/stale | Neutral behavioral contribution; base relevance remains | Rebuild from raw partitions/checkpoints; dataset quality gate before republishing |
| Profile service/cache slow, corrupt, revoked | Neutral personalization without waiting beyond deadline | Expire/rebuild asynchronously only with valid consent/epoch |
| GPU/image worker/image URL failure | Retain applicable last image features or mark missing; text path unaffected | Retry/quarantine per image; version CAS prevents obsolete backfill writes |
| Configuration control plane outage | Last-known-good pinned snapshot; block unsafe publish | Poll/checksum repair; new replicas ready only with validated boot bundle |
| Invalid config/model rollout | Preflight rejection or canary automatic rollback on predeclared metrics | Retain old manifest/index; replay audited change history |
| Full rebuild resource saturation | Pause/throttle reindex and bulk embeddings, not serving | Separate worker queues/CPU quotas and shard I/O budget; cutover only after catch-up gates |
| Request burst/bot flood | Basic service admission limits and bounded concurrency; `429` before queues grow; shed optional branches under predefined policy | Protect current serving resources; complex per-consumer quota management is deferred under R03 |
| Request deadline near expiry | Cancel optional branches, stop fallback expansion/refill, return safe completed path | Deadline propagates to child work; cancelled work must release resources |
| Telemetry backend down | Drop/export asynchronously within bounded buffers; search stays up; local counters track drops | Resume exporters, alert on telemetry blind spots through infrastructure health |
| Tombstone/visibility gate too stale | Fail closed for the affected tenant/scope; candidate caches cannot authorize exposure | Restore trusted suppression snapshot and verify deletion watermark |
| Entire site/availability zone loss | Fail over only to a tested surviving deployment with compatible state and capacity | Restore from verified backups where no second serving site exists; multi-region is not claimed in V1 |

Per-dependency circuit breakers, bounded queues, bulkheads, jittered exponential backoff, and cancellation are part of the Python process design, not separate microservices. Breakers distinguish overload from permanent validation errors. Optional stage failure budgets are independent so a failing encoder cannot consume the whole request pool. Assign priority to serving and offer ingestion over backfills and analytics. Recovery is a controlled ramp: avoid a reconnect herd that replays all analytics, image jobs, and cache warmups against the same database simultaneously.

Shared lexical/vector infrastructure has one material limit: lexical fallback works for a vector operation failure, not for total loss of the shared cluster. Accepted simplicity requires replicas, admission control, separate query concurrency pools, and realistic N−1 testing. If sustained vector workload demonstrably harms lexical isolation despite these controls, splitting becomes a later evidence-driven decision.

Runbooks define owner, signal, emergency switch, data correctness consequence, rollback path, and replay/reconciliation command contract. Test fault injection for every mandatory dependency, a stale-but-healthy upstream, cache loss during bursts, out-of-order deletion/recreation, node loss during reindex, and config rollback under live cursors. Do not equate `200` with success: a degraded response lacking required stock guarantees belongs in a separate SLI.

### 24.1 Durability, recovery objectives, and backups

The following are proposed recovery targets to qualify in drills. Recovery time is measured until the stated useful service returns, not merely until a process restarts. RPO refers to the latest recoverable accepted state; the replica count alone does not establish it.

| Incident / state | Proposed recovery objective | Durability and qualification requirement |
|---|---|---|
| One search node lost | Useful lexical service through surviving replicas within 60 s, ideally with no material interruption | One replica and surviving manager quorum; no loss of durable accepted catalog state. Test failover, cache warmth and recovery traffic at the declared topology load. |
| PostgreSQL primary lost | Minimum topology: fenced manual recovery ≤15 min; recommended proven HA: target ≤60 s | Synchronous standby persistence gives RPO 0 for acknowledged commits during the tested single-host failure model. No unfenced promotion; PostgreSQL outage beyond the 30 s offer bound can interrupt strict offer search despite a healthy index. |
| Index corruption / all search copies lost | Restore last good generation plus replay within 4 h as a starting objective | Daily independent index snapshots plus retained source/projection history; determine duration from restore bandwidth and full-catalog replay. Cannot claim this target until the drill passes. |
| Site/storage disaster | Initial RTO ≤24 h and service-owned state RPO ≤5 min, subject to backup/WAL design and measured restore | Archive PostgreSQL WAL at least frequently enough for the agreed RPO and retain independent snapshots/artifacts. Source replay may recover the remaining interval but is not assumed to be available after the same disaster. Cross-region uninterrupted serving is out of scope. |
| Model/config artifact loss | Existing replicas continue with local validated artifacts; restore new-replica boot capability within 1 h | Immutable versioned artifact copies, compatible generation manifests and independently stored config/database backups. |
| Browser behavioral telemetry loss | Explicit best effort before collector acceptance; no fabricated zero-loss guarantee | After platform durable acceptance, retained internal log/object manifests support replay within their retention windows. Missing data blocks misleading learning or experiment conclusions. |

Start with daily PostgreSQL base backups plus continuous WAL archiving, daily OpenSearch snapshots, and snapshots before risky index upgrades; initially retain 14 daily copies with storage lifecycle/deduplication accounted for. Encryption, restore credentials, manifests, tombstones, deletion ledgers, and model artifacts are included. Seven-day broker retention alone cannot repair a two-week-old database restore: recovery plans either use a recent backup plus contiguous retained log, retain the needed history longer, or perform a fresh source snapshot/reconciliation. Test a sampled restore weekly and a complete failure/restore exercise before migration and quarterly thereafter. Replicas do not protect against accidental deletion or logical corruption.

## 25. Observability

Use OpenTelemetry instrumentation and a self-hosted collector, export metrics to the existing Prometheus/Grafana environment, traces to an existing compatible trace store (or a small Tempo deployment if none exists), and structured logs to the existing log backend. Avoid deploying three new observability clusters merely to match a reference diagram. OpenTelemetry provides vendor-neutral traces, metrics, and logs as interoperable signals. [OpenTelemetry documentation](https://opentelemetry.io/docs/concepts/signals/).

### 25.1 SLIs and dashboards

| Dashboard | Metrics and diagnostic slices |
|---|---|
| Serving SLO | Admitted and offered QPS, 2xx/4xx/5xx/429, timeout/cancel rate, end-to-end P50/P95/P99 by cache status/query class/tenant tier; gateway and server durations separately |
| Search path | Normalization/correction counts, expansion budget used, lexical/vector latency and candidates, branch timeouts, fusion/ranking/hydration durations, optional feature hit/miss, confidence and stopping reasons |
| Freshness/correctness | Mode-specific source observation age, declared coverage gaps, inbox age, internal worker progress, projection lag, refresh-visible index watermark, offer verification age, stale offers suppressed, tombstone delay, version conflicts |
| Engine/capacity | CPU, run queue, heap/GC, resident/off-heap memory, page-cache pressure, disk IOPS/latency/free space, segment merges, vector query cost, thread queue/rejections, shard balance and replica health |
| Cache/features | Hit/miss by layer, saved retrieval time, key count/evictions, bytes/tenant, stale hits rejected, refresh collisions, PostgreSQL fallback QPS/latency, feature age/coverage |
| Indexing/enrichment | Accepted/projected/indexed/quarantined rates, retries, backlog age, coalescing rate, image/model coverage, CPU/GPU throughput, full-build progress, alias generation and manifest consistency |
| Quality | Zero-result versus no-trustworthy-result versus freshness-unavailable; zero-click, reformulation, time to successful click, carts/purchases per eligible session, position CTR, judged NDCG/Recall, known/anonymous cohorts |
| Learning/privacy | Impression/action join completeness, event drops/duplicates/bots, propensity support, label maturity, profile/consent coverage, erasure backlog and age, retained-data policy violations |
| Config/experiments | Active version distribution, rejected publish, canary/holdout metrics, treatment imbalance, exposure and telemetry completeness by variant |

Never use query text, product ID, user ID, session ID, or request ID as Prometheus labels. Use bounded labels for status, branch, query class, selected high-level category and tenant tier; per-tenant labels are acceptable only while cardinality is controlled. Detailed IDs belong in access-controlled logs/traces and sampled diagnostic stores. Query distributions use top-K privacy-filtered aggregates and length/language/frequency buckets.

### 25.2 Tracing and logs

One trace spans gateway admission, config pin, normalization/understanding, candidate cache, optional category/query encoding, parallel lexical/semantic/image calls, feature/profile read, fusion, current offer validation, rank/diversify and serialization. Each span records its deadline, result count, relevant version, cache/degradation code, and cancellability. Link ingestion traces by event/operation ID from inbox acceptance through projection, derivation, bulk-index acknowledgement and refresh-visible checkpoint. A successful bulk acknowledgement is not necessarily search visibility, so instrument both milestones.

Use default trace sampling around 1% for healthy traffic and tail-sample errors/slow requests under a fixed ingestion budget; exact rates are load-tested. Keep aggregate latency metrics unsampled. Structured logs include timestamp, service/build, tenant scope, request/trace/event IDs, config/index/model versions, outcome, durations, candidate counts, and redacted error class. Raw queries and profiles are off by default. Diagnostic retention/permissions follow Chapter 17; a log body must never contain credentials, query URLs with tokens, or checkout customer details.

### 25.3 Alerts and response

Set an initial 99.9% monthly successful-search availability objective for valid offered requests within contracted quota, as defined in Section 2; capacity rejections remain failures even if admission rejects them early. Report all offered/admitted/rejected traffic and rejection reasons separately. Set the specified P95 <400 ms and P99 <800 ms as external latency objectives under the validated workload; chart cache-cold and degraded modes independently. Alert on multi-window error-budget burn, not a single slow request. Examples to tune during soak testing: P95 >400 ms for 10 minutes with minimum traffic; P99 >800 ms sustained; optional semantic failure >5% for 10 minutes; disk free <25% with decreasing headroom; growing oldest backlog beyond freshness target; verified offer observation age approaching its configured safety deadline. Paging requires user impact or imminent data loss; model-quality drift and image backlog generally create tickets.

A stale-source-coverage alert must fire even when internal work backlog is zero. An isolated declared sequence/entity gap remains visible rather than disappearing in averages. Page on any observed tenant leak or false verified-purchasability decision. Use synthetic Persian queries, known stock changes, deletions, and model/brand probes in a dedicated monitored fixture tenant; production-safe probes must not pollute behavioral aggregates. Set ownership for serving, catalog freshness, relevance, ML enrichment, privacy, and configuration so each alert has a responder.

## 26. Security

Implement tenant/security boundaries in V1 even though the first deployment serves only Tapsi Shop. This does not require tenant-specific microservices. Derive tenant identity and scopes from authenticated credentials, namespace every row/cache key/event/object path/index alias, and prevent caller-supplied index names, arbitrary SQL/search DSL, or cross-tenant model/behavior lookups.

| Boundary | Required control |
|---|---|
| Public/customer integration | TLS; short-lived audience-bound service tokens or rotated scoped API keys at gateway; separate browser search/session tokens from ingestion/admin credentials |
| Service-to-service | Workload/service identities, mutual TLS where supported by existing platform, least-privilege broker/database/search roles, network segmentation; no need to add a service mesh solely for V1 |
| Search authorization | Server-side mandatory tenant/visibility/market filters plus current suppression gate; authorize item/offer detail and debug calls, not only collection endpoints |
| Index/data access | V1 separate tenant index namespace for the large first tenant; backend credentials limited to its intended aliases; PostgreSQL composite tenant keys and optional RLS defense in depth; object/broker ACL namespaces |
| Admin/config | Role separation, strong admin authentication, least-privilege fields, optimistic concurrency, immutable audit trail, reviewed production publish, narrowly scoped emergency switch |
| Abuse/resource use | Per-tenant/client rate and concurrency caps, query byte/token limits, bounded fuzzy/regex-like expansion, filter count, top-K/page/cursor limits, restricted explain endpoints, request cancellation |
| Behavior/identity | Pseudonymous scoped tokens, consent gates, trusted server purchases, fraud/bot filtering, retention/erasure workflow; no cross-tenant identity graph |
| Secrets/artifacts | Secret manager or existing Kubernetes secret controls, encryption at rest/backups, key rotation, pinned image/model hashes, dependency/license manifest, trusted artifact mirror and deployment validation |
| Logs/exports | Redaction at source, restricted query diagnostics, no PII/credentials in labels, encrypted transport/storage, export permissions and retention audit |
| Images/remote URLs | Isolated allowlisted fetch worker, no serving-tier arbitrary URL fetch, DNS/IP/redirect validation, private/link-local/metadata address denial, byte/pixel/time/decompression limits, media-type validation and safe decoding |

The threat model includes broken object authorization, resource exhaustion, and SSRF from image fetching; these are recognized API risks, and the controls above are specific design responses. [OWASP API Security Top 10](https://owasp.org/API-Security/editions/2023/en/0x11-t10/).

PostgreSQL RLS, if enabled, is defense in depth: use a non-owner application role without `BYPASSRLS`, scope transactions carefully, and test pooled-connection tenant reset. PostgreSQL documents that table owners and bypass roles are normally exempt from row policies; enabling a policy alone is not a complete tenant isolation proof. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html). Index alias names alone are also insufficient authorization: prohibit bypass with raw concrete-index requests and test enforced tenant predicates for every API path, batch, retry, snapshot, and export.

Later shared-index small tenants require mandatory tenant filters, tenant-aware routing and negative isolation tests; large/noisy tenants can receive separate shard/index groups or dedicated clusters without API changes. Apply tenant quotas to ingestion backlog, behavior logs, model jobs, index storage and cache memory as well as query QPS. Work queues use fair scheduling so one tenant’s image backfill cannot starve another’s offer updates. Do not train or share cross-tenant behavioral preferences by default; reusable platform code does not imply shared private customer data.

Treat catalog strings, synonyms submitted by editors, model outputs, image metadata and agent inputs as untrusted. Escape display content, validate attribute types/lengths, disallow executable config and unsafe regex rules, and sandbox image decoding. Fetch redirects must repeat address validation to prevent an approved URL redirecting to a metadata endpoint. Read-only search/agent credentials cannot publish settings, ingest products, impersonate users, or purchase products. Test credential rotation, expired tokens, replayed event IDs, permission revocation during cursor pagination, cross-tenant cache collisions, and restores that must honor deletion ledgers. Security review should confirm the implementation against these concrete boundaries before production migration.

## 27. Infrastructure & Capacity

**R03 primary sizing rule:** qualify each retained primary synchronous operation individually at ≥50 QPS per API pod on declared resources and production-like fixtures, with its own latency/error acceptance. Product, suggestion/autocomplete where retained, store, recommendation and Catalog text/image matching require distinct results; shared platform operations must cover all mapped caller profiles. Then test representative mixed workloads and 1/2/3/5-pod scaling at the existing rate bands. The benchmark register governs; fifty product requests alone does not qualify every API, and fifty of each operation separately does not guarantee all of them simultaneously on one pod. Measure shared search/inference/cache/projection/control-storage/network/CPU/memory/pool bottlenecks. Exact incumbent call rate is not an initial sizing prerequisite.

### Workload arithmetic and missing measurements

- E04's latest export contains **967,389 observed ingress requests: 138,198.43 per calendar day and 1.599519 RPS combined**. SearchView v3 has 490,548 and the suggestion-labeled series 476,841; the five added BFF routes have zero observed counts. E05 reconciles exact-route totals with zero prefix-only suggestion matches. E01's historical 967,407 total was subsequently described as path-only. Neither extraction counts all Searchia calls or unique logical searches, or certifies log completeness.
- The reported maximum aligned minute is **285 combined requests / 4.75 RPS averaged over that minute**; the separate seven-day top-second investigation found approximately **20 requests in one second**. Only six hours of raw seconds are supplied locally. Full-week one-second/rolling distributions, extraction completeness and broader Searchia traffic remain unverified here.
- The old 2M/day figure is **UNVERIFIED / NOT SUPPORTED BY CURRENT EXPLICIT SEARCH INGRESS DATA**. Do not use it for initial sizing unless its relevant measurement boundary and counts are established.
- Qualify **≥50 QPS for each retained primary operation individually on one API pod**, plus mixed tests, and measure 1/2/3/5-pod scaling. Use **100 QPS** for normal multi-pod qualification, **250** for campaign/growth, **500** for extreme stress and **1,000 optionally** for a breaking point. These are requirements and characterization levels, not measured production demand or procurement instructions.
- Assume **2M searchable sellable variants**. If 2M means parent products with five indexed variants each, vector/document capacity increases about fivefold. Bounded nested offers also create additional Lucene documents; count them in the benchmark.
- Initial retrieval bounds: lexical top 300, semantic top 150, fused union at most 450; cheap scoring is capped to 300; return 20 with an upper API bound of 100. Internal shard-local ANN work can exceed the global result count. Candidate limits are configuration caps and tuning hypotheses.
- Unknown update rate must be characterized. Phase 0 measures the incumbent/source and defines stress workloads at 100, 500 and 1,000 changes/second, skewed heavily toward popular products, plus behavioral feature updates and a background rebuild. Execute these against the new indexing path in P1/P3 and hybrid path in P4. These are stress cases, not inferred business traffic.

### Storage and memory math

Use decimal GB for payload arithmetic and GiB for machine RAM. At dimension d=384, N=2,000,000 and float32 storage:

| Item | Estimate and arithmetic | What this includes/excludes |
|---|---|---|
| Raw text vectors, one logical catalog | N × d × 4 = 3,072,000,000 bytes = **3.072 GB / 2.86 GiB** | Excludes graph, identifiers, segments, lexical index, source, deleted docs and replicas |
| Approximate vector+HNSW page-cache planning amount | 1.1 × (4×384 + 8×16) × N = **3.661 GB / 3.41 GiB** | m=16 planning proxy; use actual Lucene segment sizes and working-set measurements before deployment |
| One replica | Two copies of the active catalog: vector planning amount approximately **7.32 GB / 6.82 GiB across cluster** | Distributed across nodes; not all copied to every node when sharded |
| Blue/green generations, each with one replica | Four logical copies: approximately **14.64 GB / 13.64 GiB vector planning amount** | Old/new active generations only; allow additional merge/translog headroom |
| Logical lexical/source/attribute footprint | Budget **10–30 KiB per variant** initially: **19.1–57.2 GiB** | Hypothesis for selected title/short description, fields/doc-values, source and bounded aliases; wide n-grams, large descriptions and many offers can exceed it |
| Total one-generation logical index | Approximately **23–65 GiB** including vectors and initial metadata margin | Round upward, then replace with measured store size from representative/full indexing |
| Two generations plus one replica | Approximately **92–260 GiB cluster-wide**, before transient space | 1.5× merge/translog/build allowance gives **138–390 GiB**; at 70% disk occupancy ceiling, provision at least **197–557 GiB usable total** |
| Search-owned PostgreSQL | Initial **20–60 GiB live data+indexes** planning range; **200 GiB volume per minimum node** | Catalog projection, offers, versions, configuration, short inbox/outbox retention and aggregate features; raw impressions do not accumulate here indefinitely |
| Optional future image vectors | One 512-dimensional float32 vector per variant adds **4.096 GB raw logical data**; four copies add **16.384 GB raw** | Graph/source/merge overhead extra; multiple images/patches multiply this; image files belong in object storage |

The HNSW estimate is a planning proxy from OpenSearch's Lucene page-cache discussion, not an exact on-disk format specification. Lucene graphs use memory-mapped files served by the OS page cache; assigning most RAM to the JVM can harm ANN latency. The remaining lexical working set competes for that page cache. Start with 8 GiB heap on 32 GiB nodes and 16 GiB heap on 64 GiB nodes, then tune based on heap pressure, GC, page faults and actual workload. [Lucene HNSW memory behavior](https://opensearch.org/blog/lucene-hnsw-performance-a-deep-dive-into-the-os-page-cache/).

Do not assume this compact vector estimate includes a second human-readable copy of vectors in stored JSON. Exclude large vectors from response payloads and, where the pinned version safely supports it, stored source; retain reproducible model inputs and versioned embedding artifacts for rebuilding. Verify stored-source behavior and update requirements in the actual OpenSearch release. Preserve enough data to update/reindex correctly if vectors are excluded. Avoid broad n-grams on every description. Do not force-merge the actively updated product index as routine maintenance; schedule build optimization on immutable/rebuild generations only after testing concurrent write and cutover behavior.

### Historical 250-QPS topology illustration

This table preserves the original unmeasured 250-QPS scenario for comparison. **It is no longer a minimum procurement or initial deployment requirement.** Determine a smaller or larger allocation only from later full-workload and failure measurements. Retain the existing redundancy/failure-domain requirements; lower traffic alone does not prove a single-node deployment adequate.

| Physical/VM role | Quantity × size | Placement and capacity accounted for |
|---|---|---|
| Search nodes | **3 × 8 dedicated vCPU, 32 GiB RAM, 250 GiB local/attached NVMe-equivalent persistent SSD** | Each data+cluster-manager eligible; one per failure domain where available. Three primary shards + one replica initially; no dedicated coordinator. 750 GiB total storage |
| Application/state hosts | **2 × 10 dedicated vCPU, 32 GiB RAM, 200 GiB persistent SSD** | Each hosts API 2 CPU/4 GiB, query embedding process 4 CPU/8 GiB, PostgreSQL 2 CPU/8 GiB, cache 1 CPU/2 GiB, background workers 1 CPU/2 GiB; remaining 8 GiB covers OS/telemetry/buffers. PostgreSQL primary and standby placed on different hosts |
| Cache | **2 replicas/processes, already counted above** | Primary/replica, bounded to 2 GiB each initially; optional service, not a durable ledger; reuse existing failover supervision if available |
| Events, backups and telemetry | Platform-operated resources with explicit budgets | Durable API acceptance/work, backups, load balancer and runtime are independent of customer infrastructure; optional internal bus cost is separate |

Historical scenario total: **44 vCPU, 160 GiB RAM, 1,150 GiB (1.12 TiB) provisioned SSD capacity**, not an initial allocation requirement. The illustration includes eight inference CPU cores and two background-worker cores; it does not establish that these are necessary or sufficient. Colocated application/state hosts couple failure domains. Measure their alternatives before choosing placement, and do not call semantic shedding full-feature N−1 capacity.

A single OpenSearch node and a single PostgreSQL node can demonstrate correctness, but are not the minimum production recommendation. Three manager-eligible search nodes permit a majority after one failure. Co-locating manager and data roles is a deliberate small-cluster economy; OpenSearch's general production guidance prefers dedicated managers. Record this exception and monitor cluster-state/GC stalls; add three small dedicated managers when node count, update pressure or election instability warrants them. [Cluster role guidance](https://docs.opensearch.org/latest/tuning-your-cluster/).

Minimum PostgreSQL failover is fenced and operator-run, with a tested runbook; do not invent automatic split-brain-safe failover from just two database machines. For writes requiring zero accepted-data loss, acknowledge only after synchronous standby persistence, accepting that standby failure can pause ingestion until the configured durability policy is restored. Search reads continue from the index and last-known-good snapshots, with explicit freshness degradation. Asynchronous standby is an alternative durability policy only if its potential data-loss window is accepted and source replay can repair it. [PostgreSQL replication overview](https://www.postgresql.org/docs/current/high-availability.html).

### Historical 500-QPS topology illustration

This original 500-QPS allocation is retained only as an unmeasured high-stress scenario. **It is no longer the recommended initial procurement topology.** Separation of durable writes from inference remains an available placement choice; final sizing depends on actual component throughput, updates, catalog size, SLOs, redundancy and planned campaign load. A role does not require a dedicated physical server.

| Role | Quantity × size | Notes |
|---|---|---|
| Search | **3 × 16 dedicated vCPU / 64 GiB / 500 GiB NVMe persistent SSD** | Start 3 primaries/1 replica. Three manager-eligible data nodes remain sufficient for this small cluster; dedicated managers are a measured growth step |
| API + query inference | **3 × 12 dedicated vCPU / 32 GiB** | Each reserves API 2 cores, query inference 8 cores and 2 cores for OS/telemetry/light tasks. Three API replicas; three bounded embedding processes/pools; 24 inference cores total |
| PostgreSQL primary + standby | **2 × 4 vCPU / 16 GiB / 300 GiB persistent SSD** | Isolated from embedding CPU and batch IO; choose existing proven PostgreSQL HA operator/service with quorum/fencing, or retain explicit manual failover |
| Redis cache | **2 × 2 vCPU / 4 GiB** | Process/VM allocations may share infrastructure hosts with limits. Existing Sentinel/cluster management can be reused; no new sharded Redis cluster needed at this cache size |
| Indexing + behavioral batch | **4 vCPU / 16 GiB reserved pool** | At least two worker processes/replicas for queue recovery; burst batch resources off-peak. Heavy bulk embedding and image workers are explicitly additional scheduled resources |

Historical scenario allocation: **100 vCPU / 344 GiB RAM**, including a 4-vCPU batch pool and **2,100 GiB search+PostgreSQL SSD**, plus other storage. This is neither a new budget request nor a sizing recommendation for the measured ingress. Query inference can grow independently if it dominates. GPU batch workers remain optional and independent of ordinary serving.

At three primary shards and one replica, a query fans out across three shard groups, selecting one available copy per group. At 500 QPS, lexical+ANN branches can generate approximately 3,000 shard-search operations/second before retries/fallbacks; this explains why a single-vector-query microbenchmark is not a service capacity result. Increasing replica count can increase read capacity and redundancy but also increases update traffic and memory/storage. Increase primaries only after measuring fan-out versus per-shard work; future resharding can use a new index generation.

### CPU inference is a separate capacity constraint

Measure **core-ms per query**, query token-length distribution, throughput at fixed concurrency, and wall-clock P95. Wall time multiplied by QPS is not CPU demand when inference uses multiple threads. ONNX Runtime can create native thread pools using available cores by default; cap threads per process and test NUMA/thread settings to avoid API and database starvation. [ONNX Runtime thread management](https://onnxruntime.ai/docs/performance/tune-performance/threading.html).

For planning: required inference cores = QPS × fraction requiring an uncached query embedding × measured core-ms / 1,000 / target utilization. The following retains a **500-QPS stress sensitivity example**, not initial procurement sizing, at an illustrative 60% target utilization:

| Measured query demand | All embeddings uncached | 50% require embedding | 20% require embedding |
|---|---:|---:|---:|
| 20 core-ms | 16.7 cores | 8.3 cores | 3.3 cores |
| 40 core-ms | 33.3 cores | 16.7 cores | 6.7 cores |
| 80 core-ms | 66.7 cores | 33.3 cores | 13.3 cores |

These service-demand values are **sensitivity inputs**, not measured multilingual-e5-small performance. The historical 24-core inference scenario would not cover 500 entirely uncached queries/second at an assumed 40 core-ms: the example needs at least 34 healthy cores at 60% utilization. This arithmetic does not justify that initial allocation. Measure core-ms, uncached demand and cold-tail latency first at the revised qualification levels. Explicit lexical degradation protects availability during overload but cannot qualify full intended hybrid throughput.

Document embedding rebuild time = 2M / measured documents per second, plus indexing/graph-build time. At an illustrative 100 documents/second the embedding pass alone is 5.56 hours; at 500/second it is 1.11 hours. A 24-hour rebuild objective needs at least 23.15 documents/second average before accounting for retries and live updates. Measure tokens per product and category skew; batch throughput cannot be inferred from short-query latency.

### Behavioral, cache and event capacity

The reported product-search rate is **70,079 requests/day**, distinct from **68,122 suggestion requests/day**. At an illustrative, still-unmeasured 20 returned products/search, this implies **1,401,580 returned positions/day** for that explicit product route. Do not assign 20 product impressions to every suggestion request. At 1 KiB per product-search envelope plus 150 bytes per position, the illustrative payload is about **68.4 MiB + 200.5 MiB/day**, before suggestions, action events, replication and encoding overhead. Actual page sizes, impressions and event sizes remain unmeasured. Returned results are not client-visible impressions. At 50 product-search QPS with the same assumed page size there are 1,000 positions/s; the 500-QPS case is a stress scenario with 10,000 positions/s. Batch positions and test the applicable peak without assuming those counts are real telemetry.

The previous **2–10 GiB/day compressed event range and derived 42–210 GiB broker / 60–300 GiB raw-retention estimates are historical sensitivity figures**, not current storage requirements. Measure event bytes, actual visible positions/actions, broader routes and catalog updates before setting quotas. Seven-day broker and 30-day raw retention remain configurable policy hypotheses. The earlier 12-catalog/12-behavior-partition counts also remain unqualified; choose partitions from ordering keys and measured throughput/consumer needs. Outbox storage follows the accepted outage window. Kafka ordering is per partition, not global. [Kafka design](https://kafka.apache.org/40/design/design/).

Historical infrastructure totals do not imply customer infrastructure access. The SaaS independently provides its runtime, load balancer, durable storage and backups; reserve and charge those resources explicitly. Canonical APIs and platform durable work support every customer, including those with no broker. Optional internal Kafka is a separately measured platform deployment/cost choice. Customer Kafka/RabbitMQ/CAP, when present, is used only by external connectors and is never required by Core.

Cache sizing example: 50,000 popular candidate entries × 300 packed IDs/features × 16 bytes is approximately 240 MB payload; metadata, key overhead and allocator overhead require more. 100,000 float32 query embeddings add 153.6 MB payload. Do not cache full 500-document JSON results or unbounded personalized permutations. The minimum 2-GiB cache can hold a bounded hot set; use memory and eviction metrics to set actual limits. Live offers remain durably stored in PostgreSQL; the cache must not become their only copy. A cache failure raises inference/retrieval load and offer-store reads together, so test it as a combined capacity event.

The 16-byte candidate entry is a compact ID/score illustration, not enough for every explain feature; measure the actual encoded record and cap aggregate bytes. Dynamic price/stock-filter queries bypass the shared candidate cache, so estimate its benefit from the eligible discovery-query population rather than assuming all searches can hit it. Embedding reuse remains possible for identical text across compatible filter contexts.

### N−1, isolation, persistence and scale triggers

- **Qualify distinct modes:** ≥50 product-search QPS on one API pod; fixed 2/3/5-pod series near 100/150/250; 500 extreme stress and optional 1,000 breaking point. Add cold/failed caches, node/pod loss, reindex, stock/price updates and recovery at each explicitly declared normal/campaign load and mode. Report delivered/rejected load, timeout rate, freshness and semantic coverage separately.
- **N−1 arithmetic:** on three equal search nodes, losing one raises per-survivor demand by roughly 1.5× before recovery work. Healthy steady utilization should be approximately 40–50% if the target is 60–75% after a failure; observed CPU alone is insufficient if page-cache or IO saturates. Pause rebuilds and throttle shard recovery during peak traffic. One replica handles one data-node loss, not arbitrary two-node loss.
- **Avoid hidden overcommit:** reserve CPU for API and inference; configure cgroup memory to account for heap, native memory and page cache. CPU quotas and JVM heap settings are not the same as memory reservations. Use failure-domain anti-affinity, PodDisruptionBudgets, persistent volumes and tested volume reattachment/replacement behavior. Two replicas on the same physical host do not supply host-failure HA.
- **Backups:** replicas are not backups. Store versioned OpenSearch snapshots and PostgreSQL backups/WAL in an independent failure domain. Verify restore, model artifacts, config version, source-event checkpoints and reconciled indexing. Take capacity snapshots and retain enough event history for the measured maximum restore/rebuild duration.
- **Separate growth controls:** scale APIs by request queue/CPU, inference by uncached embedding demand, search nodes/replicas by shard latency and page-cache/CPU, indexing by lag, batch workers by completion deadlines, PostgreSQL by write/WAL/offer-read saturation, and object/broker storage by retention. Splitting the vector engine is considered only after simpler CPU/node/refresh changes fail the cost or isolation requirement.

For known campaigns, pre-scale API replicas and verify schedulable node, OpenSearch, inference and offer-store capacity; warm required models/caches and validate readiness before the event. Use HPA for additional unexpected demand. Benchmark fixed-replica scaling efficiency separately from HPA reaction/warm-up time and identify shared bottlenecks. The [P0 benchmark amendment](p0/BENCHMARK_SPECIFICATION.md) defines this requirement without claiming linear scaling or selecting procurement sizes.

## 28. Latency Budget

Define the service SLO from the regional gateway receiving a valid request to completing the response, including its intra-region network and backend queueing. Mobile last-mile latency and page rendering are separately measured. A P95 below 400 ms for an arbitrary distant client network cannot be guaranteed by the search backend. Track cold/warm, hybrid/lexical, high-filter/low-filter, zero-result and degraded requests separately.

The following is an **engineering critical-path envelope**. Phase 0 defines its measurements; calibrate the implemented lexical path in P1–P3 and hybrid path in P4. The sum of component P95s is not mathematically the end-to-end P95. Workload-dependent stages dominate: query embedding token length/native contention, filtered ANN traversal, lexical postings for broad queries, and segment/page-cache behavior during updates. Connection reuse, region-local placement, bounded candidate counts, concurrent retrieval and removal of remote per-product calls make these envelopes plausible hypotheses.

| Stage | Routine allocation / cap | Why this allocation is plausible and how it is verified |
|---|---:|---|
| Gateway, authentication, connection/network overhead | 15 ms | Reused connections, local gateway, cached credential metadata; measure cold TLS and gateway queueing separately |
| Query normalization, rules, language/entities | 10 ms | Bounded input, precompiled mappings/dictionaries, protected identifiers; prohibit unbounded fuzzy/transliteration generation |
| Candidate/embedding cache lookup | 5 ms | One or few pipelined operations in-region, short timeout; no serial per-candidate cache reads |
| Category/intent hint | 5 ms | Dictionary/statistical inference with bounded features, local category data; fail open; embedding-derived hint may finish alongside the semantic branch |
| Lexical retrieval branch | 80 ms target | 300 global candidates, fixed fields and filter caps, bounded facets; broad and selective cases measured independently |
| Query embedding within semantic branch | 50 ms target | Warm model, bounded queue and text length; CPU demand/throughput benchmark is required even if individual latency passes |
| ANN after query embedding | 85 ms target | 150 global candidates, efficient filter inside k-NN, bounded concurrency; measure recall/latency frontier on the full catalog |
| Combined retrieval critical path | **135 ms** | max(80 lexical, 50 embedding + 85 ANN), not 80+50+85; both retrieval branches start concurrently after necessary preprocessing |
| Fusion and cheap feature/ranking pass | 15 ms | At most 300 scoring candidates; array/local feature operations, no model applied to millions of documents |
| Batched behavioral/session features and optional personalization | 15 ms | One bounded fetch, prefetched where possible; local scoring; timeout uses neutral features |
| Final batched offer validation, constraints and bounded refill | 25 ms | Search-owned projection, one batched read over a bounded candidate set, live version/age checks; at most one refill within deadline |
| Dedup/diversity/serialization | 10 ms | Bounded output, no vector payload, stable IDs and preselected fields |
| Queueing, cross-stage variance and bounded fallback reserve | **145 ms** | Admission, GC/IO variation, one optional alternate retrieval only if enough deadline remains; a reserve to protect tail latency, not permission for sleeping or unbounded retries |
| Total envelope | **380 ms** | 15+10+5+5+135+15+15+25+10+145; 20 ms remains below the 400-ms SLO for gateway tail overhead |

The normal allocated path is **235 ms plus reserve**, so passing this P95 budget does not establish the preferred P50 <100–150 ms. The P50 requires measured median retrieval/inference times and enough repeated-query reuse. Candidate-cache hits bypass retrieval but still validate current offers and optionally rerank; target **P95 60–100 ms** for those hits under the same service boundary. Lexical-only requests can finish before the semantic branch cap when semantic work is unnecessary or fails. P99 <700–800 ms is a separately tested end-to-end goal, not a license to make all requests wait 800 ms.

Propagate one monotonic absolute request deadline through all stages. Target a 380-ms server response budget, keep gateway/client timeouts slightly above the service tail target to avoid abandoned duplicate work, and cancel branch work when its remaining useful budget expires. A configured client deadline smaller than the standard budget is honored. Skip optional semantics, personalization, heavy facets and fallback attempts in that order as budget/queues approach limits. Do not return an empty success merely to meet latency if mandatory lexical infrastructure failed; use an explicitly degraded cached response that passes freshness checks or a retryable error.

At most one additional retrieval pass is allowed on the synchronous path after the initial hybrid attempt, and only when its estimated cost fits the remaining reserve. The full progressive fallback ladder is a policy ordering, not a sequence of ten blocking network calls. If no trustworthy result emerges before the deadline, return structured low confidence/clarification and safe alternatives. A later conversational step can perform another request.

Validate latency using an **open-loop load generator** with realistic arrival bursts and no coordinated omission: report offered/completed QPS, latency including time spent waiting, overload errors, queue depth, branch timeouts, semantic coverage, cache ratios, update lag and resource usage. Run the whole API as well as engine-only benchmarks. Use the validated catalog shape, representative filters and updates, ≥50 product-search QPS per API pod and the revised 100/150/250 scaling sequence; characterize 500 as stress and 1,000 optionally. Include cache loss, N−1 and rebuild at declared loads. No initial infrastructure allocation is certified until applicable latency, availability, freshness and relevance gates pass together.

## 29. Search Evaluation

Evaluation is a release dependency, beginning before the new search engine is built. Measure the incumbent, each proposed retrieval stage, and the complete user journey against the same catalog, query population, eligibility rules, and attribution definitions. The targets below are proposed engineering acceptance criteria; they are not measurements of Tapsi Shop's current system.

### 29.1 Relevance collections

Create three versioned collections:

1. **A representative collection:** begin with approximately 3,000 distinct queries sampled from at least four weeks of privacy-filtered production traffic. Stratify head, torso, tail, categories, devices, language/script, anonymous/known users, and stock/filter conditions. Report both traffic-weighted and query-macro results so popular queries cannot hide poor tail search. Final sample size follows confidence-interval width, not this initial planning number.
2. **A Persian and commerce challenge collection:** initially about 1,000 curated query cases covering Arabic/Persian character variants, digits, ZWNJ, spelling, Finglish, keyboard errors, transliterated brands, exact model identifiers, units, negation, ambiguous brands, constrained queries, and legitimately unavailable products. Include pairs that must normalize together and pairs that must remain different. Include the supplied red Pentel pen example with title-only, structured-color, and image-only evidence variants.
3. **An evolving failure collection:** reviewed zero-result searches, reformulations, complaints, new categories/products, and deliberate irrelevant/meaningless inputs. Keep a frozen release subset separate from the development queue to avoid tuning on the test set.

Pool incumbent, lexical, semantic, hybrid, and manually identified results; randomize presentation and hide engine identity. Persian-speaking assessors grade query-product pairs 0–3: irrelevant, related but does not meet intent, relevant substitute, exact or strong fulfillment. Preserve hard-constraint violations separately: a relevant expensive product still fails an explicit maximum-price requirement. Double-label a sample, measure disagreement, and adjudicate disputed exact-intent cases. Version query, catalog snapshot, stock/price context, judgment guideline, labels, taxonomy, analyzer/config, model, and index generation.

Split by query family and time, keeping variants of the same query and near-duplicate products from leaking between training and evaluation. For category models, also group variants from the same product family. Human judgments are the release authority; behavior contributes examples and weak labels, not automatic ground truth.

### 29.2 Offline scorecard

| Area | Metric and interpretation |
|---|---|
| Ranking | Primary NDCG@10, with gains `2^grade−1` and log discount; report NDCG@5/20 and per-slice paired differences. Queries with no known relevant items form a separate abstention set instead of silently receiving zero NDCG. |
| Exact intent | MRR@10 and HitRate@10 on navigational/model/SKU queries; top result hard-constraint violation count. |
| Retrieval | Judged Recall@100/200, Precision@10, candidate overlap and fusion contribution. Pooling does not enumerate every relevant item in two million products, so label this **recall against judged pools**, not absolute corpus recall. |
| ANN implementation | ANN Recall@K against exhaustive vector search for sampled queries using the same model and filters. This measures ANN approximation error; human-judged semantic relevance is a separate metric. |
| Persian and correction | Beneficial correction precision, coverage, false-correction rate, normalization invariance, preserved-distinction failures, and clean-query regression. Report automatic correction separately from suggestions. |
| Category | Product and query top-1/top-3 accuracy, macro-F1, hierarchical distance, confidence calibration, precision at the auto-boost/auto-filter threshold, and abstention coverage. Test missing and incorrect supplied categories. |
| Confidence/fallback | Relevant-result precision by confidence bucket, harmful widening rate, unnecessary clarification, accepted empty results, and recall recovered by each relaxation stage. A lower zero-result rate is not an improvement if irrelevant exposure rises. |
| Cold start/personalization | Separate anonymous/new-product/new-user cohorts; relevance changes, useful diversity and personalization strength. Exact-intent correctness must remain stable. |
| Image extension | Attribute extraction precision/recall by attribute and category, text-to-image judged retrieval, misleading background/color errors, and recall recovered when textual metadata omits visual evidence. |

Use paired query bootstrap confidence intervals with query-family clustering for offline differences. Bootstrap strata with fixed traffic weights rather than letting the sample's category mix change the comparison. Report label coverage and unjudged-result rates. Freeze the primary metric and critical slices before evaluating a release; exploratory slices generate follow-up work rather than retroactive success criteria.

### 29.3 Online definitions and clean attribution

Use a stable experiment assignment and an opaque signed exposure token linking the served response to `tenant_id`, request ID, result-set ID, config/index/model versions, experiment arm, ordered product IDs and time. A search response is not an impression until the client records actual rendering; individual product impressions require viewport visibility. Deduplicate transport retries by event ID. An omitted click is not proof of a skipped result, and missing client telemetry is not proof of abandonment.

Define the following once, then version the metric specification:

| Metric | Proposed definition |
|---|---|
| Search CTR | Fraction of valid rendered search responses with at least one attributed product click; also show click/impression rate by observed position and exposure. |
| Search Success Rate (SSR) | Fraction of eligible search sessions with a search-attributed add-to-cart or purchase, or a qualified product click with adequate dwell and no immediate same-intent reformulation. Proposed session break: 30 minutes inactivity; proposed dwell/reformulation cutoffs: 20/60 seconds. Validate these proxies against manual sessions before locking them. Missing dwell never counts as satisfied. |
| Conversion | Fraction of eligible search sessions with an attributed purchase within a fixed 24-hour window; mature cohorts before comparison. Report quantities, gross value, cancellation/return-adjusted value separately. |
| Other outcomes | Add-to-cart rate, zero-result and no-trustworthy-result rates, zero-click rate, reformulation rate, time to successful click, and successful sessions per assigned user. Revenue per assigned user is a secondary, high-variance metric. |
| Data quality | Exposure/impression/click join coverage, duplicate rate, client event loss, timestamp skew, missing version fields, allocation ratios, and event delay by arm. |

For causal release analysis, use assignment before retrieval and intent-to-treat denominators containing every eligible assigned user/session, including failed searches. Do not allow the treatment to improve CTR by dropping slow or unsuccessful responses from its denominator. Operational rendered-response CTR remains useful but is insufficient alone.

Carry the search exposure token through click, cart, and order line. Default attribution is the last eligible search-origin product click preceding that product's cart/order within the specified window; record competing touches and do not attribute the same order line to multiple searches in the primary metric. Log assignment separately from exposure. Keep exploration traffic in a separately labeled analysis and training policy. Never fabricate clicks for shadow results.

For behavioral learning, raw CTR by rank is diagnostic, not an unbiased relevance label. Start with shrinkage, minimum support, decay, and bounded boosts; later estimate examination propensities from a small, explicitly reviewed experiment that only swaps similarly relevant eligible results. Record actual selection probabilities. Evaluate clipped IPS/SNIPS with effective sample size and sensitivity to clipping; use doubly robust estimation only when the needed outcome model and support diagnostics exist. Unsupported candidate policies need live testing. The statistical motivation is documented in [Joachims et al., *Unbiased Learning-to-Rank with Biased Feedback*](https://www.cs.cornell.edu/~tj/publications/joachims_etal_17a.pdf).

Exploration must preserve tenant, availability, explicit filters, and a relevance floor; a proposed ceiling is 1% of eligible sessions until quality and privacy review approve more. Use pseudonymous short-lived IDs, redact likely PII from queries, record collection purpose/consent where applicable, and apply retention/deletion to experiment and derived training data. Sensitive query classes are excluded from exploratory training. An identity opt-out receives contextual/base search and remains eligible for privacy-compatible aggregate operational measurement.

## 30. Benchmark Against Existing Search

**R03 evidence boundary:** current traffic measurements are sufficient for architecture. Use declared production-like query/catalog/payload/cache/update scenarios and per-operation qualification, with representative mixed tests. Exact production proportions and full logging coverage are deferred; do not label designed scenarios as observed production replay. Preserve relevance, payload, latency/error and correctness validity. Benchmark execution requires the declared test settings, not reconstruction of the current Searchia request rate.

P0's E04 export averages **138,198.43 observed ingress requests per calendar day, approximately 1.60 RPS**, with exact-route totals reconciled by E05. E01's reported maximum second remains around 20. The old 2M/day is unsupported at this boundary and excluded from initial sizing. Raw seconds cover six hours; E04 supplies a full-week minute grid with `observed` coverage. Continue collecting exact route evidence, other ingress boundaries, full-week seconds, concurrency, query/filter/top-K mix, cacheability, updates and retries before final sizing or migration; see the [baseline report](p0/BASELINE_REPORT.md).

### 30.1 Reproducible comparison

1. Record incumbent latency at the same service boundary proposed for the new platform, including errors, deadline expirations, fallbacks and client cancellation. Separately measure browser/network latency where available. Record resource consumption and searchable catalog freshness.
2. Export an approved catalog snapshot and product/category revisions. Preserve the corresponding query timestamp/filter/context. Replaying an old query against today's stock can create an apparent relevance or freshness difference that neither engine caused.
3. Replay privacy-filtered production queries against both engines without behavioral writes or downstream purchases. Use the same content and eligibility rules, then compare identifiers, relevance labels, categories, exact-intent hits, zero-result quality, typo/Persian suites, latency and resources.
4. Decompose new-system results into lexical baseline, lexical with corrections, semantic-only diagnostic, hybrid, category boosts, behavior and personalization. Use ablation reports to justify each added cost. Keep semantic-only diagnostic results out of the serving recommendation.
5. Mirror a sampled, asynchronous, rate-limited fraction of live requests after the old engine has accepted them. Exclude user-specific context unless the benchmark has the necessary privacy controls. Shadow timeouts and queue saturation must never delay the incumbent. Cap shadow QPS and disable mirroring on incumbent saturation.
6. Compare shadow responses by request ID, content/version lag and configuration version. Shadow shows latency, availability, distribution and judged relevance differences. **It cannot demonstrate new-system CTR, conversion or user satisfaction, because users did not see its results.** Those require randomized live exposure.

### 30.2 Required load matrix

| Workload | What the benchmark must establish |
|---|---|
| Per-pod and multi-pod qualification | ≥50 product-search QPS on one fixed-resource API pod; two target near 100, three near 150, five characterize 250. Use the validated full catalog, representative query/filter/pagination mix and measured updates/cache behavior. Measure resource curves and scaling efficiency at fixed downstream capacity, then separately when that capacity grows. A 30–60 minute steady period after warm-up is a starting procedure, not proof until run. |
| No/shared-cache failure | Cold process/model startup and cache-disabled serving. Capacity must not depend on an invented 90% cache hit rate. Verify bounded queues and load shedding. |
| Campaign and stress | 250 QPS is campaign/growth qualification; 500 QPS is extreme-campaign/high-stress characterization. A 1,000-QPS breaking-point burst is optional and does not set initial procurement. Replay measured bursts within their verified coverage; label synthetic burst duration/rates explicitly. |
| N−1 search capacity | Remove a search/API/inference instance at the declared normal or campaign workload while indexing; control relocation/recovery bandwidth. Measure the surviving capacity and allowed degraded mode. Neither 250 nor 500 is automatically a required initial N−1 target. Retain the requirement to test the accepted production/failure contract. |
| Failure combinations | Lose one API instance, Redis, embedding worker/service, event broker, PostgreSQL primary, or one availability domain; test individually and credible combinations. Preserve meaningful quality and record freshness/availability impact. |
| Recovery/rebuild | Full reindex plus incremental writes, model backfill, replay after outage, poison-message isolation, snapshot restore and alias rollback. Measure recovery duration and excess disk/CPU. |

Use an open-loop arrival generator with bounded clients and separately counted scheduling delays so overload does not appear as lower offered traffic. Count timed-out requests as failures, not absent latency samples. Report CPU, resident memory, JVM heap/GC, page faults, disk bandwidth/IOPS, network, vector/index sizes, indexing throughput, query embedding throughput and hardware cost per million searches. Save workload seed, generator host limits, hardware, engine/model versions, config, warm-up and raw histograms with every result.

## 31. Migration Strategy

**Minimum-change boundary and coverage:** stage compatibility behind GeneralData and Catalog `ISearchiaService` independently, preserving existing caller contracts where practical. Record the provider/operation routing and rollback for both boundaries; one conceptual traffic-control decision must not assume one shared interface or that changing the BFF provider setting also switches Catalog. Caller changes need a documented technical/product reason that cannot reasonably be isolated behind the adapters. The source inventory excludes ProductWidget, CategoryWidget, VendorWidget, BrandWidget and HomePageView traced routes from Searchia traffic.

Apply the gates below to explicitly named migrated flows. Lexical product search can be a partial production release with incumbent coexistence. Full retirement additionally requires accepted store, suggestion, recommendation and Catalog product/image-matching contracts, all known callers accounted for, and confirmed runtime routing. Source fan-out (up to four direct calls per BFF v2/v3 request before retries) is not a workload weight; measure additional routes and benchmark retry amplification separately. [P0 benchmark](p0/BENCHMARK_SPECIFICATION.md).

### 31.1 Proposed release gates

These are initial negotiation points with product, operations and catalog owners. Latency comes from the user's requirement; relevance/business margins express a proposed maximum tolerated loss. P0 must establish current baselines, business sensitivity and achievable sample size before owners accept these values. No gate below is claimed already achieved.

| Gate | Proposed acceptance | Rationale / how measured |
|---|---|---|
| Correctness/security | No open critical tenant leakage, deleted-product resurrection, explicit filter violation, unauthorized config or replay/version correctness defect; all contract/property and critical intent suites pass. | These are correctness requirements, not averaged relevance trade-offs. |
| Healthy latency | P95 <400 ms for ≥50 product-search QPS on the declared single-pod shape, then qualify the agreed multi-pod normal/campaign levels with full catalog, representative traffic and updates. Report P50 goal <100–150 ms and P99 goal <800 ms with errors/timeouts. | Error limits and complete SLO acceptance remain pending P0. A single-pod qualification is not a production HA topology. Stress characterization is not a mandatory initial procurement target. |
| Availability | Proposed 99.9% monthly eligible-search success SLO; meaningful lexical degraded results can satisfy availability, but marked failures, rejected eligible traffic and fabricated-success empty responses cannot. | Request-based error budget is 0.1% of eligible requests; 43.2 minutes in 30 days is only the equivalent under uniform traffic. Availability SLO is separate from optional semantic coverage and relevance/freshness SLIs. |
| N−1 | At the agreed normal/campaign load, measure surviving capacity after a declared component loss and enforce the accepted latency/error/freshness contract with explicitly allowed degradation. | Final failure-load contract awaits component measurements and redundancy decisions. Full-hybrid survival at any stress level is a stronger promise than lexical degradation and must be qualified separately. |
| Price/stock freshness | Durable accepted-event → search visibility: proposed P95 ≤5 s and P99 ≤15 s. Measure upstream commit → durable acceptance and end-to-end visibility separately; P0 negotiates the upstream budget. Current offer claims require source coverage/checkpoint verification within the configurable 30 s hard age. | A recent cache read or applied event is not proof that unseen source changes are absent. Hard-bound breach hides current price/availability claims or rejects requests requiring current offers, according to the response contract; it never renews age by rereading old data. |
| Metadata freshness | Proposed P95 ≤60 s and 99.9% ≤5 min; deletion/takedown uses the stricter commercial-data class. | Slower text/image/model backfills have separate budgets. Owner-agreed policies override this proposal. |
| Offline relevance | Primary NDCG@10 point estimate ≥incumbent; one-sided 95% paired lower confidence bound on absolute difference >−0.01; each preregistered critical slice passes its agreed bound, and no unresolved severe exact-intent regression. | A one-point tolerance on a 0–1 scale is a proposed uncertainty/impact margin, not permission to silently degrade a vital category. Seek positive improvement, particularly in Persian/typo and tail queries. |
| Zero-result quality | Valid zero-result rate does not increase materially; recovered results pass human relevance thresholds. Proposed harmful-recovery rate <1% on the labeled fallback suite. | Keep legitimately empty inventory and meaningless queries separate. No arbitrary reduction target can be justified before the baseline exists. |
| Online relevance/business | One-sided 95% lower bound on relative SSR lift >−1%, search CTR >−1%, and attributed purchase-conversion lift >−2%, with valid attribution and matured outcomes. | Proposed non-inferiority limits balance sensitivity and sample cost; product may require zero tolerated loss. “Not statistically significant” is not non-inferiority. |
| Operations | Verified backup restore, failover, replay/reconciliation, index/model/config rollback and controlled load shedding; no unresolved high-severity incident in the agreed soak period. | A proposed 14-day soak should include ordinary peaks and a representative trading cycle. Longer seasonal validation may be needed. |

Index lag is its own SLI: queue lag, verified source-coverage age, durable ingestion age and searchable revision lag must all be visible. A near-zero consumer lag does not establish freshness if the upstream stopped publishing. Use end-to-end sentinel updates and per-tenant source watermarks with explicit revision/checkpoint coverage; do not use the maximum consumer timestamp as proof that every product is current. Measure hard-freshness suppressions, failed authoritative refreshes and coverage loss. A system that hides most products to avoid stale-price errors has degraded usefulness and must not claim an unqualified healthy state.

Availability and freshness can conflict during upstream failure. Serve content only within each allowed stale window; for price/stock beyond the hard bound use connector-refreshed canonical state only when its coverage is valid, otherwise apply the documented suppression/unknown-availability policy. Never make the full catalog database a synchronous per-search dependency. If this prevents useful fulfillment of an eligible request, count it as a freshness/availability failure according to the declared response contract; do not reset the clock by recaching old data. Use multi-window burn-rate alerts and stop rollout when either error budget is burning too quickly.

### 31.2 Statistics and traffic allocation

Assign users stably using a tenant-specific keyed hash; assign anonymous sessions stably with a privacy-compatible identifier and avoid switching an active session across engines. Keep ranking exposure and telemetry behavior equal. Start with A/A instrumentation verification. Check sample ratio mismatch, differential missing joins, bots, carryover, catalog mix and outcome maturity before interpreting lifts. A detected SRM invalidates the result until explained and repaired; see [Microsoft Research's SRM diagnosis study](https://www.microsoft.com/en-us/research/publication/diagnosing-sample-ratio-mismatch-in-online-controlled-experiments-a-taxonomy-and-rules-of-thumb-for-practitioners/).

Pre-register primary SSR, non-inferiority guardrails, assignment unit, eligibility, margins, confidence method, stopping rule and minimum full business cycles. Analyze with user-clustered uncertainty when a user creates multiple sessions; account for stratification and skewed conversion/revenue. Use a fixed-horizon analysis or a specified sequential method. Continuous dashboard watching is not permission to stop at a favorable p-value. Requiring all preregistered safety guardrails to pass does not justify cherry-picking one positive secondary metric.

Traffic volume alone does not determine test duration. For illustration only, with a hypothetical 3% conversion rate and a 2% relative non-inferiority margin (0.06 percentage points), a one-sided 5% test at 80% power requires roughly one million **independent** observations per arm under a simple equal-arm binomial approximation. Repeated-user clustering, delayed conversions and small treatment allocations can increase the requirement substantially. Actual rates and assignment-unit counts are unknown; the measured 138,201 combined ingress requests/day is not a count of independent users. Do not use the old 2M/day assumption for experiment duration. P0 must calculate power using real baselines before approving margins or schedules.

### 31.3 Rollout and rollback

1. **Offline acceptance:** compare frozen content and judgments; correctness and critical slices pass. Keep incumbent primary.
2. **Shadow:** increase a bounded asynchronous sample as capacity allows; compare latency, errors, index coverage and judged deltas. Shadow writes no behavior-training labels.
3. **Internal and 1% canary:** verified assignment, telemetry and immediate operational guardrails. This step checks safety and joins; it is usually underpowered for purchases.
4. **5–10% then randomized 50/50 experiment:** ramp only after declared observation windows pass. Freeze material config/model changes during each confirmatory experiment. Preserve an uncontaminated holdout and adequate outcome maturation.
5. **Progressive 25/50/100% service migration as applicable:** progress only when offline, operational and statistically powered online gates pass. If earlier experiment exposure was already 50%, do not pretend another 50% step adds causal evidence; use it for operational soak.
6. **Retire incumbent:** continue feeding both indexes throughout the rollback window, proposed at least 14 days after full cutover. Verify completeness and retained log offsets before stopping the old pipeline. Retain required snapshots and documented restore procedures.

Rollback routes new requests to the incumbent through one traffic-control switch and restores the previous last-known-good config/model/index manifest. Do not replay already-rendered exposure as if it came from the old engine. Invalidate versioned candidate keys by generation, pin in-flight cursors to their old generation until expiry, and retain event checkpoints for forward recovery. Rehearse rollback time and behavior before first user exposure. Operational rollback can trigger immediately on severe correctness or SLO incidents; a disappointing business result follows the preregistered statistical rule unless emergency harm warrants stopping early.

## 32. Architecture Diagrams

Boxes represent logical responsibilities. Query understanding, category prediction, ranking, feature assembly, and personalization are modules of the same Python search application, not separately deployed services. Lexical and vector retrieval share one OpenSearch cluster. Dashed links denote optional work or asynchronous publication where labeled.

For existing Tapsi Shop serving paths, interpret ingress into the new Search API through the GeneralData or Catalog compatibility boundary described in Section 6. These logical platform diagrams do not prescribe bypassing existing handlers/hydration or replacing BFF contracts. Their optional image-enrichment branches do not replace the separate existing Catalog image-matching acceptance obligation.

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
  Customer[Customer DB, API, export or bus] --> Connector[External customer connector]
  Connector --> Accept[Public canonical ingestion API]
  Accept --> PG
  PG --> Work[Outbox and indexing workers]
  Work --> Search
  Work -.-> Cache
  Work --> Batch[Text and category batch workers]
  Batch --> Artifacts[Independent object and artifact storage]
  Batch --> PG
  Client --> Events[Behavior ingestion]
  Events --> Durable[Platform durable acceptance and work]
  Durable --> Analytics[Batch aggregation and training]
  Analytics --> Artifacts
  Analytics --> PG
  Admin[Authorized administrators] --> Control[Configuration control plane]
  Control --> PG
  Control -. immutable snapshot .-> API
```

### 32.2 Catalog ingestion and indexing

```mermaid
flowchart LR
  SourceInput[Customer database, events or webhooks] --> Connector[External connector maps and checkpoints]
  Connector --> API[Public canonical ingestion and snapshot APIs]
  API --> Validate[Tenant, source, schema and mode validation]
  Validate --> Tx[Transaction: dedup, mode preconditions, canonical projection, revisions, outbox]
  Tx --> Receipt[Public durable acceptance receipt]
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
  Connector --> Reconcile[Connector canonical snapshot and reconciliation push]
  Reconcile --> API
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
  Collect --> Durable[Platform durable canonical event history]
  Durable --> Raw[Partitioned raw events in object storage]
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
| Internal work transport | Canonical accepted work distribution/replay | Platform PostgreSQL inbox/outbox | Optional platform-owned Kafka | Durable accepted history | Measured retention/backlog budget | Workers and optional internal partitions | Async internal path | Lease-based retry/replay; no customer-bus consumption |
| Index workers | Assemble documents, bulk updates and cutovers | Python workers with durable leases | .NET workers | Checkpoints in PostgreSQL | Bulk IO, bounded buffers; full-doc/vector update cost | Workers up to DB/search limits | Critical freshness | Retry by revision; quarantine poison items |
| Redis | Candidate/embedding cache, hot offers/session features | Self-hosted Redis | Valkey after compatibility review; process caches | Derived state | 2–4 GiB/process initial, capped | Memory/replicas; sharding deferred | Optional accelerator | Direct reads and admission control; stale data never re-aged |
| Current offer adapter | Bulk freshness/eligibility and selected offer | PostgreSQL source projection + Redis mirror | Connector-refreshed canonical state via public ingestion | Durable source + derived mirror | Batch reads for ≤300 candidate IDs; no N+1 | Cache coverage, read capacity | Critical for claims of price/availability | Hide uncertain claims or reject strict request |
| Behavior collector | Public canonical behavior ingestion | Python + platform durable inbox/outbox | Optional internal bus behind acceptance | Tenant-scoped event IDs/history | Bounded batch/event budgets | Collector/workers | Optional to answer; needed for learning | Durable receipts; no customer transport dependency |
| Aggregate/feature jobs | Bias-aware time windows and serving snapshots | Python batch + Parquet + PostgreSQL | ClickHouse when volume justifies it | Rebuildable aggregates | Bounded query-item cardinality; batch memory/IO | Offline workers and partitions | Optional ranking | Neutral/stale-per-policy features; replay |
| Session/personalization | Affinity profiles and near-tie boosts | Small local/Redis profiles | Embedding affinities/LTR later | Short-lived pseudonymous derived state | Top100 scoring; bounded profile dimensions | API modules/cache size | Optional | Anonymous/contextual baseline |
| Image workers | Safe image fetch, attributes and aligned vectors | Self-hosted vision encoders, CPU/optional GPU | Other validated open-weight models | Hash/version jobs and artifacts | Image decode/inference memory; independent quotas | Worker pool/batch windows | Optional | Text remains fully operational; retry backlog |
| Artifact/object store | Embeddings, models, raw behavior and backups | Existing self-hosted object store | Existing Ceph RGW or compatible operated storage | Durable independent copies | IO/storage/retention, not search heap | Storage pool | Critical recovery; optional warmed serving | Local model copies continue; pause unsafe publication/backfill |
| Config/admin | Scoped settings, knowledge, experiments, audit/rollback | Python control-plane module + PostgreSQL | Git-reviewed artifact workflow for initial operators | Durable versioned state | Small DB footprint and compiled in-memory snapshots | Few replicas; no per-query DB hop | Changes critical; warmed serving independent | Last-known-good snapshot; fail closed for invalid tenant/config |
| Observability | Metrics, traces, redacted logs, quality dashboards | Existing stack + OpenTelemetry/Prometheus-compatible metrics | Equivalent self-hosted telemetry | Bounded retained telemetry | Sampling and cardinality limits | Existing monitoring pool | Optional to answer; operationally required | Never block serving; alert on missing signals |

## 34. Risks and Open Questions

| Assumption / risk | Impact and decision | Evidence or owner needed |
|---|---|---|
| Prior 2M/day and “500k between 10:00–16:00” describe this search boundary | Not supported by P0's reported explicit ingress counts. Exclude from initial sizing; retain ≥50 QPS per-pod qualification and treat 250/500 as campaign/stress levels. | Reconcile original metric ownership, Searchia caller/route scope, full-week series and campaign data. |
| A native API is automatically a complete Searchia replacement | Two adapter contracts and existing store/recommendation/admin image flows need explicit compatibility. Keep caller changes minimal; partial lexical cutover does not permit full retirement. | Source scope is recorded; runtime route volumes, compatibility fixtures, totals/pagination, score mapping and operation coverage remain open. |
| New-platform cache policy guarantees the existing caller response | GeneralData may serve final hydrated Redis/Mongo results before reaching the adapter. Validate combined freshness and identity behavior without assuming production cache settings. | Runtime enablement/TTL/hit ratios, invalidation and handler/hydration acceptance. |
| More retrieval always improves search | Larger candidate pools increase CPU and permit weaker matches. Add a generator only with measured incremental relevant recall; stop widening when confidence is insufficient. | Labeled failure cases and per-generator ablations. |
| Persian support means one analyzer | Normalization is necessary but does not solve brand transliteration, units, IDs or colloquial language. Maintain curated tested knowledge and measured correction precision; accept intentional abstention. | Persian relevance owner and annotation budget. |
| An open embedding model will work well enough | Multilingual support is not proof of Persian retail quality or query throughput. Benchmark the chosen small CPU model on actual queries and product text; keep lexical deployment usable. | Model license, corpus evaluation, CPU/quantization benchmarks. |
| Real-time stock with a disconnected upstream | No cache strategy can guarantee unseen updates. Negotiate publish latency, per-field hard staleness and suppression semantics; checkout remains the transaction authority. | Catalog owner, upstream SLA, stock/reservation meaning. |
| Canonical product identity is obvious | Product, variant, merchant offer and SKU may differ. Wrong granularity causes duplicated results, stock errors and invalid event ordering. | ID ownership, offer aggregation and deletion rules before schema approval. |
| Upstream emits useful revisions | Wall clocks alone cannot reliably order independent writers. Require entity/commercial-field revisions or adapter-assigned durable sequencing and reconciliation. | .NET adapter contract, bootstrap/replay boundary, price-stock transaction semantics. |
| Strong high-availability requirements are cheap | Replicas, failure domains, disk headroom and spare CPU have real cost. A topology proven at 500 healthy QPS does not prove 500 QPS during node loss or rebuild. | Budget, failure-domain map, accepted degraded envelope and RTO/RPO. |
| Search freshness can be inferred from Kafka lag | Empty queues can coexist with stopped publishers or stuck individual entities. Require source watermarks, sentinel checks and DLQ-age alerts. | Upstream observability and source reconciliation access. |
| Behavior is unbiased truth | Positions, price, promotions, selection, fraud and unavailable inventory confound clicks. Delay learned ranking until exposure instrumentation and controlled comparisons exist. | Attribution, propensity support, bot exclusions, privacy review. |
| Image color is product color | Backgrounds, packaging and multi-variant images can contradict the offered variant. Keep confidence/provenance and category-specific extraction gates; async failures cannot block text. | Representative image labels, image/variant mapping and usage rights. |
| Almost everything can be hot-configured | Analyzer mappings, embedding dimensions and incompatible schemas need new generations. Validate tuning envelopes and explicitly classify rebuild-required changes. | Named config owners, revision audit, rollback drills. |
| Existing Kubernetes/Kafka implies spare capacity | Shared-cluster quotas and correlated failures can defeat the plan. Reuse only after capacity and ownership checks; optional Redis is justified by measured benefit. | Platform inventory, support ownership and outage history. |
| Migration gates can be fixed before baseline | A one-percent relative business loss might be unacceptable or statistically impractical to exclude. The proposed margins require owner acceptance and power analysis; insufficient evidence keeps incumbent primary. | Current CTR/conversion/SSR, independent-user counts and financial sensitivity. |
| Tenant ID alone provides isolation | It is necessary but insufficient. Scope every lookup, cache/config key, event and credential now; defer broad self-service tenancy until quotas and adversarial isolation tests exist. | Authentication integration, data-residency and retention requirements. |

Task 07/08 freeze canonical money/identity, facet count scopes, optional grouping and offer/lifecycle index semantics. Remaining operation qualification includes exact legacy count/facet/group compatibility, admitted numeric limits and page-depth requirements. Other decisions to close in P0: category DAG versus single-parent tree; calibrated top-K; source reconciliation frequency; regional inventory context; admin staffing; accessible annotation tooling; retention/deletion obligations; and incumbent rollback support duration.

## 35. MVP

The minimum trusted production release is **high-quality Persian lexical search with reliable catalog synchronization, configurable relevance, measured outcomes and rollback**. It is an intermediate production stop, not the completed requested hybrid platform. If this release cannot meet the existing engine's relevance and business gates—particularly where the incumbent already has useful semantic coverage—it remains shadow-only until the hybrid release closes the gap.

Under the P0 source-evidence amendment, this is also a **scoped partial Searchia cutover**. Every migrated slice must pass its existing adapter/caller contract, including facets, ordering, totals, hydration and error behavior. Store search, suggestions, recommendations and Catalog product/image matching remain in full replacement scope; unaccepted operations require explicit incumbent coexistence. The future image-enrichment row below describes new capabilities, not permission to omit existing admin image matching from retirement acceptance.

| MUST HAVE for a production traffic slice | SHOULD HAVE soon after the foundation | FUTURE / separately gated capability |
|---|---|---|
| Independent tenant-scoped API; structured filters and safe pagination; CPU lexical retrieval; strong title/brand/category/attribute scoring; Persian normalization preserving identifiers; curated aliases; conservative typo recovery; explicit empty/low-confidence semantics. | Measured semantic retrieval and RRF hybrid fusion; query embedding cache if useful; calibrated query/product category predictors. **Lexical + semantic support is mandatory before declaring the overall hybrid platform complete.** | Heavy rerankers/LTR, learned correction, advanced long-term personalization, broad multi-tenant self-service and dedicated tenant placement. |
| API/event transport adapter; durable idempotent inbox/outbox; version/order handling; deletes; bulk snapshot and incremental indexing; reindex generations and replay/reconciliation; per-field freshness enforcement. | Fine-grained invalidation optimizations; more comprehensive alias tooling; optional shared Redis; automated relevance reporting and admin UI. | Asynchronous image features, multimodal candidate retrieval, optional GPU batch acceleration. |
| Versioned validated auditable config and knowledge; last-known-good rollback; index backups/restore; authentication/authorization and isolation tests; PII minimization; bounded requests and resource quotas. | Carefully bounded, bias-aware global behavior boosts after adequate signal collection. | Neural personalization, complex feature-store infrastructure, streaming training and bandit optimization. |
| Search/request/exposure contracts and minimal rendered-impression/click/cart/purchase telemetry; traces, latency/error/freshness dashboards; offline suite; comparison with incumbent; controlled canary/A/B evidence for migration. | Explain tooling that helps analysts compare configurations and inspect query failures. | Advanced experiment platform and model registry UI; structured external-agent integrations beyond the base machine-readable API. |
| Load, N−1/degradation and recovery verification for the declared topology; operator runbooks; reliable lexical fallback for every optional feature. | Tune full hybrid under N−1 if measured business value justifies additional headroom. | Higher capacity and cross-region operation after measured demand and explicit reliability requirements. |

Core contracts already include model/config versions, confidence, detected entities and clarification fields, so later capabilities extend an existing interface. Do not postpone catalog correctness, security, measurement or recovery into a final “hardening” phase.

## 36. Archived roadmap snapshot

The canonical living roadmap, including phase status, dependencies, amendments, gates, and postponed visual work, is [ROADMAP.md](ROADMAP.md). This retained snapshot records the pre-amendment architecture proposal only; do not update it as a second roadmap. In particular, its former P8/P9 visual phases are superseded by the PX1/PX2 optional track and its dependency diagram is superseded by the canonical roadmap.

Phase IDs are dependency identifiers, not promised calendar weeks. Each phase ends with an independently reviewable artifact and go/no-go decision. Performance numbers must come from the shared full-catalog benchmark rather than isolated laptop demonstrations. Across all phases, applicable tenant isolation, correctness, relevance and latency suites remain mandatory; the entries below name the additional focus.

**Dependency graph:** P0 → P1 → P2; P2 → P3 and P4; P4 → P5; P3 → P6 → P7; P4 → P8 → P9; P4 → P10; P4+P6 → P11; P3 → P12, with any deployed optional feature included in P12's capacity matrix. P3 permits a lexical production stop only if migration gates pass; P4 is the first complete text-hybrid release. P5–P12 are selectively ordered by measured value and staffing, not all started simultaneously.

### P0 — Baseline, contracts and acceptance agreement

- **Objective/components:** establish incumbent scorecard, catalog/query sampling plan, benchmark harness design, glossary, transport-neutral schemas and decision log; no new retrieval implementation.
- **Dependencies:** architecture approval; named catalog, search relevance, operations, analytics and privacy owners; read-only incumbent/data access.
- **APIs:** draft search, catalog upsert/delete/bulk, category, event-envelope, rendered-exposure/behavior and config contracts; error/version semantics and compatibility policy. Map both existing GeneralData/Catalog adapter contracts, including store, recommendation and admin product/image matching; preserve caller contracts where practical and document necessary exceptions.
- **Data:** approved representative catalog export, revisions, query/traffic sample, incumbent responses, availability/price rules and aggregate conversion baselines.
- **Tests:** schema examples and malformed/duplicate/out-of-order contract cases; annotation agreement pilot; replay privacy checks; inventory the incumbent's failure behavior.
- **Performance benchmark:** accept recorded traffic as the current sanity baseline; define ≥50-QPS single-pod qualification for each retained primary synchronous operation plus mixed, 1/2/3/5-pod scaling, campaign/stress and N−1 scenarios. Freeze material payload/catalog/update and latency/error assumptions; do not gate architecture on precise production logging or rate reconstruction.
- **Relevance benchmark:** produce initial frozen judgments and Persian challenge cases, score incumbent, identify critical slices and calculate experiment power.
- **Observability:** specify metric denominators, stage boundary, exposure joins, lag sentinels, dashboards and trace fields.
- **Exit:** foundation contract pack, adequate representative baseline/judgments, operation-specific benchmark definitions and acceptance ownership, and migration-critical decisions. Current traffic evidence is sufficient; defer low-value logging completeness under the readiness review. Do not require the unbuilt platform to pass load tests before P1. Gates apply to affected implementation/rollout stages; no P1 work is authorized by this amendment alone.
- **Risks:** inaccessible logs, skewed samples, unclear product/offer semantics, missing revisions and unmeasurable purchase attribution.

### P1 — Search foundation and correct catalog projection

- **Objective/components:** Python modular API and worker service, OpenSearch lexical index, PostgreSQL canonical projection/inbox/outbox/config, public canonical ingestion/snapshot APIs, external customer connectors and platform-owned durable work, with bulk bootstrap and incremental indexing.
- **Dependencies:** P0 contracts and source revision/checkpoint agreement; deployment and secret-management foundations.
- **APIs:** implement basic search/filter/cursor, catalog/category API/event equivalence, operation status, config revisions and health/readiness; establish exposure/event collection contract in the client integration.
- **Data:** representative then full 2M-product catalog, taxonomy, source revisions, deletes/tombstones, snapshot boundary and replayable updates.
- **Tests:** duplicate/reorder/property tests, crash after every durable boundary, poison events, stale revision rejection, partial update races, tenant authorization, initial rebuild/catch-up and generation switch.
- **Performance benchmark:** bulk ingest throughput and disk growth, incremental visibility lag at expected/peak writes, lexical query baseline and backpressure under concurrent indexing.
- **Relevance benchmark:** exact-title/brand/model retrieval, structured filter correctness and category/variant dedup sanity; quantify gap to incumbent.
- **Observability:** ingestion stages, per-entity/source lag, DLQ age, document coverage, query traces, source watermarks, accepted-versus-applied revisions.
- **Exit:** complete searchable projection, deterministic replay and delete correctness; index switch/rollback verified; restricted test traffic only.
- **Risks:** index mapping growth, offer identity mistakes, snapshot race gaps and underestimated update fan-out.

### P2 — Persian lexical relevance and trustworthy fallback

- **Objective/components:** reviewed Persian analyzer/normalizer, protected IDs/units, curated scoped aliases, conservative correction, phrase/prefix/fuzzy controls, field scoring, confidence/abstention, explain tooling, and a bounded autocomplete/suggestion profile with its small prefix index.
- **Dependencies:** P1 index, config versioning and reliable data; Persian relevance owner.
- **APIs:** return normalized interpretation, applied correction, alternatives, confidence and facets; implement `POST /v1/suggest`; authorized explain; knowledge/config validate/preview/publish/rollback.
- **Data:** P0 judgments, brand/category vocabulary, common misspellings and contrast pairs; no unreviewed behavioral synonym promotion.
- **Tests:** normalization idempotence and preserved distinctions, correction thresholds, no-result honesty, constraints under fallback, config validation and old-generation compatibility; suggestion tenant/visibility isolation, prefix limits, stale removals and alias correctness.
- **Performance benchmark:** preprocessing/fuzzy worst cases, bounded fallback count, ≥50 product-search QPS per pod and measured multi-pod/campaign scaling, maximum safe candidate counts, and separate ≥50-QPS single-pod suggestion qualification with its latency/error contract. Apply R03 to every other primary operation retained in the release.
- **Relevance benchmark:** incumbent comparison across Persian, exact intent, tail, typo and mixed-script slices; harmful corrections and broadened-result precision; Persian prefix/brand suggestion precision and completion success.
- **Observability:** transformation/correction/fallback counts by version, abstention rate and slow-query samples with redaction.
- **Exit:** offline lexical relevance gate and latency allocation pass; severe exact-intent failures resolved; usable internal search stop.
- **Risks:** alias over-expansion, fuzzy cost, morphology destroying model tokens and overconfident empty-result rescue.

### P3 — Production reliability, measurement and safe lexical migration

- **Objective/components:** multi-instance service, replicas/restore, freshness policies, admission control, degraded modes, optional measured-benefit caching, minimal A/A and stable A/B routing, analytics joins and operator runbooks.
- **Dependencies:** P2; source freshness agreement; client impressions/clicks and server cart/purchase attribution. If lexical quality misses a migration gate, P4 precedes production cutover.
- **APIs:** signed exposure IDs, idempotent behavior ingestion/status, operational/config rollback controls, structured degraded responses and privacy deletion workflow.
- **Data:** production-shaped replay/shadow sample, load distribution, mature outcomes, baseline assignment units and retention policy.
- **Tests:** restore, broker/DB/cache/search/API failure, node loss, reconciliation, hard staleness, tenant abuse/rate limits, A/A allocation/join checks and one-switch rollback.
- **Performance benchmark:** revised per-pod/multi-pod load matrix, accepted normal/campaign loads and N−1 with declared lexical degradation; no-cache serving; rebuild/restore and recovery throughput. Stress characterization does not impose initial procurement.
- **Relevance benchmark:** offline gates plus shadow labeling; then adequately powered live non-inferiority guardrails and degraded-lexical slice quality.
- **Observability:** SLO/error budget dashboards, end-to-end lag, degradation reasons, assignment/exposure telemetry, conversion maturity and privacy processing status.
- **Exit:** section 31 gates, operator drills and staged migration pass; trusted lexical MVP. Otherwise incumbent remains primary and gaps become P4 work.
- **Risks:** hidden client event loss, cache dependency, insufficient N−1 headroom and underpowered business conclusions.

### P4 — CPU semantic retrieval and complete text hybrid

- **Objective/components:** benchmark small self-hosted multilingual embeddings, versioned asynchronous product embedding/backfill, bounded CPU query inference, integrated OpenSearch ANN, parallel lexical/vector generation and RRF fusion with lexical fallback.
- **Dependencies:** P2; P3 production controls before live release. Begin with multilingual-e5-small as the benchmark candidate; no assumed quality or throughput guarantee.
- **APIs:** existing search gains semantic configuration, model version/debug fields and opt-out; admin model/index generation validation and activation.
- **Data:** product text with stable embedding input hashes, representative Persian queries, judgments and exact-vector recall subset.
- **Tests:** query/document encoder compatibility, correct prefixes/pooling/tokenization, dimension/version mismatch rejection, stale job rejection, embedding outages and generation rollout/rollback.
- **Performance benchmark:** per-core query embeddings at production concurrency, cold/cache-miss inference, ANN recall/cost curves with filters, backfill rate/disk headroom, ≥50 product-search QPS per API pod under intended hybrid mode, multi-pod/campaign scaling and separately declared N−1 lexical fallback. Optional shedding cannot count as full-hybrid qualification.
- **Relevance benchmark:** lexical-versus-hybrid ablations, semantic-only diagnostic, ANN approximation recall, human-judged tail/typo gains and exact-intent non-regression.
- **Observability:** model coverage, inference queue/deadlines/cache, vector misses/errors, candidate contribution and semantic-disabled share.
- **Exit:** measured incremental benefit and all live release gates pass; lexical always works without the model. This is the first complete text-hybrid platform stop.
- **Risks:** Persian domain mismatch, CPU inference saturation, vector memory, broad semantic false positives and inconsistent model generations.

### P5 — Product and query category intelligence

- **Objective/components:** simple calibrated classifier/centroid baseline using taxonomy/title/attributes and available embeddings, asynchronous product predictions, bounded query-category soft boosts and configurable hierarchy expansion.
- **Dependencies:** P4, reliable taxonomy and catalog truth; simpler lexical/rules baseline retained for comparison.
- **APIs:** prediction metadata, candidate category/path/confidence, protected supplied category, admin thresholds and review/override endpoints.
- **Data:** reviewed category labels, product-family/time split, category aliases and low-confidence examples across 2k categories.
- **Tests:** taxonomy revisions, parent moves, missing/misclassified products, no silent truth overwrite, empty predicted subtrees and hard-filter safeguards.
- **Performance benchmark:** query inference overhead, batch prediction speed and subtree/boost query cost under the existing budget.
- **Relevance benchmark:** macro-F1/top-K/calibration and search NDCG/recall delta; wrong-category robustness and abstention precision.
- **Observability:** confidence/drift/abstention by category, supplied-versus-predicted conflict and boost contribution.
- **Exit:** calibrated soft boosts improve held-out/live results; hard filters remain disabled unless independently justified by high-precision evidence.
- **Risks:** long-tail category sparsity, taxonomy drift and recall destruction by overconfident predictions.

### P6 — Bias-aware behavioral intelligence

- **Objective/components:** reproducible batch aggregation, smoothing/decay/minimum support, query/category/product popularity, bounded relevance-gated boosts; optionally a narrowly scoped propensity experiment.
- **Dependencies:** P3 accurate exposure and outcome joins with sufficient history; applies to lexical or hybrid serving. No online dependency on raw analytics storage.
- **APIs:** versioned behavioral feature snapshots and admin weights/windows/caps; exposure policy/propensity fields when exploration is enabled.
- **Data:** validated impressions/clicks/cart/purchase/returns, source ranking and prices/stock at exposure, bot filtering and mature attribution windows.
- **Tests:** dedup/retraction and late events, point-in-time joins, return corrections, cold-start defaults, feature expiry, privacy erasure and popularity/relevance cap invariants.
- **Performance benchmark:** events/day throughput including per-result impressions, batch completion/freshness, serving snapshot lookup cost and expired-feature fallback.
- **Relevance benchmark:** offline ablation and bias/support diagnostics, long-tail exposure and exact-intent invariants; live SSR/conversion non-inferiority and useful uplift.
- **Observability:** join/label coverage, feature age/support, cap activations, propensity effective sample size, drift and cohort exposure.
- **Exit:** evidence of benefit with stable attribution, bounded relevance impact and base-ranking fallback; otherwise collect signals while boosts remain off.
- **Risks:** position/selection bias, feedback loops, fraud, sparse query pairs and unbounded aggregation cardinality.

### P7 — Session and optional user personalization

- **Objective/components:** short-lived session intent followed by consent-compatible decayed category/brand/price affinities; cheap bounded reranking inside a relevance-qualified candidate set.
- **Dependencies:** P6 and approved identity/retention/deletion policy; anonymous baseline remains fully supported.
- **APIs:** optional opaque subject/session reference and personalization opt-out; authorized explanation and preference deletion/status.
- **Data:** point-in-time session and known-user features with purpose/expiry metadata; dedicated anonymous/new-user evaluation cohorts.
- **Tests:** cross-user/tenant key isolation, opt-out/erasure, stale/missing preference fallback, changed-intent queries and exact-item protection.
- **Performance benchmark:** reranking latency/concurrency, bounded feature lookup timeout, candidate-cache reuse and per-user memory growth.
- **Relevance benchmark:** within-relevance ordering, cold-start non-regression, session success and diversity; randomized user-level outcome comparison.
- **Observability:** personalization coverage/strength, feature age, timeout/opt-out rate and cohort metrics without identity labels in monitoring.
- **Exit:** measurable benefit with privacy tests and baseline fallback; long-term layer can remain off if session context provides equivalent value.
- **Risks:** intent lock-in, shared-device identities, leakage and weak value relative to complexity.

### P8 — Asynchronous image enrichment

- **Objective/components:** image-change jobs, bounded fetch/decode validation, resumable CPU/optional GPU workers, image hashes and model-versioned attributes/embeddings, batch windows and backlog quotas.
- **Dependencies:** P4 generation conventions and object/blob artifact storage; catalog image/variant mapping and rights review.
- **APIs:** image reference/version events, job/model status and reprocess controls; textual search API behavior stays available throughout backfill.
- **Data:** representative product images and human attribute labels including background/packaging/variant traps.
- **Tests:** SSRF/oversized file defenses, corrupt images, retry/resume, duplicate/outdated jobs, image replacement/deletion and worker/GPU loss.
- **Performance benchmark:** CPU/GPU throughput, memory, queue clearance and batch cost; image jobs must not reduce search-serving capacity.
- **Relevance benchmark:** color/object/attribute precision by category and confidence calibration; no automatic text indexing below validated thresholds.
- **Observability:** queue age, failure type, artifact/model coverage, processing cost and version drift.
- **Exit:** accurate traceable attributes and complete job lifecycle; optional enrichment works independently of serving availability.
- **Risks:** misleading colors, wrong variant linkage, image quality, licensing and unaffordable CPU fallback throughput.

### P9 — Multimodal retrieval and visual attributes

- **Objective/components:** index validated visual metadata, separate compatible multimodal vector field/generation, self-hosted text-to-image query encoder and a bounded optional retrieval branch fused with text candidates.
- **Dependencies:** P8 quality gates and P4 fusion/deadline framework; compatible shared text-image model space, never compare arbitrary text/image vectors.
- **APIs:** existing text search supports image evidence weights/flags/explanations; future query-by-image is a separately scoped upload/async contract if needed.
- **Data:** image-only-evidence queries, labeled distractors and structured-versus-visual attribute contradictions.
- **Tests:** visual provenance precedence, incompatible embeddings, partial coverage and image/vector/query-encoder failure; preserve explicit filters and text-only operation.
- **Performance benchmark:** extra vector memory/search latency and query encoder CPU at concurrency; backfill alongside serving and N−1 stage shedding.
- **Relevance benchmark:** red-pen and similar missing-text attribute recall, Precision@10, harmful color/object matches and text-only non-regression.
- **Observability:** unique relevant visual contribution, low-confidence visual exposure, encoder fallback and coverage by category/model.
- **Exit:** incremental measured search value and operational gates pass; otherwise keep enrichment available for catalog review only.
- **Risks:** visual ambiguity, heavier query encoding and cost without useful retrieval gain.

### P10 — Structured agent integration and clarification contract

- **Objective/components:** consumer SDK/examples and contract conformance for natural language plus explicit constraints; rules-based entity/attribute interpretation, clarification options and authorized explanations. Base machine-readable fields already exist from P1/P2.
- **Dependencies:** P4 for complete text-hybrid consumption; existing API security and field schemas. No LLM runtime dependency.
- **APIs:** documented search/query-understanding, explicit currency/budget/category/availability/attribute semantics, bounded top-K/cursor, confidence/alternatives and structured clarification submission.
- **Data:** representative agent-style requests, contradictory constraints, unsupported attributes and meaningless inputs.
- **Tests:** filter preservation, unit/currency ambiguity, explanation permissions, input limits and semantic equivalence between structured requests and interpreted queries.
- **Performance benchmark:** parsing/serialization and maximum accepted structured request cost; keep deadlines and tenant quotas intact.
- **Relevance benchmark:** constraint satisfaction, interpretation precision and appropriate clarification versus unjustified inference.
- **Observability:** interpretation/clarification outcomes, unsupported-constraint rate, consumer version and safe usage metrics.
- **Exit:** external test consumer fulfills searches without HTML scraping or hidden assumptions; ambiguous filters request clarification.
- **Risks:** treating guessed constraints as facts, ambiguous currencies and scope creep into an internal LLM platform.

### P11 — Learning-to-rank and selective heavier reranking

- **Objective/components:** reproducible offline feature generation, simple tree/rank model baseline, versioned artifact registry and optional top-candidate CPU reranker with strict timeout; only escalate model complexity after an ablation proves value.
- **Dependencies:** P4 plus P6 sufficient, bias-audited labels, feature contracts and experiments; personalization/image features are optional inputs with defaults.
- **APIs:** compatible ranker manifest, shadow score/evaluation, staged activation/rollback and feature-level explain access.
- **Data:** temporal splits, point-in-time features, human judgments and support-aware behavioral labels; experiment exposure policy preserved.
- **Tests:** train/serve parity, missing/default features, monotonic/cap constraints, model incompatibility, timeout fallback and reproducible training/rollback.
- **Performance benchmark:** feature extraction and scoring versus candidate count; P95/P99 CPU cost, artifact reload and concurrent serving; no expensive scoring over all documents.
- **Relevance benchmark:** NDCG/cold-start/critical slices and counterfactual diagnostics followed by live non-inferiority plus positive primary evidence.
- **Observability:** feature drift/missingness, ranker coverage/timeouts, latency, score decomposition and experiment results.
- **Exit:** sufficient measured benefit at acceptable cost and stable rollback; otherwise retain configured deterministic ranking.
- **Risks:** label leakage, bias amplification, feature skew, overfitting and extra tail latency.

### P12 — Measured scaling and additional tenants

R04 requires a multi-tenant Core now: minimal tenant/source provisioning, scoped credentials, isolation and resource protection are foundation requirements, even with one initial customer. P12 covers advanced onboarding automation, billing integrations, placement and scale optimization only; it no longer postpones tenant correctness until a future phase.

- **Objective/components:** load-driven shard/replica/API-worker tuning, per-tenant quotas/config/index namespaces, onboarding/reconciliation automation and dedicated placement when resource/security needs justify it.
- **Dependencies:** P3 production reliability; rerun capacity/relevance checks for all optional features actually deployed. Can occur earlier than P5–P11 if growth requires it.
- **APIs:** tenant onboarding, scoped credentials/quotas, namespace migration/status and protected administrative lifecycle operations.
- **Data:** measured per-tenant query/update distributions, SLOs, deletion/retention rules and isolation requirements.
- **Tests:** adversarial cross-tenant filters/cache/config/events/cursors, noisy neighbor isolation, rolling upgrades, restore-per-tenant, shard moves and scale-down safety.
- **Performance benchmark:** revised peak and N−1 workloads plus onboarding/reindex contention, memory/storage growth and cost per million queries; select hardware from measured curves.
- **Relevance benchmark:** each tenant's baseline and critical language/category suites; capacity changes preserve result correctness and ANN quality.
- **Observability:** bounded-cardinality tenant views, resource quotas, SLO/error budgets, throttling and placement capacity.
- **Exit:** added tenants/capacity meet explicit contracts with no isolation gaps or incumbent-tenant regression; keep simpler shared deployment until justified.
- **Risks:** noisy neighbors, too many tiny shards, cross-tenant configuration mistakes and operational staffing growth.

## 37. Final Recommended Architecture

Adopt **OpenSearch with integrated Lucene lexical and HNSW text-vector retrieval**, backed by a **Python modular search application and asynchronous workers**. This is the final recommendation; alternatives above explain the decision and future scale triggers.

| Decision | Selected architecture |
|---|---|
| Primary search/index | Three-node self-hosted OpenSearch cluster, initially three primary shards/one replica; explicit Persian/identifier fields and typed filters, blue/green generation manifests |
| Vector strategy | 384d E5-small text vectors in the product generation; CPU query encoding; filtered ANN and application-side RRF; lexical always available when optional encoding/retrieval fails |
| Python responsibilities | API, query understanding, correction/aliases, fusion, ranking, ingestion adapters, durable jobs, category models, analytics, model/vision pipelines and control plane |
| Backend migration boundary | Minimum practical caller changes: existing GeneralData and Catalog service/handler contracts → independent compatibility adapters → new native platform API; complete replacement acceptance includes store, suggestion, recommendation and Catalog product/image matching |
| Event architecture | Public canonical ingestion API; external customer connectors; platform PostgreSQL inbox/projection/outbox and internal revisions; optional platform-owned work bus, no customer-bus/schema coupling |
| Cache architecture | Optional Redis with exact compatible candidate/embedding keys, bounded TTL and durable invalidation; current offer validation and fresh reranking; personalized final response caching off initially |
| Behavior storage/processing | Durable event stream into partitioned object storage; Python batch aggregates in PostgreSQL and compact Redis/local feature snapshots; no dedicated analytics cluster in V1 |
| Category prediction | Product-side TF-IDF/rules baseline plus evaluated embedding prototypes; query-side rules/prototypes and later supervised classifier; calibrated soft influence, supplied category preserved |
| Personalization | Baseline → global behavior → session context → optional decayed user affinity; bounded reranking among relevant candidates, with opt-out and neutral missing-data behavior |
| Image processing | Hash/versioned asynchronous jobs on CPU or optional independent GPU, extracted attributes with provenance, and a separate aligned multilingual text-image space; never synchronous image inference for text search |
| Configuration | PostgreSQL immutable revisions, compiled per-request snapshots, scoped settings constrained by hard policy, audits, preview/canary and manifest rollback |
| Deployment | Existing Kubernetes with explicit resource/failure isolation; modular application with independent online, indexing, inference and batch workloads; no new service per ranking signal |
| Initial infrastructure allocation | Pending measured API/OpenSearch/inference throughput, catalog size, update rates, latency, redundancy and campaign headroom. ≥50 QPS per API pod is a required benchmark, not a single-pod production deployment. |
| Historical infrastructure illustrations | The previous 44-vCPU/160-GiB and 100-vCPU/344-GiB tables remain in Section 27 solely as unmeasured scenarios; neither is an initial procurement requirement. Keep horizontal scaling and the existing HA/recovery design. |

The reason for this combination is control over Persian lexical relevance and commercial filter correctness without building a database or operating two retrieval systems. At the assumed catalog size, raw vectors are modest; query inference, text/offer index shape, update churn and failure headroom remain uncertainties. Size from measured workload curves and add capacity as required. Historical colocated and separated topology examples do not select the initial deployment; lower measured ingress alone does not remove durability, fencing, redundancy or recovery requirements.

Establish human-judged relevance, durable integration contracts, observable freshness, and rollback before adding intelligence. Every optional ML stage has a neutral fallback and a measured release gate. The result is useful at the lexical milestone and extensible to the complete hybrid, behavioral, category, and image-aware platform without paid runtime APIs.

## Where We Start Building

After architecture approval, the first implementation milestone is **P0: an incumbent benchmark and approved data/API contracts**. It does not implement a new search engine.

P0 progress is tracked in the [task record](p0/README.md). Current traffic evidence is sufficient. Task 04 logging discovery is deferred; GeneralData product-search design evidence is recorded as E06, and Task 06 is FROZEN FOR DESIGN for the Tapsi connector only. Task 07 completed two-source canonical/projection validation. Task 08 freezes the source-agnostic lexical search document and OpenSearch index/retrieval contract. Task 09 executed its 25 acceptance cases and bounded lexical load profiles, with an overall CONDITIONAL PASS; it does not qualify other operations, production sizing or distributed scaling. Task 10 freezes the [tenant-neutral control plane and dynamic configuration contract](p0/TASK10_SAAS_CONTROL_PLANE.md), including immutable rollout, safe declarative ranking/rules and connector-owned mappings. Task 11 freezes the [Search Runtime and query execution contract](p0/TASK11_SEARCH_RUNTIME.md), including the public response semantics, generic compiler, private OpenSearch boundary, tenant placement and two-million-item qualification floor. Task 12 freezes the [production data plane and scaling contract](p0/TASK12_PRODUCTION_DATA_PLANE.md): transactional canonical truth, journal/outbox, generic projection/indexing, fenced rebuild and 100-tenant operational qualification. Task 13 selects [platform storage](p0/TASK13_STORAGE_ARCHITECTURE.md) and freezes the [public canonical ingestion API](p0/TASK13_CANONICAL_API.md), including receipts, bulk/snapshot lifecycle, concurrency, errors and tenant isolation. No P1 implementation is implied. The [readiness review](p0/READINESS_REVIEW.md) governs which items below remain material, which wait for their implementation/rollout stage and which are deferred; this is not a request to start every item concurrently.

1. Confirm product/variant/offer identity, revision ownership, price units, inventory context, taxonomy rules, freshness semantics and source snapshot/replay boundaries with the .NET/catalog owners.
2. Draft versioned JSON/OpenAPI/event schemas for search, catalog/category mutations, bulk snapshots, durable acknowledgement/status, exposure/behavior, config and errors; include valid, duplicate, stale and conflicting examples.
3. Obtain a privacy-filtered catalog/query sample and read-only incumbent access; record access purpose, retention and deletion procedure.
4. Define operation-specific latency/error/freshness and resource acceptance using available evidence and declared production-like fixtures. Obtain source update semantics/rates only where they affect projection or benchmark validity. Further traffic/logging discovery requires the concrete-decision test in R03.
5. Build the replay/measurement harness around the incumbent, with timestamped catalog context and no side effects; specify the revised full-catalog ≥50-QPS-per-pod, 1/2/3/5-pod scaling, campaign/stress and declared N−1 matrix.
6. Create the initial Persian challenge set and blinded judgment pilot, including exact model IDs, harmful corrections, the red Pentel pen case and meaningless-query clarification cases.
7. Define event attribution, SSR/CTR/conversion denominators and exposure IDs with analytics; audit current telemetry and estimate test power from independent assignment units.
8. Produce the contract pack, initial benchmark report, labeled dataset manifest, open-decision register and negotiated release-gate sheet for review. P1 begins only after those artifacts resolve the integration blockers.

No implementation code is included in this architecture deliverable.
