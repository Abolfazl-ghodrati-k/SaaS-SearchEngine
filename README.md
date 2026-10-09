# Search Platform

**Task 18 software capability parity qualified — 2026-10-08.** Schema head is `0061`.
Combined regression: **675 passed**. Exact full Docker gate: **862 passed, 0 failed, 0 errors**. P1 release remains blocked on regional deployment and real-customer qualification inputs.
The runtime implements typed rich catalog and references, durable reverse fan-out,
grouping and source ordering, generation-bound filters/facets/same-offer sorts and
cursors, atomic admitted-scope snapshots, resumable object-backed bulk and full-shape
file/export, REST and webhook connectors. See the
[capability matrix](docs/p1/SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md),
[qualification report](docs/p1/P1_RELEASE_QUALIFICATION.md) and
[operating instructions](docs/p1/OPERATIONS.md). Local measurements and failure/restore
rehearsals retain their exact results. The frozen regional deployment campaign and
literal customer pilot require the selected provider cell and real customer access.

P0 architecture is frozen. P1 now supports [durable resumable snapshot staging](docs/p1/SNAPSHOT_INGESTION.md), [fenced snapshot apply](docs/p1/SNAPSHOT_APPLY.md), [complete canonical item lifecycle mutations](docs/p1/CANONICAL_ITEM_LIFECYCLE.md), the generic bidirectional [publication visibility lifecycle](docs/p1/VISIBILITY_LIFECYCLE.md), [source-authorized canonical CAS recovery](docs/p1/CANONICAL_RECOVERY.md), [canonical projection reconciliation](docs/p1/RECONCILIATION.md), [atomic bounded-scope publication](docs/p1/ATOMIC_PUBLICATION.md), durable materialization, generation-bound OpenSearch indexing, [compiled index construction](docs/p1/COMPILED_INDEX_CONSTRUCTION.md), [plan-bound durable initial population](docs/p1/PLAN_BOUND_GENERATION_REBUILD.md), [bounded plan-bound catch-up](docs/p1/PLAN_BOUND_GENERATION_CATCHUP.md), [plan-bound serving-readiness validation](docs/p1/PLAN_BOUND_GENERATION_VALIDATION.md), [plan-bound activation](docs/p1/PLAN_BOUND_GENERATION_ACTIVATION.md), [durable retained-generation rollback](docs/p1/DURABLE_GENERATION_ROLLBACK.md), [durable logical generation retirement](docs/p1/DURABLE_GENERATION_RETIREMENT.md), [durable physical index cleanup](docs/p1/DURABLE_PHYSICAL_INDEX_GARBAGE_COLLECTION.md), legacy [safe fenced generation activation](docs/p1/GENERATION_ACTIVATION.md), search visibility acknowledgement, and [public tenant-aware lexical search](docs/p1/PUBLIC_SEARCH.md).

```powershell
Copy-Item .env.example .env
docker compose up --build -d --wait
docker compose --profile test run --rm tests
```

Only Docker with Compose is required to build, migrate, run and test the application. Canonical item create/replace/patch/set-visibility/delete/recreate, bounded atomic item publication, receipt reads, durable projection, generation-bound indexing, visibility acknowledgement, fixed GET title search and managed compiled POST search are implemented. Compiled profiles admit complete queries up to 1,000 candidates or return an explicit admission failure; configured grouping and offer correlation preserve canonical eligibility. See the [lifecycle guide](docs/p1/CANONICAL_ITEM_LIFECYCLE.md), [visibility lifecycle guide](docs/p1/VISIBILITY_LIFECYCLE.md), [verification report](docs/p1/CANONICAL_MUTATION_VERIFICATION.md), [publication guide](docs/p1/ATOMIC_PUBLICATION.md), [public search guide](docs/p1/PUBLIC_SEARCH.md), [indexing guide](docs/p1/GENERATION_INDEXING.md), and [projection worker guide](docs/p1/DURABLE_PROJECTION.md).

---

