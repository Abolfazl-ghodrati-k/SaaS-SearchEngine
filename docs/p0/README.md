# P0 — Baseline, Contracts and Acceptance Agreement

> Historical baseline and contract pack for the previous architecture. P0 was completed; task-by-task next steps below record earlier checkpoints. Start with [current project status](../STATUS.md) or the [architecture overview](../ARCHITECTURE.md).

Source of truth: [approved Architecture V0.9](../TAPSI_SEARCH_ARCHITECTURE.md). Work proceeds interactively on decision-critical evidence. R03 accepts current traffic evidence as sufficient and defers further count/logging refinement. This is a progress note, not the completed P0 baseline or P1 readiness decision.

## Task 01 — Traffic conclusion recorded

The [baseline report](BASELINE_REPORT.md) records the user-validated seven-day NGINX investigation and independent checks of the supplied six-hour CSV. The weekly reported explicit ingress average is 138,201/day / 1.59955 RPS; the CSV does not independently validate full-week peaks or telemetry coverage.

The [decision register](ARCHITECTURE_DECISION_REGISTER.md) marks the old 2M searches/day unsupported at the measured boundary, replaces its use in initial sizing, and retains unrelated architecture hypotheses. The [benchmark specification](BENCHMARK_SPECIFICATION.md) now requires ≥50 QPS individually per retained primary synchronous API operation per pod under R03 and measures scaling at 1/2/3/5 pods. 250 QPS is campaign/growth qualification, 500 is extreme stress, and 1,000 is optional breaking-point characterization. Previous large topologies are historical examples, not procurement requirements.

Full-week one-second CSV verification and extraction metadata are deferred unknowns under R03, not P0 blockers. They do not block recording the supplied aggregate findings. No performance benchmark or P1 implementation has started; P0 acceptance is not yet complete.

## Task 02 — Backend evidence and replacement scope recorded

