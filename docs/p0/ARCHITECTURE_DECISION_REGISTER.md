# P0 Architecture Decision Register

Recorded: 2026-09-07; latest governing amendment 2026-09-13 (Tasks 09–13). Scope: traffic/capacity evidence, backend integration, replacement scope, the minimum-change migration constraint, SaaS configuration, runtime, data-plane, storage and canonical API boundaries. Architecture V0.9 remains the approved architectural direction; this record does not authorize P1 implementation.

The [P0 Baseline Report](BASELINE_REPORT.md) contains the findings and evidence limitations. The [P0 Benchmark Specification](BENCHMARK_SPECIFICATION.md) defines qualification and compatibility checks; the [replacement-scope record](REPLACEMENT_SCOPE.md) contains the route and contract inventory. These incremental decisions govern conflicting older capacity or integration/scope interpretations in [Architecture V0.9](../TAPSI_SEARCH_ARCHITECTURE.md), without reopening unrelated technology choices.

## Evidence and status meaning

| Evidence | Basis | Scope and limitation |
|---|---|---|
| E01 | User-reported production NGINX investigation at `qcommercegw.tapsi.shop`, covering `2026-08-31T00:00:00Z` inclusive to `2026-09-07T00:00:00Z` exclusive. | Seven-day aggregates and a reported seven-day ES\|QL top-second result. Accepted and recorded as reported measurements; the underlying seven-day raw data and extraction query have not been independently checked here. |
| E02 | Supplied `p0_search_traffic_2026-08-31_00-06_UTC.csv`, analyzed separately in the baseline report. | Covers only six hours on 31 August. CSV-derived percentiles, maxima, rolling peaks and burst durations apply only to that interval. It cannot independently establish the seven-day global maximum, seven-day percentiles or seven-day telemetry completeness. See the baseline report for verified file coverage and metrics. |
| E03 | User-designated [Searchia.txt source investigation](evidence/Searchia.txt), dated 2026-09-09; provenance/hash recorded in the baseline. | Current source of truth for backend integration evidence across Catalog, GeneralData and QuickCommerce. Accepted from the supplied investigation, not independently rescanned here. Code paths do not prove deployed selection, frequencies, cache effectiveness or external pipelines. |
| E04 | [Seven-route minute CSV](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_PER_MINUTE.csv) and [summary/query](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_SUMMARY.md), recorded 2026-09-09. | Independently validated 70,560-row grid and counts; coverage is `observed`. Method-constrained extraction totals 967,389, with a broad suggestion-prefix predicate and no attached five-route zero-total query. See baseline E04 for hashes, reconciliation and limitations. |
| E05 | User-supplied response to [Task 03a query](queries/verify_quickcommerce_exact_routes.http), recorded 2026-09-12; [verification/provenance](EXACT_ROUTE_VERIFICATION.md). | All seven E04 totals match; prefix-only suggestion count is zero. Observed-log query gaps closed. Normalized transcription, not independent cluster execution or proof of telemetry completeness. |
| E06 | [Task 05 product-search evidence pack](evidence/P0_TASK05_GENERALDATA_PRODUCT_SEARCH_COMPATIBILITY.md), assessed 2026-09-12. | Reported snapshot-exact types, commit/revision alignment unverified; four source-derived unexecuted fixture outlines. Accepted for adapter design, not certified integration or legacy total/envelope parity. [Assessment](GENERALDATA_PRODUCT_CONTRACT.md). |
| R01 | User's explicit capacity and campaign requirements accompanying E01. | Requirements for future qualification, not evidence that the proposed platform already achieves them. |
| R02 | User's explicit minimum practical backend-change constraint and replacement-scope instructions accompanying E03. | Approved migration/acceptance requirements. Preserve the two existing adapter caller contracts where practical; do not redesign the platform or start P1. |
| R03 | [Explicit user direction, 2026-09-12](evidence/P0_DIRECTION_2026-09-12.txt). | Hard minimal-backend-change constraint; ≥50 QPS per primary operation per pod; multi-consumer API horizon without a complex tenant platform; current traffic evidence sufficient and further logging discovery deferred unless decision-critical. Requirements, not new performance evidence. |
| R04 | User SaaS/source-agnostic architecture correction in conversation; [audit and resolutions](SAAS_BOUNDARY_REVIEW.md). | Governing requirement: multi-tenant Core, public canonical ingestion/snapshots, external customer connectors, optional groups/multiple offers, explicit no-version modes. Task 06 frozen for Tapsi connector design only. Supersedes conflicting R03 tenancy deferral/customer-bus assumptions; no P1. |
| A01 | Approved Architecture V0.9 and the preceding P0 instructions. | Architectural direction is approved; performance, catalog, freshness and operational hypotheses require evidence. |

**CONFIRMED** identifies a recorded measurement with its stated evidence basis, or an approved requirement explicitly labeled as such. It does not mean an unrun benchmark passed. **MODIFIED** replaces the interpretation or use of a previous assumption. **STILL UNVERIFIED** means the evidence does not establish it; the current architectural choice remains in place where applicable.