# Search Platform Architecture

The [complete architecture document](docs/TAPSI_SEARCH_ARCHITECTURE.md) designs a reusable multi-tenant search SaaS, with Tapsi Shop as its first integration and Persian-commerce evidence source. Each retained primary synchronous API operation must individually qualify at ≥50 QPS on one API pod; mixed workloads, measured scaling and campaign/stress tests are additional requirements. Initial hardware sizing remains open.

**Recommendation:** self-hosted OpenSearch for lexical and vector retrieval, a Python application and asynchronous workers, a search-owned PostgreSQL projection/configuration store, public canonical ingestion/snapshot APIs, platform-owned durable work and optional Redis. Customer database/event-bus connectors run outside Core; an internal platform bus is optional. Query serving stays CPU-first; image inference runs independently.

The document contains all 37 requested architecture sections, eight Mermaid diagrams, API/event examples, capacity and latency models, incumbent comparison and migration gates, and 13 development phases. Hardware estimates and numerical tuning values are explicitly provisional until benchmarks establish them.

Start the review with [Executive Summary](docs/TAPSI_SEARCH_ARCHITECTURE.md#1-executive-summary), [Risks and Open Questions](docs/TAPSI_SEARCH_ARCHITECTURE.md#34-risks-and-open-questions), [Final Recommended Architecture](docs/TAPSI_SEARCH_ARCHITECTURE.md#37-final-recommended-architecture), and [Where We Start Building](docs/TAPSI_SEARCH_ARCHITECTURE.md#where-we-start-building).

Architecture V0.9 is approved as the current direction. [P0 is complete](docs/p0/README.md), and P1 implementation is in progress. This repository contains the architecture and measurement assets plus the implemented multi-tenant ingestion, projection, generation, lexical-search, lexical-registry, serving-provenance, durable generation-planning, plan-bound generation construction, and verified compiled OpenSearch index-construction foundations.

The [baseline](docs/p0/BASELINE_REPORT.md), [decision register](docs/p0/ARCHITECTURE_DECISION_REGISTER.md) and [benchmark specification](docs/p0/BENCHMARK_SPECIFICATION.md) record the initial ingress investigation, six-hour seconds, backend source investigation and seven-route weekly minute export. The latest export contains 967,389 observed requests and zero observed counts on five added BFF routes, with exact-route totals reconciled by the supplied E05 response. The old 2M searches/day assumption and former hardware allocations no longer drive initial procurement.

The [replacement-scope record](docs/p0/REPLACEMENT_SCOPE.md) makes minimum practical backend change a hard migration requirement: preserve the independent GeneralData and Catalog Searchia caller contracts where practical and translate behind both adapters. Full replacement includes store search, recommendations and Catalog product/image matching as well as product search and suggestions. Other customers use the same public canonical APIs through connectors. Tenant/source registration and isolation are required; billing/advanced tenant UI remain deferred.

Current traffic evidence is sufficient for the architecture phase and is a baseline, not a capacity ceiling. The [P0 readiness review](docs/p0/READINESS_REVIEW.md) defers further count/logging discovery and retains material contract, catalog/update, relevance, benchmark and migration work. The [GeneralData product-search design contract](docs/p0/GENERALDATA_PRODUCT_CONTRACT.md) is recorded with explicit integration checks. Task 06 is [frozen for Tapsi connector design only](docs/p0/CATALOG_UPDATE_CONTRACT.md). The [SaaS boundary audit](docs/p0/SAAS_BOUNDARY_REVIEW.md) records corrected decisions and the [canonical ingestion contract](docs/p0/CANONICAL_INGESTION_CONTRACT.md) supports other source models without Core changes.

Files under `docs/research/` are retained intermediate drafting notes. The consolidated architecture above is authoritative and includes the final consistency corrections; the notes may differ from it.

[Task 07](docs/p0/TASK07_CANONICAL_VALIDATION.md) is complete for P0 design: both source scenarios were walked end to end, and the canonical contract plus [minimal durable projection schema](docs/p0/INGESTION_PROJECTION_BOUNDARY.md) are **FROZEN FOR DESIGN**. Task 06 stayed closed. This is design validation, not an executed implementation test; P1 has not started.

[Task 08](docs/p0/SEARCH_INDEX_CONTRACT.md) is complete for P0 design: the source-agnostic lexical search document, OpenSearch mapping/retrieval strategy and [25 acceptance cases](docs/p0/TASK08_INDEX_ACCEPTANCE.md) are frozen. Both customer profiles use the same Core layout.

[Task 09](docs/p0/TASK09_EXECUTABLE_QUALIFICATION.md) executed that contract on OpenSearch 3.8.0. All 25 correctness cases and the hard same-offer gate passed; the measured product-search profiles met the current latency SLO with zero errors through the requested 500-QPS system load. The overall verdict is **CONDITIONAL PASS** because other primary operations, production-equivalent scale, multi-node/replica behavior, multi-pod scaling and sustained/failure tests remain unqualified. Task 05–08 stayed frozen and P1 has not started.

[Task 10](docs/p0/TASK10_SAAS_CONTROL_PLANE.md) freezes the SaaS control-plane and dynamic-configuration boundary. Tenant search behavior, ranking, fields, facets, sorts, pagination, business rules, catalog mappings and ingestion policy are versioned configuration; native customer integration remains in connectors. Runtime-only changes activate atomically, while mapping/analyzer changes use a validated index generation. This is P0 design, not an implemented admin product, and P1 has not started.

[Task 11](docs/p0/TASK11_SEARCH_RUNTIME.md) freezes how a tenant-scoped request becomes a search response: one immutable configuration bundle, one compatible serving generation, a bounded generic query compiler and a private OpenSearch adapter. It defines shared/dedicated tenant placement, ranking, same-offer enforcement, totals/facets and cursor semantics. Its production qualification floor is at least two million root items with fixed-resource 50-QPS single-pod and measured horizontal-scale tests. No implementation or capacity success is claimed.

[Task 12](docs/p0/TASK12_PRODUCTION_DATA_PLANE.md) freezes the production data plane: transactional canonical truth plus journal/receipts/outbox, resumable bulk and snapshot ingestion, revisioned document projection, idempotent OpenSearch indexing, fenced zero-downtime rebuilds, tenant resource isolation and operational recovery. A broker is optional delivery infrastructure rather than truth. The design supports 100 heterogeneous tenants without Core changes; executable distributed qualification and physical store/SLO decisions remain open. No P1 implementation has started.

[Task 13 storage ADR](docs/p0/TASK13_STORAGE_ARCHITECTURE.md) selects PostgreSQL for transactional canonical state and hot workflow data, object storage for bulk/snapshot and cold journal artifacts, and OpenSearch only for retrieval. The companion [canonical API contract](docs/p0/TASK13_CANONICAL_API.md) freezes mutation, bulk, snapshot, receipt, reconciliation, error, concurrency and security semantics. Machine-valid schemas, physical DDL, exact limits and measured service-level targets remain P0 work; no P1 implementation has started.

## Final P0 checkpoint

**P0 architecture is complete and sufficiently defined to begin implementation.** The canonical [living roadmap](docs/ROADMAP.md) records phase status, dependencies, amendments, and the current next task. [Task 15: solo implementation handoff](docs/p0/TASK15_IMPLEMENTATION_HANDOFF.md) remains the P0 readiness checkpoint, superseding earlier P0-in-progress notes above. [Task 14](docs/p0/TASK14_PHYSICAL_ARCHITECTURE.md) defines the physical deployment and qualification target. Tasks 05–14 remain frozen; concrete coding artifacts are produced with their dependent slices. Begin with authenticated transactional canonical acceptance and durable receipts/outbox, then build the two-tenant lexical vertical slice. Production qualification and full legacy replacement remain later gates; Task 15 contains no implementation.
