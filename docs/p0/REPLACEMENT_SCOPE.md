# P0 Replacement Scope and Compatibility Record

Recorded: 2026-09-09. Status: source-supported scope recorded; runtime workload and compatibility acceptance remain open. No P1 implementation or architecture redesign is authorized by this record.

**Governing R03 update — 2026-09-12:** minimum practical backend change is a **hard migration requirement**. Preserve both GeneralData/Catalog abstractions and existing caller contracts where practical; local adapter/registration/configuration translation is preferred. Any necessary above-adapter change must explain the abstraction limitation, what breaks without it, exact affected callers, and whether translation could avoid it. Current traffic evidence is sufficient; remaining production logging discovery is deferred under the [readiness review](READINESS_REVIEW.md). Every retained primary synchronous operation requires its own ≥50-QPS single-pod qualification. Future consumers may call a clean versioned platform API directly, without forcing existing callers to migrate or forcing legacy DTO changes. R04 additionally requires minimum tenant/source provisioning and isolation; billing/advanced tenant UI remain deferred.

## SaaS Core versus Tapsi replacement boundary

R04 makes this file the scope of the **Tapsi replacement integration**, not the universal SaaS domain. GeneralData/Catalog query adapters preserve existing callers; an external Tapsi source connector maps ingestion into public canonical APIs. Core does not consume native SQL/CAP/events. [Task 06](CATALOG_UPDATE_CONTRACT.md) is frozen connector evidence; the [canonical contract](CANONICAL_INGESTION_CONTRACT.md) separately supports other customers, optional groups, multiple offers, no-version and snapshot inputs.

## Evidence and decision boundary

The user designates the supplied [Searchia integration report](evidence/Searchia.txt), dated 2026-09-09, as the current backend evidence source of truth. References below identify its sections. Its `CONFIRMED_FROM_CODE` findings are accepted **from the provided investigation report**; this P0 update does not claim an independent rescan of the three backend repositories. Checked-in behavior does not establish deployed provider settings, traffic, cache effectiveness, timeout values or external callers. The user's accompanying request establishes the migration and replacement-scope requirements.

The confirmed architecture is Client → QuickCommerce Gateway/BFF → GeneralData Web API → Searchia handler → GeneralData `ISearchiaService` → Searchia. The BFF calls GeneralData rather than Searchia directly. Its distributed setting selects Searchia, IPlus or the Mongo/facet flow at runtime. Catalog independently calls Searchia for admin matching flows. [Report §§1–3, 5–7]

Prefer existing backend callers → existing service/handler contracts → compatibility adapter → new search platform. Preserve these two independent interfaces and their caller-facing DTOs where practical:

- GeneralData: `HIT.Hastim.GeneralData.Queries.QueryACL.Searchia.ISearchiaService`.
- Catalog: `HIT.Hastim.Catalog.Application.Contracts.Search.Searchia.ISearchiaService`.

These are separate contracts and implementations, not one global abstraction. Translate into the new platform behind each boundary. Broad BFF, controller, application-handler or public/internal DTO changes are not the preferred migration strategy. Caller changes need a concrete technical or product reason that cannot reasonably be isolated in the adapters; names alone do not justify refactoring. This records the preferred boundary, not proof that a complete adapter substitution already works. [Report §§14–15; user requirement]

## Replacement coverage