For E03, **CONFIRMED_FROM_CODE** means confirmed by the supplied source investigation, not production observation. **RUNTIME_CONFIG_REQUIRED** and **UNKNOWN** retain the report's distinction between configuration-dependent behavior and missing evidence.

## Governing SaaS boundary — R04

The [boundary audit](SAAS_BOUNDARY_REVIEW.md) identifies and revises eight conflicting assumptions in the architecture, including diagrams. The [canonical contract](CANONICAL_INGESTION_CONTRACT.md) is separate from the [frozen Tapsi connector contract](CATALOG_UPDATE_CONTRACT.md). Customer database independence does not prohibit the platform's own selected PostgreSQL/OpenSearch implementation.

| ID | Decision | Status | Required boundary |
|---|---|---|---|
| P0-S01 | Customer integration entry | **REVISED — API-FIRST** | Customer/connector → public authenticated canonical ingestion API → Core acceptance/projection. No Core customer Kafka/RabbitMQ/CAP consumer or native event/type handlers. |
| P0-S02 | Customer storage and bootstrap | **REVISED — CONNECTOR-OWNED** | Approved source DB/API/export reads and native cursor/catch-up live externally. Connector pushes canonical scoped snapshots/updates; Core rebuilds from its accepted state. No customer DB credentials or direct SQL/CDC in Core. |
| P0-S03 | Canonical model | **REVISED — SOURCE-AGNOSTIC** | Opaque tenant-scoped item IDs, optional group_id, zero-to-many seller offers/commercial states and scoped inventory. Tapsi Product/variant/table/cardinality relationships do not define universal Core semantics. |
| P0-S04 | Source versions | **REVISED — MODE-SPECIFIC** | Support native monotonic domain versions, platform-revision CAS plus connector refresh/reconciliation, and snapshot-only publication. No fake source order from arrival time/message IDs. Source-version absence does not bar ingestion; coverage/freshness limits remain explicit. |
| P0-S05 | Multi-tenancy | **REQUIRED FROM FOUNDATION** | Tenant/source registration, scoped credentials, per-tenant authorization/data isolation, IDs/receipts/snapshots/tombstones/caches and bounded resource protection. Manual provisioning is acceptable; billing/advanced UI remain deferred. R03 cannot defer tenant correctness under R04. |
| P0-S06 | Task 06 meaning | **FROZEN FOR DESIGN — TAPSI CONNECTOR ONLY** | Source mappings/cardinality supplied by the user are connector evidence; not independently re-audited table/event code here. Unknown exact guarantees remain connector acceptance checks. Core never interprets CAP/AggregateVersion/customer event names. |
| P0-S07 | Internal transport | **REVISED — PLATFORM PRIVATE** | Durable platform inbox/outbox work is independent of customer infrastructure. Optional internal Kafka is an implementation/operations choice with platform ownership; no customer must supply a broker or change native transport. |
| P0-S08 | Portability acceptance | **REQUIRED; IMPLEMENTATION NOT TESTED** | A second ecommerce tenant with a different DB, REST/webhooks, standalone SKUs and multiple sellers integrates by connector/mapping configuration only. Include unversioned and snapshot-only modes and cross-tenant same-ID cases without Core changes. |

Minimal Tapsi caller changes and its two query abstractions remain required. Source connector and query compatibility adapters are distinct. Per-primary-operation ≥50-QPS qualification, mixed/scaling tests, procurement deferral and no additional low-value logging discovery remain unchanged. No P1 implementation has begun.

## Governing constraints — R03, 2026-09-12

R04 above supersedes only conflicting internal-consumer/tenant-deferral interpretations; R03 remains governing for minimum caller change, qualification and traffic sufficiency.

R03 supersedes product-only capacity interpretations and any earlier requirement to finish production traffic/logging discovery before progressing. The [readiness review](READINESS_REVIEW.md) classifies remaining work by decision impact, including R04-required SaaS foundation controls. P0 continues on material contracts, migration safety, relevance and benchmark validity; no P1 implementation or benchmark success is implied.