The user-designated [Searchia investigation](evidence/Searchia.txt) is preserved unchanged; provenance is in [baseline E03](BASELINE_REPORT.md#e03--supplied-backendsearchia-source-investigation). The findings are accepted from that source report, without claiming an independent rescan or production configuration observation.

The [scope and compatibility record](REPLACEMENT_SCOPE.md) preserves the GeneralData and Catalog `ISearchiaService` boundaries where practical, with translation to the new platform behind each. Complete replacement includes product/store search, suggestions, recommendations and Catalog admin product/image matching. ProductWidget, CategoryWidget, VendorWidget, BrandWidget and HomePageView traced routes are excluded. Insight is a data dependency; its export into the search ranking field is unknown. The [decision register](ARCHITECTURE_DECISION_REGISTER.md) and [benchmark specification](BENCHMARK_SPECIFICATION.md) record these requirements and separate normal fan-out from retry amplification.

Code confirms possible traffic paths, not deployed frequencies. Task 03 below adds BFF route observations; direct GeneralData/Catalog traffic, provider/cache configuration, external callers/exporters and compatibility acceptance remain open. A lexical release is a partial cutover until all required operations pass retirement gates. The old 2M/day metric still has no supporting source.

## Task 03 — Route export recorded with qualifications

The [supplied summary](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_SUMMARY.md) and [minute CSV](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_PER_MINUTE.csv) are archived unchanged. All 70,560 rows validate: seven routes, 10,080 consecutive unique minutes each, nonnegative counts, and `coverage=observed` throughout. [Baseline E04](BASELINE_REPORT.md#e04--quickcommerce-seven-route-minute-export) records the detailed checks and extraction limits.

Observed counts are 490,548 SearchView v3 and 476,841 suggestion-labeled requests, combined 967,389. The investigator attributes the -5/-13 differences from E01 to adding method constraints to an earlier path-only extraction. The five added BFF routes have zero observed requests in this host/week. These results do not prove complete telemetry or global route inactivity. They leave the compatibility scope and capacity requirements unchanged.

At receipt, two narrow query issues remained: suggestion uses a bare prefix that can match longer paths, and the summary does not include the separate query/result establishing the five zero-route totals. E05 below closes both issues; the export remains observed evidence. Full-week second-resolution data, direct GeneralData/Catalog traffic, production provider/cache behavior and final workload acceptance remain open.

## Task 03a — Exact-route totals verified

[E05](EXACT_ROUTE_VERIFICATION.md) records the supplied response to the prepared exact-route query. SearchView v3 is 490,548; suggestion is 476,841; all five additional routes and `suggestion_prefix_other` are zero. All seven totals match E04, totaling 967,389 observed requests. The response did not time out and reports zero failed shards. No new CSV is required. Log completeness and broader replacement demand remain unverified.

## Task 04 — Logging boundary discovery deferred

R03 explicitly accepts current traffic evidence for architecture/capacity planning. GeneralData/Catalog production logging boundaries, exact request rates, full-week seconds and provider/cache/retry traffic ratios remain unknown and are **deferred**, not required next steps. Reopen only for a concrete architecture/benchmark decision that qualification/scenario tests cannot resolve. Do not continue traffic collection solely to refine counts.

## Remaining P0 work reviewed

The [readiness review](READINESS_REVIEW.md) retains exact adapter contracts, catalog/update identity/version/freshness contracts, relevance fixtures, per-operation workload/SLO definitions and migration safety. It defers observability completeness and billing/advanced tenant UI. R04 requires multi-tenant identity, isolation and source provisioning from foundation. The [decision register](ARCHITECTURE_DECISION_REGISTER.md) records minimal backend change as a hard requirement and the four-part justification required for any proposal above an adapter.

Every retained primary synchronous operation must individually qualify at ≥50 QPS on one Search API pod; mixed workload and measured scaling are additional tests. Current traffic is a baseline rather than a capacity ceiling. Current callers stay behind GeneralData/Catalog adapters; future consumers may use a clean native API without forcing today's DTO migration.

## Task 05 — Product-search design contract recorded

[E06 and its assessment](GENERALDATA_PRODUCT_CONTRACT.md) provide the reported snapshot interface/DTOs, mapping/hydration requirements and four source-derived acceptance outlines. This is sufficient for adapter architecture/design. It is not commit-aligned current code or a passed fixture suite. Exact types, grouped totals and final zero-result envelope remain targeted integration/qualification checks; no new traffic or backend-owner rescan is requested for this slice now.

## Task 06 — Tapsi source-side integration contract

[FROZEN FOR DESIGN for the Tapsi connector](CATALOG_UPDATE_CONTRACT.md), as directed by R04. SQL tables, native entity names, CAP headers/events and AggregateVersion semantics end in the external connector. Tapsi one-pricing/one-inventory cardinality does not constrain Core. Source-specific guarantees still need connector implementation checks; this record does not invent missing table/event evidence.

## SaaS boundary correction recorded

The [boundary audit](SAAS_BOUNDARY_REVIEW.md) revises direct customer-bus ingestion, universal variant/cardinality assumptions, mandatory source versions, Core-side bootstrap access and deferred tenant foundations. The [canonical SaaS contract](CANONICAL_INGESTION_CONTRACT.md) defines public API ingestion, optional groups, multiple offers, no-version and snapshot modes, tenant/source ownership and the different-customer acceptance matrix.

Core must onboard a different ecommerce customer with REST/webhooks, a different database and multiple sellers per standalone SKU through connector/mapping changes only. It never reads customer databases or consumes their native bus events. Tenant isolation is required now; commercial billing and advanced UI may wait. Existing Tapsi query adapters, per-operation capacity requirements and deferred traffic discovery remain unchanged.

## Task 07 — Canonical ingestion validation and projection-boundary freeze

**Complete for P0 design; FROZEN FOR DESIGN.** [End-to-end validation](TASK07_CANONICAL_VALIDATION.md) walks both Tapsi and a standalone, multi-seller REST/webhook customer through all 13 required lifecycle/update stages, plus adversarial interleavings. It resolves canonical gaps in ownership, inventory association, partial updates, deduplication, reincarnation and snapshot/live-write fencing. Task 06 was not reopened.

The [canonical contract](CANONICAL_INGESTION_CONTRACT.md) and [minimal search-owned durable projection schema](INGESTION_PROJECTION_BOUNDARY.md) are frozen together. Both scenarios use the same Core contract with external connector/configuration differences. This is a paper design validation, not executed software acceptance. P0 remains in progress; Task 08 follows below. No P1 implementation has started.

## Task 08 — Canonical Search Document and OpenSearch Index Contract

**Complete for P0 design; FROZEN FOR DESIGN.** The [index contract](SEARCH_INDEX_CONTRACT.md) fixes source-agnostic item documents, strict OpenSearch mappings, nested offers/inventory, same-offer filtering/sorting, typed facets, optional grouping, explicit item/group totals, pagination profiles, tombstones, rebuild generations and lexical-first vector extensibility. [Twenty-five acceptance cases](TASK08_INDEX_ACCEPTANCE.md) and JSON reference artifacts cover both customers without customer-specific Core branches.

Task 05 compatibility requirements and Task 06/07 files remain unchanged. No contradiction required reopening their boundaries. Unknown legacy totals/facet/depth/metric semantics remain explicit operation qualification checks. Documentation and fixture consistency checks were not an OpenSearch execution or throughput pass; Task 09 supplies that bounded evidence below. No P1 implementation has started.

## Task 09 — Executable Search Qualification and Capacity Benchmark

**Complete as a P0 qualification spike; CONDITIONAL PASS.** The [qualification report](TASK09_EXECUTABLE_QUALIFICATION.md) records a real OpenSearch 3.8.0 execution, a 25/25 correctness pass, the mandatory same-offer correlation proof, a reproducible 100,000-item dataset, and cold/warm plus 50/100/250/500-QPS results. Every measured product-search profile met the current latency SLO with zero request errors.

The result does not qualify the unimplemented suggestion, store, recommendation or Catalog operations, production-equivalent data, multi-node/replica behavior, multi-pod scaling, sustained soak, or current three-node sizing. Those limits make the overall verdict conditional. Task 05–08 hashes remained unchanged and no concrete contradiction reopened them. This remains disposable P0 evidence; no P1 production implementation has started.

## Task 10 — SaaS Control Plane and Dynamic Configuration Contract

**Complete for P0 design; FROZEN FOR DESIGN.** The [control-plane contract](TASK10_SAAS_CONTROL_PLANE.md) defines tenant isolation, immutable configuration versions, validation, rollout/rollback, cache versioning, safe ranking/rule configuration, field and facet capabilities, connector-facing catalog mappings, ingestion modes, admin responsibilities and horizontal-scaling correctness.

Customer behavior is compiled into a tenant-scoped immutable runtime bundle. Query-time settings can switch atomically; analyzer, indexed type and capability changes require a validated index generation. Customer code, arbitrary OpenSearch DSL/scripts, native schemas, transports and secrets do not enter Search Core. The design accepts a different multi-seller REST/PostgreSQL customer through configuration and connector changes only. Concrete APIs, security policy and executable rollout/scaling qualification remain P0 risks; no P1 implementation has started.

## Task 11 — Search Runtime Architecture and Query Execution Contract

**Complete for P0 design; FROZEN FOR DESIGN.** The [runtime contract](TASK11_SEARCH_RUNTIME.md) freezes the public Search API semantics, bounded query pipeline, lexical ranking execution, private OpenSearch adapter, shared/dedicated tenant placement, pagination/totals/facets, caching, failure behavior and observability.

Every request pins one tenant configuration bundle and compatible index generation. The same eligible-offer predicate controls filtering, sorting and facets. Search pods remain stateless and horizontally scalable, while durable configuration, generation and projection state provide correctness. Production qualification now requires at least two million root items, fixed pod resources, individual 50-QPS profiles, 100/250/500-QPS system load and a separately measured ten-pod 500-QPS result. These are gates rather than capacity claims. No P1 implementation has started.

## Task 12 — Production Data Plane Architecture and Scaling Contract

**Complete for P0 design; FROZEN FOR DESIGN.** The [data-plane contract](TASK12_PRODUCTION_DATA_PLANE.md) fixes authoritative canonical state, the canonical mutation journal, transactional outbox, snapshot/bulk processing, revisioned projection, idempotent indexing, OpenSearch interaction, tenant placement, rebuild fencing and failure recovery.

The platform transactional projection database is authoritative after acceptance. A canonical journal and receipts provide audit/replay; an optional platform broker only accelerates delivery. OpenSearch remains disposable and rebuildable without customer-source access. Qualification must cover at least two million root items and 100 isolated tenants, concurrent ingestion/search/rebuild/configuration, failures and restore drills. Physical storage selection and numerical ingestion/recovery SLOs remain P0 gates. No P1 implementation has started.

## Task 13 — Platform Storage and Canonical API Contract

**Complete for P0 design; FROZEN FOR DESIGN.** The [storage architecture and ADR](TASK13_STORAGE_ARCHITECTURE.md) selects PostgreSQL for platform transactional canonical truth and hot workflow state, S3-compatible object storage for large immutable artifacts and archived journal payloads, and OpenSearch only for retrieval. It defines the canonical logical model, placement, partitioning/scale path, transactions, HA/recovery and rejected alternatives.

The [public canonical API contract](TASK13_CANONICAL_API.md) freezes single mutation, bulk, snapshot, receipt/status and reconciliation semantics; exact retry/conflict behavior; error taxonomy; revision/incarnation/tombstone rules; authentication/authorization; and executable acceptance preparation. Physical DDL, machine-valid OpenAPI/JSON Schema, exact ceilings, security-provider selection and measured numerical SLOs remain P0 gates. No P1 implementation has started.

## Task 14 — Physical Architecture and Production Qualification

**Complete as a P0 design deliverable; production qualification not executed.** The [physical architecture and qualification plan](TASK14_PHYSICAL_ARCHITECTURE.md) defines regional Kubernetes cells, shared/partitioned/dedicated tenant placement, fenced movement, PostgreSQL HA and object recovery, multi-node OpenSearch, independent scaling and observability. It preserves Tasks 05–13 and requires two million roots, 100 tenants, bounded per-operation 50-QPS tests, 100/250/500-QPS system tests and a separate ten-pod 500-QPS result. Provider/security policy, physical contracts, numerical acceptance criteria and executable production evidence remain open. No implementation or production-readiness claim is made.

## Task 15 — Final P0 Review and Implementation Handoff

**P0 design complete; ready to begin P1.** The [final review and solo implementation handoff](TASK15_IMPLEMENTATION_HANDOFF.md) classifies Tasks 05–14 decisions, defines the smallest production-capable lexical release, separates coding dependencies from production unknowns, and gives one engineer with Codex a serial roadmap. Start with authenticated transactional canonical item creation and tenant-scoped idempotent receipts/journal/outbox, then complete the two-tenant local search slice. Dedicated tiers, complex tenant moves, multi-region and advanced retrieval are deferred without weakening frozen boundaries. Production qualification and full legacy replacement remain unapproved; no implementation is performed by Task 15. This checkpoint supersedes earlier in-progress P0 status notes and assigns remaining artifacts to their dependent implementation or release gates.