| Classification | Workload or dependency | Decision |
|---|---|---|
| **IN_SCOPE** | Online product search, including pagination, facets, filters and sort modes | Preserve required behavior through the GeneralData boundary and all confirmed entry routes. |
| **IN_SCOPE** | Store search and search within a store | Include the store result contract and the product calls that current store-view handlers also issue. |
| **IN_SCOPE** | Query suggestion | Preserve suggestion text and category IDs, including existing category hydration. |
| **IN_SCOPE** | Recommendation | Preserve ordered product IDs and hydration; include the cache behavior that suppresses provider calls. |
| **IN_SCOPE** | Catalog admin product search, text/attribute matching and selected-candidate detail matching | Preserve required matching/filter/score contracts behind the Catalog boundary where practical. |
| **IN_SCOPE** | Catalog image matching | Existing admin workload requiring compatibility acceptance; it is not merely a future optional consumer feature. |
| **IN_SCOPE** | Both adapters and compatibility contracts supporting the above flows | Cover their product/store/suggestion/recommendation/bulk/image operations as applicable. Catalog store/suggestion methods have no traced callers; their active use remains unconfirmed and creates no measured traffic assumption. |
| **OUT_OF_SCOPE as Searchia traffic** | ProductWidget v1/v2, CategoryWidget, VendorWidget, BrandWidget, HomePageView v1/v2/v3 | Traced implementations use facet/other flows and do not call Searchia. Do not add their requests to the Searchia replacement baseline. |
| **OUT_OF_SCOPE as direct Searchia traffic** | Recommendation-cache flush and product-view aggregation jobs | Both discovered jobs make zero Searchia calls. Their cache/data effects remain relevant dependencies. |
| **OUT_OF_SCOPE as replacement targets** | Insight itself; existing IPlus and Mongo/facet implementations | Retain knowledge of provider alternatives and upstream data without expanding this project into replacing them. |
| **NEEDS_CONFIRMATION** | External callers/indexers/exporters; Catalog dormant methods; deployed prefixes/provider flags/caches/timeouts | The report covers three repositories. Absence there does not establish absence in the wider platform. |

Evidence: report §§1, 5–6, 12, 16, 20.

The approved architecture's lexical milestone is an intermediate release. It cannot establish complete Searchia retirement while store search, recommendation or Catalog matching/image contracts remain unmet. Any narrower cutover must explicitly record which operations move and which retain the incumbent during coexistence; full retirement requires acceptance for every in-scope flow. The existing optional future image capabilities do not waive the current admin image-matching requirement. This is a scope/acceptance gap to resolve in P0, not authorization to redesign online vision serving or add heavy image inference to ordinary query requests.

## Compatibility obligations

E06 now supplies [GeneralData product-search design evidence](GENERALDATA_PRODUCT_CONTRACT.md): reported snapshot types and source-derived outlines, not current-commit or executed-fixture proof. Accept it for adapter design; keep grouped-total, final empty-envelope and exact compiled-type reconciliation at affected integration/qualification. Other operation contracts remain in scope.

Equivalent caller-visible behavior is the target. Engine internals may differ; matching the old wire encoding is unnecessary when adapters can translate it. Acceptance evidence and any deliberate behavior changes remain outstanding.

| Surface | Behavior to preserve or explicitly resolve at the adapter boundary |
|---|---|
| Identity, ranking and hydration | GeneralData returns ordered product IDs and later hydrates MongoDB entities in that order. Store/vendor and recommendation ordering must survive hydration too. Catalog matching hydrates through Mongo/EF. Preserve existing hydration responsibilities and identifier conversion; do not replace caller contracts with new full-document responses by assumption. |
| Grouping | GeneralData product grouping uses `parent_id`, `attributeId`, `attributeValueId`; store grouping uses `seller.id`. Recommendation grouping also includes `_ai_similarId`. Equivalent grouping and duplicate behavior require fixtures; field names may translate internally. |
| Pagination and totals | Current product offset is `(PageNumber - 1) * PageSize`, with `size = PageSize`. Preserve page/size, total-hit and store-total semantics, including their relationship to grouping. The report does not settle Searchia's service-side total semantics in every case; do not silently substitute a cursor-only public contract or a different count definition. |
| Filters and facets | Preserve publication/brand-publication rules, acceptable condition and express constraints, category/vendor/excluded-vendor/brand/product IDs, availability, BNPL, city/location, in-person delivery, price and attribute constraints. Return equivalent category/brand/vendor/price/attribute facet values and counts, including acceptable-condition values. Preserve requested-facet behavior and supported sorts; translate configured field names and filter syntax internally. |
| Sort modes | Cover fastest shipping, discount, popularity/ratings, price ascending/descending, bestselling/sales, VIP score, newest and MostVisited/views. This contract does not prove how every ranking field is populated. |
| Suggestions | Return query strings plus category IDs expected by GeneralData/BFF, with existing category metadata hydration and early-exit behavior. |
| Recommendation | Preserve returned product-ID order and hydrated result behavior. Current provider request uses `from=1`, `size=1000`, grouping and optional parent exclusion. Its adapter accepts a non-null entity without checking `StatusType`, unlike product/suggestion operations; do not assume identical failure mapping. Mongo entries fresh within one day can prevent the call; missing source products also prevent it. |
| Pinned and tracking | Product/store `pinned` state is carried by existing results and should remain where required. `queryId` propagates through GeneralData; preserve or translate it pending confirmation of tracking consumers. |
| Personalization and user token | GeneralData enables personalization and derives `userToken` from the incoming JWT subject, falling back to `guestId`; parse failure produces null. Handler-level `UserId` and `SessionId` are accepted but not forwarded by the adapter. Preserve the actual token/null behavior or explicitly approve its change; accepting a token alone does not prove equivalent personalization. |
| Catalog matching scores | Text matching maps `documentInfo.score` to `ceil(score * 100)`; image results `{pid, score}` map to product IDs and the same percentage conversion. Preserve output representation and caller ranking/threshold needs; do not assume scores from a different model are calibrated equivalently. |
| Empty results and failures | Search/suggestion normally require HTTP success and `statusType=SUCCESS`; many malformed/non-success responses and exceptions collapse to null. GeneralData search returns null when product search does; Catalog admin search maps null to an empty result object. Catalog image non-2xx maps to null, but transport/deserialization exceptions can propagate. Preserve these distinctions pending deliberate revision; a fabricated empty success must not hide an outage in measurement. Empty store query returns zero stores without a store-provider call. |