| ID | Decision | Status | Requirement / consequence |
|---|---|---|---|
| P0-M01 | Minimal TapsiShop backend change | **HARD MIGRATION REQUIREMENT** | Keep the current backend operating model fundamentally intact. No broad BFF/controller/handler/internal-route/DTO or unrelated-service redesign. Correctness and safe migration precede purity. |
| P0-M02 | Two compatibility boundaries | **CONFIRMED — required preferred boundaries** | Preserve GeneralData and Catalog `ISearchiaService` contracts where practical; replace/translate behind them. Preserve ordering, grouping, pagination/totals, facets, suggestions/categories, recommendations, consumed pinned/token behavior, hydration and deliberate null/error semantics. Neither a global interface merger nor a Searchia wire clone is required. |
| P0-M03 | Backend-change budget | **CONFIRMED — requirement** | Prefer no caller change; accept localized adapter/registration/config changes; avoid controller/application-service changes and strongly avoid widespread cross-service migration. Before any above-adapter proposal, explain the abstraction limitation, failure without change, exact affected callers and whether translation can avoid it. No such caller change is selected now. |
| P0-M04 | Qualification unit | **MODIFIED — requirement, unmeasured** | Each retained primary synchronous platform API operation must independently sustain ≥50 QPS on one Search API pod under production-like workload and defined latency/error SLOs. Includes product, suggestion/autocomplete where retained, store, recommendation and Catalog matching/image operations. Mixed results cannot replace individual qualification. |
| P0-M05 | Mixed workload and scaling | **CONFIRMED — requirement, unmeasured** | Also run declared representative mixed workloads: 50 single-pod, 100 multi-pod, 250 campaign/scaling, 500 high stress, optional 1,000 breaking point. Measure 1/2/3/5-pod scaling and API/search/inference/cache/storage/network/CPU/memory/pool bottlenecks; no linear assumption. Pre-scale and warm for known campaigns. |
| P0-M06 | Sufficient traffic evidence | **CONFIRMED — user acceptance for current architecture phase** | E01–E05 are a sanity-check baseline, not the primary sizing requirement or permanent ceiling. Do not reconstruct exact Searchia rate. 2M/day stays unsupported; procurement stays measurement-dependent. Task 04 logging discovery is deferred and not a P0 blocker. |
| P0-M07 | Evidence reopening rule | **CONFIRMED — requirement** | Request further runtime/logging evidence only if a named architecture/benchmark decision depends on it AND the qualification/scenario model cannot resolve that decision. Record the decision impact and smallest needed evidence. Defer low-value completeness work; retain correctness, migration, catalog/update, relevance and benchmark prerequisites. |
| P0-M08 | Future consumers and API evolution | **CONFIRMED — bounded extensibility requirement** | New versioned internal API may serve additional backend services/applications/products directly. Current TapsiShop callers remain behind compatibility adapters. Independently deploy/scale the platform; keep engine/ML/index/storage/topology internals out of callers. R04 supersedes tenant deferral: require tenant/source provisioning, scoped authentication, data isolation and bounded-resource controls. Billing, advanced provisioning UI and elaborate placement remain deferred. |
| P0-M09 | Decision precedence | **CONFIRMED — requirement** | Correctness/relevance → safe migration → minimal backend change → availability/degradation → performance/scalability → operational simplicity → future extensibility → purity. |

## Traffic and capacity decisions

| ID | Assumption or decision | Status | Conclusion and evidence |
|---|---|---|---|
| P0-T01 | Explicit search measurement boundary | **MODIFIED by E04 provenance clarification** | E01 intended the SearchView v3 and suggestion method/path pairs but E04 describes that earlier extraction as path-only. Preserve E01 as historical reported evidence. E04 applies method constraints, with exact-route totals subsequently reconciled by E05 under P0-T05/T08. No separate autocomplete service is established; neither extraction covers all Searchia calls. |
| P0-T02 | Current seven-day explicit search volume | **CONFIRMED — user-reported measurement** | E01 reports 490,553 product-search requests and 476,854 suggestion requests: 967,407 combined, 138,201/day and 1.59955 requests/s averaged over seven days. This is a provisional observed baseline for this boundary and window, not a future campaign forecast. |
| P0-T03 | Observed peaks for explicit search | **CONFIRMED — user-reported measurement** | E01 reports a maximum aligned minute of 285 combined requests at `2026-09-05T15:01:00Z` (4.75 requests/s averaged across that minute), and approximately 20 requests in the highest one-second bucket found by the seven-day investigation. The 20-RPS result is reported, not independently verified by E02; an aligned-minute rate is not an instantaneous or rolling-minute peak. No supplied evidence establishes current 250–500-QPS production bursts for these two flows. |
| P0-T03a | Supplied raw CSV coverage and local peaks | **CONFIRMED — computed from E02** | 21,600 consecutive unique seconds cover `[2026-08-31T00:00:00Z, 2026-08-31T06:00:00Z)`: 6,345 product + 5,840 suggestion = 12,185 requests. Combined maximum second is 8; rolling 10/60-second maxima are 30/115 requests. Every row is labeled complete, which does not independently prove logging completeness. The other 162 hours are not supplied, not demonstrated telemetry loss. [Computed evidence](evidence/traffic_00-06_analysis.json). |
| P0-T04 | Prior approximately 2M searches/day and 500K-in-six-hours figures | **STILL UNVERIFIED / NOT SUPPORTED BY CURRENT EXPLICIT SEARCH INGRESS DATA** | E01 does not support applying these figures to the measured explicit-search boundary. Their source and denominator remain unresolved; they may describe broader discovery, internal Searchia calls, wider commerce traffic or another boundary. This does not prove those broader counts false. Obtain the original definition and reconcile its call paths. |
| P0-C01 | Use of 2M/day as an initial sizing input | **MODIFIED** | Exclude the unverified 2M/day figure from initial infrastructure sizing unless a measurement at a defined relevant boundary proves it. Use E01 as the current explicit-ingress baseline while closing its coverage and workload gaps. The approximately 2M catalog-item assumption is separate and is not revised by request counts. |
| P0-C02 | Single Search API pod qualification | **MODIFIED by R03 — approved requirement; unmeasured** | At least 50 QPS individually for each retained primary synchronous operation on one pod, with declared payload/resources, production-like workload and defined latency/error SLOs. The earlier product-only minimum is extended by P0-M04. |
| P0-C03 | Interpretation of 100/250/500/1,000 QPS | **MODIFIED** | R01 defines 100 QPS as normal multi-pod qualification with substantial current headroom; 250 QPS as campaign/growth/scaling qualification; 500 QPS as high-stress or extreme-campaign characterization; and 1,000 QPS as an optional breaking-point test. These replace 250/500 QPS as current production-sizing premises and may be revised by later P0 evidence. |
| P0-C04 | Stateless Search API and Kubernetes scaling | **CONFIRMED — retained design requirement; efficiency still unverified** | Keep API replicas horizontally scalable. Qualify one pod at ≥50 QPS, target near 100 QPS with two pods and near 150 QPS with three, and characterize five pods around 250 QPS. Measure scaling efficiency and shared bottlenecks; do not assume perfect linear growth or infer end-to-end capacity from API replica count. |
| P0-C05 | Campaign capacity preparation | **CONFIRMED — approved operational requirement** | For scheduled campaigns, pre-scale API replicas, warm required models/caches, and verify OpenSearch and inference capacity before the event. Retain reactive HPA for unexpected load. E01 supplies no campaign-demand forecast or HPA performance measurement. |
| P0-C06 | Previous 44-vCPU/160-GiB and 100-vCPU/344-GiB topologies | **MODIFIED** | Treat these as historical illustrative allocations, not procurement requirements or demonstrated capacity. Initial sizing must follow measured API, OpenSearch and inference throughput, catalog shape, updates, latency, redundancy and campaign headroom. Lower observed ingress does not remove redundancy, failure-domain, recovery, freshness or N−1 qualification requirements. |
| P0-C07 | Latency/error SLO achievement and final production allocation | **STILL UNVERIFIED** | Traffic counts alone establish neither incumbent latency/errors nor future-service throughput. Preserve the existing P95 <400 ms target; agree the complete measurement boundary and error/timeout acceptance criteria during P0. No procurement amount, pod resource allocation, campaign commitment or P1-readiness claim follows from this traffic record. |

## Backend, scope and migration decisions — 2026-09-09

| ID | Decision | Status | Conclusion and evidence |
|---|---|---|---|
| P0-I01 | Current online architecture | **CONFIRMED_FROM_CODE** | Client → QuickCommerce BFF → GeneralData Web API → Searchia handler → GeneralData `ISearchiaService` → Searchia. The BFF has no direct Searchia call. Runtime provider selection exists; production selection requires configuration evidence. E03 §§1–3, 5–7. |
| P0-I02 | Minimum-change migration boundary | **HARD REQUIREMENT under R03** | Preserve the two independent GeneralData/Catalog search contracts where practical and translate behind them. No broad caller redesign; use P0-M03 four-part justification for any necessary above-adapter change. |
| P0-I03 | Compatibility versus wire protocol | **CONFIRMED — approved requirement** | Preserve ordered IDs and hydration, grouping, pagination/totals, facets, suggestions/categories, recommendation ordering, required pinned state, actual personalization token behavior and deliberate error/null semantics. New internals need not reproduce Searchia's bulk array, headers, URLs or serialization. Catalog filter/optional-filter strings, Searchia-named DTOs/routes/provider switch and two interfaces are leaks to translate without purity refactors. R02; E03 §§4, 10–11, 14–15. |
| P0-I04 | Complete replacement scope | **MODIFIED — approved scope supported by code** | Include product/store search, suggestions, recommendations, Catalog admin product matching and image matching with required contracts. A lexical-only cutover is a subset during coexistence; full retirement waits for every in-scope flow. Existing admin image matching is distinct from optional future visual enrichment. R02; E03 §§4–6, 16–17. |
| P0-I05 | Excluded route families | **CONFIRMED_FROM_CODE** | ProductWidget, CategoryWidget, VendorWidget, BrandWidget and HomePageView traced routes do not call Searchia. Exclude them from this Searchia workload; class-name matches do not override traced routes. E03 §§5, 16. |
| P0-I06 | Insight dependency | **CONFIRMED_FROM_CODE — DATA_DEPENDENCY** | ProductViewEvent → GeneralData subscriber/Mongo → scheduled aggregation → product-view counters. No confirmed synchronous online-search dependency. Export into Searchia `views` for MostVisited remains **UNKNOWN**; support equivalent asynchronous ranking inputs if confirmed. E03 §§8, 12–13. |
| P0-I07 | Normal fan-out | **CONFIRMED_FROM_CODE** | Maximum confirmed direct fan-out is **4** Searchia calls per BFF SearchView v2/v3 request before retries, through up to 3 GeneralData requests. Query/options/provider/cache gates can reduce it. It is not a runtime average and cannot convert ingress counts into exact backend calls. E03 §§5, 7, 9–10. |
| P0-I08 | Retry amplification | **CONFIRMED_FROM_CODE; runtime impact unverified** | BFF → GeneralData has 3 retries (up to 4 attempts) for eligible failures. No explicit direct-adapter retry/circuit breaker found. Benchmark actual downstream attempts, partial/repeated work and late work after timeout separately from healthy fan-out; do not call 4 × 4 normal load. External configuration and effective timeouts remain unverified. E03 §§4.7, 9, 11. |
| P0-I09 | Existing cache boundary | **CONFIRMED_FROM_CODE; RUNTIME_CONFIG_REQUIRED** | GeneralData search/suggestion Redis and fresh-within-one-day recommendation Mongo results suppress provider calls. GeneralData search caches final hydrated responses upstream of the new adapter. Production enablement, TTLs and hit ratios remain unknown; new-platform TTLs alone cannot guarantee caller-visible freshness on bypassing hits. E03 §10. |
| P0-I10 | Background Searchia demand | **CONFIRMED_FROM_CODE — scanned scope only** | No direct background caller found in the three repositories; recommendation-cache flush and view aggregation each call Searchia zero times. External indexing/export/callers are **UNKNOWN**, not proven absent. E03 §§6, 12, 20. |
| P0-I11 | Additional-route demand and 2M/day | **STILL UNVERIFIED** | Code expands the known route inventory but supplies no traffic weights. The scan provides no code-level source supporting 2M/day; P0-T04/P0-C01 remain in force. E04/E05 now establish observed BFF route counts; direct GeneralData/Catalog and provider-egress demand remain unmeasured. Keep overlapping boundaries separate. E03 §§17–20. |
| P0-I12 | Compatibility implementation and acceptance | **STILL UNVERIFIED** | Fixtures and deployed contracts are outstanding. Resolve grouped totals/page depth, recommendation's current size=1000 versus draft API cap, Catalog score calibration/filter syntax, reported quirks, null/error mapping and upstream cache freshness before claiming drop-in compatibility. Preserve the §4.1 versus §§5/17 Catalog product-caller inconsistency; include `/simple-products/search` from the detailed positive trace. E03; scope/benchmark records. |