Evidence: report §§4.1–4.6, 10, 14. Exact current service-side defaults and null/missing-field edge behavior still need contract examples (§20).

Four known leaks constrain the migration: BFF uses Searchia-named GeneralData routes/DTOs; Catalog handlers construct Searchia `filters`/`optionalFilters` outside the adapter; provider switches contain the Searchia enum/string; and the interfaces/DTO sets are independent. Retaining route/DTO names and switch semantics is practical even when their implementation changes. Catalog caller syntax needs compatible parsing/translation behind its adapter or a justified, narrowly scoped caller change. The one-element `bulkSearch` array, Searchia URLs/headers and internal serialization do not need preservation inside the new platform. [Report §§14–15]

Track two reported quirks explicitly before compatibility acceptance: the store acceptable-condition filter is built from `ProductIds`, and suggestion `AnalyticsTags` is serialized using the runtime collection's `ToString()` representation. Record observed behavior and decide whether to preserve or deliberately correct it; neither accidental reproduction nor silent correction is an accepted assumption. [Report §§4.2–4.3]

## Dependency and workload limits

Insight is currently **DATA_DEPENDENCY**: `ProductViewEvent` → GeneralData subscriber → Mongo `UserProductView` → scheduled aggregation → GeneralData product view counters. No synchronous Insight call is confirmed on the online search path. Whether those counters populate Searchia's `views` field used by MostVisited is **UNKNOWN**. The replacement must be able to consume equivalent behavioral/ranking data if that pipeline is confirmed, without making Insight a synchronous query dependency. Neither concrete event transport nor an external indexing/export path is established by this report. [Report §§8, 12–13, 20]

Maximum confirmed normal direct fan-out before retries is **4** for one eligible BFF SearchView v2/v3 request: up to three GeneralData requests, yielding product, facet-product, conditional store and optional suggestion calls. GeneralData search/suggestion Redis cache hits and recommendation Mongo cache hits can suppress provider calls. Runtime provider selection, SearchOption/facet distribution and cache effectiveness remain unknown. BFF → GeneralData has three immediate retries (up to four attempts) for retryable failures; this is a separate failure-amplification scenario, not a normal multiplier producing 16 calls per request. External retries and where failed attempts stop remain unknown. [Report §§7, 9–11]

E01's historical counts are 490,553 SearchView and 476,854 suggestion requests. The later [baseline E04](BASELINE_REPORT.md#e04--quickcommerce-seven-route-minute-export) supplies method-constrained observed counts of 490,548 and 476,841, plus zero observed requests for the five additional BFF routes in the same week/host. E05 reconciles all seven exact-route totals and reports zero prefix-only suggestion matches; Task 03a is complete. These observations do not remove any source-confirmed route or contract from scope, establish global inactivity, or supply direct GeneralData/Catalog demand. The prior 2M/day assumption remains unsupported. Retain ≥50 QPS single-pod qualification, Kubernetes scaling and procurement deferral; full replacement demand remains unverified.

## Source route inventory and measurement boundaries