R03 extends R01 to ≥50 QPS per primary operation per API pod. The 100/250/500/optional 1,000 levels, measured 1/2/3/5-pod scaling and campaign pre-scaling remain. E03 does not restore earlier hardware allocations, validate performance or change the approximately 2M catalog assumption.

## Route traffic refinement — E04

| ID | Decision | Status | Conclusion |
|---|---|---|---|
| P0-T05 | Refined observed control counts | **CONFIRMED — E04 export reconciled by E05 exact-route totals** | SearchView v3 490,548; suggestion 476,841; combined 967,389, or 138,198.43 per calendar day / 1.599519 RPS. E05 finds zero prefix-only suggestion matches. Differences from historical E01 remain -5/-13/-18, attributed by the investigator to method constraints. |
| P0-T06 | Five additional BFF routes | **CONFIRMED — observed zero totals verified by E05** | All five exact method/path buckets are zero and match E04. Query/result gap is closed for this host/window. Do not infer global inactivity or remove routes, store search or compatibility obligations from E03 scope. |
| P0-T07 | Minute grid and completeness | **CONFIRMED — file structure; telemetry completeness STILL UNVERIFIED** | Seven × 10,080 unique consecutive aligned minutes; all 70,560 rows are `observed`. Zero-filled grids and reported successful shards do not prove end-to-end log completeness. Numeric observed zeros are retained with that qualification. |
| P0-T08 | Exact path matching and reproducibility | **CONFIRMED — Task 03a complete** | E05 exact-route totals match E04; `suggestion_prefix_other=0`. Retain the minute export. Response: no timeout, zero failed shards, 252 successful/total, 174 skipped. No query changes reported; wall-clock execution time not supplied. Successful aggregation does not certify telemetry completeness. |
| P0-T09 | Peaks and capacity implications | **CONFIRMED — computed minute statistics only** | Combined aligned-minute maximum remains 285 at 2026-09-05T15:01Z. Nearest-rank minute P99 is 207 versus E01's reported 206; E01 estimator/raw series are unavailable. No new one-second/rolling peak is established. Preserve all capacity bands, both adapter boundaries and procurement deferral; 2M/day remains unsupported. |

## Product-search contract readiness — E06

| ID | Decision | Status | Consequence |
|---|---|---|---|
| P0-K01 | GeneralData product-search design readiness | **SUFFICIENT FOR DESIGN** | Keep the reported existing `SearchProductAsync` boundary and ordered-ID/facet/hydration/error behavior. No caller redesign or further traffic discovery is required to continue architecture. |
| P0-K02 | Type/version fidelity | **REPORTED SNAPSHOT; INTEGRATION CHECK** | E06 attributes exact declarations to a ZIP without commit alignment; this review has not inspected that ZIP. Reconcile the target compiled DTO/enum types during integration. Do not propagate enum ordinals to the native API by default or omit E03-supported filters missing in a snapshot. |
| P0-K03 | Grouped totals and zero-result envelope | **OPEN MATERIAL ACCEPTANCE QUESTIONS** | Preserve the total field and pagination semantics; exact legacy grouped-count meaning and final empty-result envelope are not proven. Resolve/test or explicitly decide a difference before affected qualification/migration. This does not block unrelated P0 architecture/catalog work. |
| P0-K04 | Four fixtures | **SOURCE_DERIVED_UNVERIFIED** | Page 1/page 2/empty/failure are acceptance outlines with placeholders, not executed tests or current incumbent response samples. Freeze concrete values and caller expectations at integration; claim no passed suite. |
| P0-K05 | Next implementation prerequisite | **RETAINED — CATALOG/UPDATE CORRECTNESS** | Establish product/variant/offer identity, source ownership, price/stock meaning, version/deletion and snapshot/update handoff before projection implementation. Task 06 is frozen for Tapsi connector design; R04 and the canonical ingestion contract govern Core separately. |

## Original P0 architecture hypotheses

The traffic investigation changes question 8 below. E03 adds compatibility constraints and identifies existing caches, but provides no measurements to reopen the other technology or correctness decisions.

| Original P0 question | Status after this investigation | What remains necessary |
|---|---|---|
| 1. OpenSearch as the single retrieval engine | **STILL UNVERIFIED** as a measured best fit; approved direction retained | Representative Persian relevance, query/update performance and operating-cost comparison. |
| 2. Three primary shards | **STILL UNVERIFIED** | Actual document/offer shape, index size, query/update throughput and recovery measurements. |
| 3. OpenSearch RAM/CPU | **STILL UNVERIFIED** | Full-catalog, representative-query, update and failure measurements. Previous topology procurement interpretation is modified by P0-C06. |
| 4. PostgreSQL versus existing MySQL for the search-owned store | **SELECTED FOR FIRST PRODUCTION TIER by Task 13; capacity still unverified** | PostgreSQL owns platform transactional canonical/hot workflow state; object storage owns large immutable artifacts/cold journal payloads. Physical topology, limits and durable projection/write/read/recovery performance remain qualification gates. |
| 5. Price/stock/offer placement and projection strategy | **STILL UNVERIFIED** | Offer multiplicity, update rates/skew, source coverage and freshness capabilities. |
| 6. Lexical candidate count | **STILL UNVERIFIED** | Judged recall, filter behavior and candidate-cost curves. |
| 7. Semantic candidate count | **STILL UNVERIFIED** | Judged recall, ANN/filter performance and fusion-cost curves. |
| 8. 250–500 QPS as current production capacity | **MODIFIED** | Now campaign/growth and stress qualification levels under P0-C03; production allocation remains measurement-dependent. |
| 9. Actual freshness limits | **STILL UNVERIFIED** | Source-to-acceptance and acceptance-to-visibility latency, checkpoints and agreed business requirements. Existing thresholds remain hypotheses. |
| 10. Safe cache reuse | **STILL UNVERIFIED** | E03 locates upstream final-response caches; runtime enablement/hit rates, identity context, invalidation and end-to-end freshness still require evidence. |
| 11. Query-embedding cache hit rate | **STILL UNVERIFIED** | Representative query/context distribution and measured cache behavior. |
| 12. `multilingual-e5-small` as first embedding model | **STILL UNVERIFIED** as a best fit; initial benchmark candidate retained | Persian commerce relevance, CPU throughput, latency and memory measurements. |

Inference capacity, concurrency, retries, bot contribution, page-one versus pagination mix, filters, sort/page sizes, query lengths, cache hit rates, update rates and future campaign demand remain unmeasured by these aggregate counts. Request counts cannot supply those values indirectly. The original N−1 arithmetic and per-component throughput examples remain hypotheses, not independently qualified capacity.

P0 remains in progress. Task 06 is FROZEN FOR DESIGN as the Tapsi source-side connector contract. R04 boundary corrections are recorded; Task 07 below subsequently freezes the canonical projection boundary. The canonical public API/mode/tenant acceptance matrix is separate from customer mappings. Current traffic is sufficient and P1 has not started.

## Task 07 — Frozen canonical projection decisions

User-directed next P0 task, completed as [two-source paper validation](TASK07_CANONICAL_VALIDATION.md), not executable acceptance. Task 06 remains unchanged.

| Decision | Frozen outcome |
|---|---|
| P0-C01 — Identity and ownership | Tenant-scoped opaque entity identity; lifecycle/domain authorities; optional groups and many offers; incarnation-pinned references. |
| P0-C02 — Commercial/inventory separation | Independent inventory entity, explicit zero-or-one inventory reference per offer, authorized shared pools and same-offer predicates; connector handles source locations/rows. |
| P0-C03 — Mutation/lifecycle | Explicit create/replace/field-mask patch/visibility/delete/recreate, guarded by mode, revisions and incarnation; retained identity/version floors. |
| P0-C04 — Snapshot concurrency | Compare captured scope mutation revisions/epochs at atomic bounded-scope publication; conflict/reconcile concurrent changes; complete owned absence only; accepted differs from visible. |
| P0-C05 — Durable projection | Canonical heads/domains/references, receipts/snapshot staging, transactional work and revisioned assembled item/progress; schema derived in [projection freeze](INGESTION_PROJECTION_BOUNDARY.md). |
| P0-C06 — Portability verdict | Both required scenarios fit the same Core; source chronology, mappings and handoff remain connector obligations. No P1 or Task 08 started. |