These are controller routes or route templates **as reported**, not verified deployed URLs. Match method, owning service/deployable and observed route together. Resolve actual gateway/base prefixes and supported concrete versions from routing/log evidence; do not invent numeric versions for `v{version}` or infer unseen Admin aliases. The BFF client's relative `Web/GeneralData/Searchia/search` and `/suggestion` paths demonstrate an additional internal hop, not an extra public workload to add to BFF totals. [Report §§2, 5, 17–18]

`S` means the route uses Searchia only when the distributed provider setting selects it; production values are unknown. The final column is the maximum direct Searchia calls on a normal eligible uncached path **before retries**, not measured traffic. Cache hits, early exits and an alternative provider where applicable can yield zero.

| Owning service/deployable | Method and controller route(s) | Provider condition | Maximum |
|---|---|---|---:|
| QuickCommerce BFF | `GET /View/SearchView` | S; term length >1; page 1 includes stores | 2 (later pages 1) |
| QuickCommerce BFF | `GET /View/v2/SearchView` | S; term length >1; SearchOption/facets/suggestion conditions | 4 |
| QuickCommerce BFF | `POST /View/v3/SearchView` | Same as v2; already measured at explicit ingress | 4 |
| QuickCommerce BFF | `GET /View/SearchView-Store` | S; term length >1; product plus store | 2 |
| QuickCommerce BFF | `GET /View/StoreView-Search` | S; term length >1; two product searches | 2 |
| QuickCommerce BFF | `POST /View/v2/StoreView-Search` | Same as prior route | 2 |
| QuickCommerce BFF | `GET /Product/Search/Suggestion` | S; local exits/cache possible; already measured | 1 |
| GeneralData Web | `POST /Searchia/search`; `POST /Searchia/v{version}/search` | Explicit Searchia; product plus conditional store | 2 |
| GeneralData Web | `POST /Searchia/suggestion`; `POST /Searchia/v{version}/suggestion` | Explicit Searchia; local exits/cache possible | 1 |
| GeneralData Web | `POST /Searchia/recommendation`; `POST /Searchia/v{version}/recommendation` | Explicit Searchia; existing product and cache miss required | 1 |
| GeneralData Web | `POST /Search/search`; `POST /Search/v1/search`; `POST /Search/v2/search` | S; product plus conditional store | 2 |
| GeneralData Web | `POST /Search/universal-search`; `POST /Search/v1/universal-search`; `POST /Search/v2/universal-search` | S; product plus conditional store | 2 |
| GeneralData Web | `POST /Search/autocomplete`; `POST /Search/v1/autocomplete`; `POST /Search/v2/autocomplete` | S; local exits/cache possible | 1 |
| GeneralData Admin | `POST /Searchia/search` | Explicit Searchia; product plus conditional store | 2 |
| GeneralData Admin | `POST /Search/search`; `POST /Search/universal-search` | S; product plus conditional store | 2 |
| GeneralData Admin | `POST /Search/autocomplete` | S; local exits/cache possible | 1 |
| Catalog Admin | `POST /simple-products/search` | Direct Catalog product search; see report inconsistency below | 1 |
| Catalog Admin | `POST /simple-products/get-matching-product`; `POST /configurable-products/get-matching-product` | Direct bulk/text matching | 1 |
| Catalog Admin | `POST /simple-products/get-matching-product-file`; `POST /configurable-products/get-matching-product-file` | Direct image matching | 1 |
| Catalog Admin | `POST /simple-products/get-matching-product-detail`; `POST /configurable-products/get-matching-product-detail` | Only if `SearchProductCandidate != null` | 1 |

The detailed caller inventory (§5) confirms Catalog `POST /simple-products/search` → `SearchProductAsync` with controller/handler references, and §17 includes it for measurement. A sentence in §4.1 instead says that regular product operation has no confirmed caller. Retain the route in scope using the detailed positive caller evidence; record this report inconsistency for owner clarification rather than silently resolving it as a new code finding. It does not prevent measuring the route.

Keep public BFF ingress, GeneralData Web/Admin ingress, Catalog Admin ingress and direct provider egress as separate measurement boundaries. Internal BFF attempts repeat logical requests, while caches suppress egress. Sum only comparable disjoint observations with known provenance; provider-neutral route volume alone does not prove Searchia volume. Admin routes may be absent from public telemetry, so missing coverage must remain unknown rather than zero. No discovered background job contributes direct Searchia requests; external jobs/callers remain unknown. [Report §§17–20]