## Task 08 — Frozen search/index decisions

User-directed [index contract](SEARCH_INDEX_CONTRACT.md), with [acceptance cases](TASK08_INDEX_ACCEPTANCE.md). Task 05 and Task 06/07 files are unchanged. Engine documentation supports the selected mechanisms; no engine run or benchmark pass is claimed.

| Decision | Frozen outcome |
|---|---|
| P0-I01 — Search unit/mapping | One root per tenant/item, stable engine ID across incarnations, strict explicit lexical schema; nested offers and typed attributes, optional group and inventory denormalization. |
| P0-I02 — Offer correlation | One predicate for eligibility, filtered nested sort and eligible-offer facets; currency/scale, seller, stock, fulfillment and freshness stay correlated. |
| P0-I03 — Counts/facets | Native default is conjunctive lexical indexed item counts before grouping. Exact groups require complete enumeration; no silent approximation in legacy integer fields. |
| P0-I04 — Pagination | Ungrouped PIT/search_after; bounded grouped collapse/from-size; separate bounded rerank sessions. Unsupported grouped deep sorting is explicit. |
| P0-I05 — Lifecycle/generations | Strict external projection revisions and compact tombstones; canonical rebuild and per-generation worker fencing; current validation for stale PITs/caches. |
| P0-I06 — Lexical-first extension | Initial mapping requires no vectors; later versioned generation/model adds them while retaining the same canonical constraints and lexical fallback. |
| P0-I07 — Compatibility gate | Existing query DTOs/order/hydration/error propagation retained. Task 05's unresolved count/facet/depth/sort semantics require explicit operation acceptance, not customer Core branches. |

## Task 09 — Executable qualification decisions

User-directed disposable qualification spike, recorded in [Task 09](TASK09_EXECUTABLE_QUALIFICATION.md). Task 05–08 hashes remained unchanged; execution found no concrete contradiction requiring their reopening.

| Decision | Status | Consequence |
|---|---|---|
| P0-Q01 — Task 08 engine conformance | **PASS on OpenSearch 3.8.0** | All 25 acceptance cases pass against the frozen mapping and two-customer fixtures. The same nested offer predicate governs eligibility, sort and facet scope; any cross-offer price/stock combination is a hard failure. |
| P0-Q02 — Measured product-search profiles | **PASS on declared local spike** | Lexical, nested filter, price sort, facet and grouping profiles each sustained about 50 QPS with zero errors and met P95/P99 objectives. Mixed 100/250/500-QPS phases also met them. |
| P0-Q03 — Overall Task 09 verdict | **CONDITIONAL PASS** | Other primary operations, production-equivalent catalog, bounded pod resources, multiple nodes/replicas, multi-pod scaling, update/rebuild concurrency, failure/recovery and soak remain unqualified. |
| P0-Q04 — Capacity interpretation | **NO PRODUCTION SIZING CLAIM** | One node/shard with zero replicas cannot establish proposed three-node sufficiency, high availability or linear scale. Optional 1,000 QPS was not run. |
| P0-Q05 — Implementation boundary | **P0 SPIKE ONLY** | Retain reproducible mapping, fixtures, generator and raw evidence. They are qualification assets and do not authorize or constitute P1 production implementation. |

## Task 10 — Frozen SaaS control-plane decisions

The [control-plane contract](TASK10_SAAS_CONTROL_PLANE.md) governs configuration and administration without changing Task 05–09 evidence.

| Decision | Frozen outcome |
|---|---|
| P0-CP01 — Tenant runtime isolation | Complete effective configuration compiles into an immutable tenant/environment bundle; requests pin one bundle and index generation. No customer-name branch exists in Core. |
| P0-CP02 — Change classes | Ranking/rule/display settings may switch at runtime; projection-compatible changes require verified data; analyzer/type/index capability changes require a new validated generation. |
| P0-CP03 — Safe extensibility | Fields, ranking, sorts, facets and business rules use registered types and bounded declarative grammars. Customers cannot submit raw OpenSearch DSL, scripts or plugins. |
| P0-CP04 — Connector mapping | Source-to-canonical mappings, source credentials and native transports stay outside Core. Mapping revisions cannot invent Core entity types or mutate stable identity without migration. |
| P0-CP05 — Rollout correctness | Configuration revisions, CAS publication, immutable audit, versioned caches, staged activation and rollback prevent mixed or silent partial behavior. |
| P0-CP06 — Scale interpretation | Stateless API pods share durable correctness state. One-pod 50 QPS and ten-pod 500 QPS are separate measured gates; linear scaling is not assumed. |
| P0-CP07 — Portability answer | A different multi-seller REST/database customer fits through tenant/source registration, configuration and connector only at the design boundary. Executable onboarding remains unproven. |

## Task 11 — Frozen search-runtime decisions

The [Search Runtime contract](TASK11_SEARCH_RUNTIME.md) governs the tenant-neutral data-plane path. It does not change Tasks 05–10.

| Decision | Frozen outcome |
|---|---|
| P0-SR01 — Request consistency | Each request pins one authenticated tenant, immutable runtime bundle and compatible serving generation; response metadata reports them. |
| P0-SR02 — Query pipeline | Authentication, admission, normalization, validation, rules, bounded plan compilation, generation routing, engine execution and response validation are generic stages. |
| P0-SR03 — Ranking | Lexical-first bounded recipes use registered asynchronous signals and deterministic ties. Arbitrary customer scripts/DSL and synchronous source calls are forbidden. |
| P0-SR04 — Engine boundary | OpenSearch mapping, fields, routing, PIT, queries and aggregations remain private to a versioned adapter. Durable canonical projection is truth. |
| P0-SR05 — Tenant placement | Compatible smaller tenants may share generations; large or regulated tenants may use dedicated generations. Both use identical Core/API contracts and enforced tenant authorization. |
| P0-SR06 — Result semantics | Item/group totals expose exactness; offer facets remain correlated; cursor pagination binds request/bundle/generation; grouped deep traversal remains unsupported until qualified. |
| P0-SR07 — Capacity gate | Production qualification uses at least two million root items. Each primary profile must meet 50 QPS on one bounded pod; ten-pod 500 QPS is measured separately without linear assumptions. |
| P0-SR08 — Status | Design frozen only. Task 09's 100,000-item local result is not production-size or distributed qualification, and no P1 implementation has begun. |

## Task 12 — Frozen production data-plane decisions

The [production data-plane contract](TASK12_PRODUCTION_DATA_PLANE.md) governs canonical durability, asynchronous projection/indexing and operational scale without changing Tasks 05–11.

| Decision | Frozen outcome |
|---|---|
| P0-DP01 — Authoritative state | Platform transactional canonical heads/domains/references and retained floors are operational truth after acceptance; OpenSearch is a disposable projection. |
| P0-DP02 — Journal and work durability | Accepted state, immutable canonical journal/receipt and transactional outbox intent commit together. A broker may accelerate delivery but is never sole truth. |
| P0-DP03 — Projection/indexing | Generic workers build coherent full documents from consistent canonical dependencies and index at least once using external projection revisions and fenced generations. |
| P0-DP04 — Bulk/snapshot | Bounded chunks are resumable and hashed; ordinary bulk exposes per-record outcomes; snapshots stage and publish atomically only within explicit complete owned scopes. |
| P0-DP05 — Rebuild | Scan current canonical state, catch up concurrent durable work, validate, atomically switch the serving manifest, retain rollback/cursor generation, then retire safely. |
| P0-DP06 — Tenant scale | Fair admission, queues, quotas and placement isolate tenants. Shared, dedicated-index and dedicated-cluster tiers use identical Core contracts. |
| P0-DP07 — Failure behavior | Leases, idempotency, outbox recovery, dead-letter isolation, replicas, retained generations and canonical rebuild prevent loss or stale activation; degraded behavior is explicit. |
| P0-DP08 — Acceptance status | The design supports 100 heterogeneous tenants without Core changes. Physical store/SLO choices and two-million-item/100-tenant distributed evidence remain unproven P0 gates. |

## Task 13 — Frozen storage and canonical API decisions

The [storage ADR](TASK13_STORAGE_ARCHITECTURE.md) and [canonical API contract](TASK13_CANONICAL_API.md) specialize Task 12 without changing Tasks 05–12.

| Decision | Frozen outcome |
|---|---|
| P0-ST01 — First transactional store | PostgreSQL owns canonical current state and hot receipts/journal/outbox/projection workflow because acceptance needs atomic relational state, fences, idempotency and work intent. |
| P0-ST02 — Artifact/history placement | S3-compatible object storage owns large immutable bulk/snapshot bodies, reports, backups and verified cold journal segments; PostgreSQL retains authoritative metadata and required online floors. |
| P0-ST03 — Scale path | Tenant-keyed partitioning and bounded transactions precede application sharding; evidence can move placement buckets/large tenants to separate PostgreSQL clusters without Core logic changes. |
| P0-ST04 — Canonical logical schema | Tenant/source authority, entity head/incarnation/domain/reference, fences, receipts/journal/outbox, snapshots, materializations, generations and index work are platform concepts only. |
| P0-API01 — Mutation acceptance | `202` follows atomic canonical state, receipt/journal and outbox commit; indexed/visible progress is asynchronous and separately observable. |
| P0-API02 — Idempotency/concurrency | Exact retry returns the original receipt; same key/different hash conflicts; native versions, platform CAS, incarnations and scope fences prevent stale/lost/resurrected state. |
| P0-API03 — Bulk/snapshot | Bulk provides resumable chunks and per-record outcomes; snapshots stage, validate and publish atomically within captured bounded owned scopes. |
| P0-API04 — Security/errors | Tenant comes from authenticated identity; source/domain/scope authorization applies everywhere; machine-readable retry taxonomy exposes no internal or cross-tenant data. |
| P0-API05 — Remaining proof | Physical DDL, OpenAPI/JSON Schemas, exact limits/security choices and measured two-million-item/100-tenant performance/recovery SLOs remain unproven P0 gates. |
