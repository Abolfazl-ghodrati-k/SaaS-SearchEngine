# P0 Baseline Report — traffic and backend integration

Recorded 2026-09-07; amended 2026-09-09 with backend source evidence. Incremental P0 evidence, not a completed baseline or a P1 readiness decision. Architecture V0.9 remains the approved direction. The amendments cover traffic/capacity, replacement scope and the minimum-change integration constraint; they do not redesign the platform.

## Conclusion recorded

**R03 planning decision — 2026-09-12:** current traffic evidence is sufficient for this architecture phase. Remaining traffic/logging unknowns are deferred unless a concrete architecture/benchmark decision depends on them and the qualification model cannot resolve it. Sizing is driven by ≥50 QPS individually per retained primary operation per API pod, plus mixed/scaling/campaign tests. Counts are a sanity-check baseline, not a ceiling.

**E05 closure — 2026-09-12:** the supplied exact-route response reconciles every E04 total and reports zero prefix-only suggestion matches. Task 03a is complete; retain 967,389 observed requests and the existing minute CSV. The historical E04 query concerns below are resolved by this follow-up, while telemetry completeness and other service boundaries remain unverified. See [exact-route verification](EXACT_ROUTE_VERIFICATION.md).

**Latest route export, E04:** 967,389 observed log requests over the same week (138,198.43 per calendar day; 1.599519 RPS), with zero observed requests on the five additional QuickCommerce routes. These values are computed from the supplied minute CSV. Its suggestion filter is broader than an exact path and the separate five-route zero-total query is not included, and E05 now closes those two gaps with matching exact-route totals. `coverage=observed` does not certify telemetry completeness. E01 below remains the historical reported extraction, now described by the investigator as path-only.

The reported seven-day explicit-search ingress volume is **967,407 requests: 138,201/day, or 1.59955 requests/s**. The reported maximum aligned minute is 285 combined requests (4.75 requests/s averaged over that minute); the separate seven-day top-second investigation found approximately 20 requests in one second. These results do not support the old 2M searches/day figure at this measurement boundary. Its original source remains unresolved; it is **UNVERIFIED / NOT SUPPORTED BY CURRENT EXPLICIT SEARCH INGRESS DATA** and is excluded from initial sizing until independently established at a relevant boundary.

The attached CSV independently establishes only a **six-hour** interval. It supports useful local checks but cannot validate weekly second percentiles, the weekly global maximum, rolling peaks or telemetry completeness. This limitation does not block recording the user's validated aggregate investigation.

Under R03, the approved capacity requirement is **≥50 QPS individually for each retained primary synchronous API operation on one Search API pod**, with recorded resource shape, representative workload, and agreed latency/error SLOs. The other levels are 100 QPS for multi-pod qualification, 250 QPS for campaign/growth/scaling qualification, 500 QPS for extreme stress, and optional 1,000 QPS for breaking-point characterization. These are requirements, not measured platform performance. Initial hardware procurement remains undecided. See the [decision register](ARCHITECTURE_DECISION_REGISTER.md) and [benchmark specification](BENCHMARK_SPECIFICATION.md).

The supplied backend investigation now confirms the current call graph and identifies additional replacement flows. Preserve the independent GeneralData and Catalog `ISearchiaService` caller contracts where practical and translate to the new platform behind them. The two measured ingress routes remain a **partial workload baseline**: source code establishes possible calls, not their production rates. The complete [replacement-scope record](REPLACEMENT_SCOPE.md) lists routes, compatibility obligations and runtime unknowns.

## E01 — reported seven-day production investigation

**Source:** user-provided investigation from production NGINX log indices. **Ingress:** `qcommercegw.tapsi.shop`. **Window:** `[2026-08-31T00:00:00Z, 2026-09-07T00:00:00Z)`, 604,800 seconds / 10,080 aligned minutes. These are received HTTP requests, not unique users, unique logical searches, or necessarily Searchia backend calls.

**E04 provenance clarification:** the latest investigator summary describes this earlier extraction as **path-only**, despite the intended method/route labels below. Retain E01's numbers as originally reported; they are not independently established method-constrained totals. E04 adds method constraints and records the -5/-13 differences. It still needs the suggestion path predicate checked.

| Class | Explicit measured route | Scope |
|---|---|---|
| Product search | `POST /View/v3/SearchView` | Includes pagination; page-one/pagination split not yet measured |
| Search/category suggestion | `GET /Product/Search/Suggestion?Query=...` | There is no separate autocomplete service today |

Reported measurements are accepted as supplied by the investigator. Their arithmetic is checked here; the seven-day log query/results are not independently accessible in this workspace. The percentile estimator and zero-fill/extraction policy used in that investigation have not been supplied.

| Metric | Product search | Suggestion | Combined explicit flows |
|---|---:|---:|---:|
| Seven-day requests | 490,553 | 476,854 | 967,407 |
| Mean requests/day, derived | 70,079 | 68,122 | 138,201 |
| Mean requests/minute, derived | 48.665972 | 47.306944 | 95.972917 |
| Mean requests/second, derived | 0.811100 | 0.788449 | 1.599549 |
| P50 aligned-minute request count, reported | 52 | 49 | 103 |
| P90 aligned-minute request count, reported | 80 | 82 | 159 |
| P95 aligned-minute request count, reported | 88 | 91 | 175 |
| P99 aligned-minute request count, reported | 104 | 109 | 206 |
| P99.9 aligned-minute request count, reported | 129 | 127 | 243 |
| Maximum aligned-minute request count, reported | 173 | 152 | 285 |
| UTC start of maximum aligned minute | 2026-09-01 09:41:00 | 2026-09-05 15:01:00 | 2026-09-05 15:01:00 |

The combined percentile and maximum figures are supplied combined measurements. They are not calculated by adding separate route percentiles or maxima. The reported product share is 50.7080% and suggestion share is 49.2920%; this is a provisional endpoint mix, not proof that the two routes have the same cost.

**Reported one-second investigation:** the investigator examined the hottest minute at one-second resolution and ran a seven-day ES|QL top-second query. The highest bucket found was approximately 20 requests, with other high buckets around 17 and 15. The corresponding full query, exact bucket timestamps, tie counts, query completeness and raw full-week series remain unavailable here. Record approximately 20 as a reported result; do not convert it into a verified maximum from the six-hour file. A highest-minute drill-down alone would not prove a global maximum; the separately reported full-week query is the basis for that claim.

The previous 2M/day figure may describe broader Searchia-backed discovery, internal calls/retries, other commerce routes, or a different interval/boundary. This report neither identifies its source nor declares those broader counts false. It also does not revise the separate approximately 2M-product catalog assumption.

## E02 — independently checked CSV

The supplied file was copied unchanged into [evidence](evidence/p0_search_traffic_2026-08-31_00-06_UTC.csv); the original in Downloads was not modified. Reproducible computed output is in [traffic_00-06_analysis.json](evidence/traffic_00-06_analysis.json).

| Check | Result |
|---|---|
| File | `p0_search_traffic_2026-08-31_00-06_UTC.csv` |
| Size / SHA-256 | 777,688 bytes / `e3a8fe8ba347d585f50ac08d2fc3f0f4e2cdd5ec750aa53bce0a3a5137c7d522` |
| Interval actually supplied | `[2026-08-31T00:00:00Z, 2026-08-31T06:00:00Z)` |
| Rows | 21,600 one-second rows, sorted, unique, nonnegative integer counts |
| Missing timestamps within supplied span | None |
| Coverage labels | All 21,600 say `complete`; this is a source assertion, not independent proof of logging completeness |
| Portion of requested week represented | 3.5714% of 604,800 seconds |
| Interval not supplied | `[2026-08-31T06:00:00Z, 2026-09-07T00:00:00Z)`: 583,200 seconds / 162 hours |
| Meaning of unsupplied interval | Missing from this export; **not evidence of a production telemetry outage or zero traffic** |
| Unclassified count | Zero in this export; does not prove that no other Searchia-backed routes exist |

### Six-hour one-second statistics

Quantiles use the nearest-rank empirical definition: sort the observed counts and select one-based rank `ceil(p × N)`. Include all supplied complete seconds, including observed zeros. These quantiles describe request counts in aligned one-second buckets. They are not subsecond instantaneous rates, concurrency, or latency.

| Metric | Product search | Suggestion | Combined |
|---|---:|---:|---:|
| Requests | 6,345 | 5,840 | 12,185 |
| Mean requests/second | 0.293750 | 0.270370 | 0.564120 |
| Zero-request seconds | 16,328 | 16,714 | 12,934 |
| P50 one-second count | 0 | 0 | 0 |
| P90 one-second count | 1 | 1 | 2 |
| P95 one-second count | 1 | 1 | 2 |
| P99 one-second count | 2 | 2 | 3 |
| P99.9 one-second count | 4 | 3 | 5 |
| Maximum one-second count | 7 | 5 | 8 |
| First UTC maximum second | 05:16:18 | 04:28:01 | 05:16:18 |

All times in this table are on 2026-08-31. Product and combined maxima each occur once. Suggestion's maximum occurs three times. No extrapolation from these six early hours to a daily or weekly rate is made. Its lower rate and 8-request maximum do not contradict the weekly aggregate or approximately 20-request reported maximum.

### Six-hour window peaks

Rolling windows advance by one second and include only full windows entirely within consecutive complete rows: `[start, start + window_length)`. These are one-second-resolution rolling windows, not arbitrary subsecond rolling windows. UTC-aligned windows are a separate calculation. The first maximum window is shown; all tie counts are retained in the JSON.

| Series | Window | Maximum requests | Average RPS inside peak window | First window start UTC |
|---|---|---:|---:|---|
| Product | Rolling 10 s | 22 | 2.200000 | 05:16:13 |
| Suggestion | Rolling 10 s | 20 | 2.000000 | 05:06:26 |
| Combined | Rolling 10 s | 30 | 3.000000 | 05:50:08 |
| Product | Rolling 60 s | 59 | 0.983333 | 05:56:08 |
| Suggestion | Rolling 60 s | 71 | 1.183333 | 05:11:33 |
| Combined | Rolling 60 s | 115 | 1.916667 | 05:55:50 |
| Combined | UTC-aligned 10 s | 30 | 3.000000 | 05:50:10 |
| Combined | UTC-aligned 60 s | 108 | 1.800000 | 05:50:00 |

There are 21,591 valid rolling 10-second windows and 21,541 rolling 60-second windows. The combined rolling 10-second maximum has three ties; the rolling 60-second maximum has two ties. The combined aligned-minute maximum occurs at both 05:50:00 and 05:56:00 UTC. Component maxima cannot be summed to recover combined peaks.

### Six-hour burst durations

For this check a burst is a consecutive run of complete one-second buckets with a combined request count **at least the stated threshold**, without bridging lower-count seconds. No smoothing or arbitrary gap merging is applied.

| Combined threshold | Seconds at/above threshold | Runs | Longest run |
|---|---:|---:|---:|
| ≥5 requests in a second | 50 | 50 | 1 second |
| ≥10, ≥15 or ≥20 | 0 | 0 | 0 seconds |
| ≥50, ≥100, ≥250 or ≥500 | 0 | 0 | 0 seconds |

These are local threshold exceedances, not a characterization of full-week campaign bursts. No full-week duration is inferred from a top-second list.

### Reproducibility and checks

The helper is measurement-only code with no network calls or production/search implementation. From the repository root, run it with the approved Python runtime or any compatible standard-library Python:

```text
python docs/p0/tools/analyze_traffic_csv.py docs/p0/evidence/p0_search_traffic_2026-08-31_00-06_UTC.csv --expected-start 2026-08-31T00:00:00Z --expected-end 2026-09-07T00:00:00Z
```

Verified the preserved CSV against the original byte-for-byte. Checked count arithmetic, timestamp continuity, nonnegative integer schema, nearest-rank quantiles, combined totals and maximum. Independently recalculated the combined 10/60-second rolling peaks by summing every full window directly; results match the streaming helper's 30 and 115 requests. No benchmark traffic was sent to production.

## E03 — supplied backend/Searchia source investigation

**Source:** the user-designated [Searchia.txt](evidence/Searchia.txt) investigation, dated 2026-09-09. Its findings cover `HIT.Hastim.Catalog`, `HIT.Hastim.GeneralData` and `HIT.Hastim.Gateway.QuickCommerce`. The original report was preserved unchanged: **44,803 bytes**, SHA-256 `626bb766b769008dd536196a3c2b7b159277ee62365109add23489c353124f11`. The Downloads original was not modified. Code references below are evidence reported by that investigation; this update does not claim an independent rescan of those repositories.

**CONFIRMED_FROM_CODE** means confirmed by the supplied source investigation. **RUNTIME_CONFIG_REQUIRED** means checked-in behavior depends on deployed configuration. **UNKNOWN** means the report does not establish the fact. None of these labels turns source structure into measured traffic.

| Finding | Recorded conclusion and evidence limit |
|---|---|
| Current online architecture | Client → QuickCommerce Gateway/BFF → GeneralData Web API → Searchia handler → GeneralData `ISearchiaService` → Searchia. The BFF does not directly call Searchia. Distributed provider selection can route to Searchia or other providers; the active production selection is unmeasured. [E03 §§1–3, 5–7] |
| Independent Catalog boundary | Catalog has its own `ISearchiaService` and admin product/matching/image callers. This is a second compatibility boundary, not a shared interface with GeneralData. [E03 §§2, 4–5, 14–15] |
| Required replacement scope | Online product search, store search, suggestions, recommendations, Catalog admin product matching and Catalog image matching, together with their required contracts. ProductWidget, CategoryWidget, VendorWidget, BrandWidget and HomePageView routes are outside Searchia traffic scope in the traced code. A class named HomePageViewService also contains search methods; classify by traced route, not the class name. [E03 §§5–6, 12, 16–17; user scope requirement] |
| Minimum practical backend changes | Prefer existing callers → existing service/handler contracts → compatibility adapters → new platform. Preserve routes/DTOs and hydration where practical. Searchia-named routes/provider switches and Catalog caller-built filter syntax are existing compatibility leaks to contain, not a reason for broad caller refactoring. One-element bulk arrays, headers, URL layout and serialization need not be reproduced by the new platform. [E03 §§14–15; user constraint] |
| Healthy request fan-out | One BFF SearchView v2/v3 request can issue up to three GeneralData requests and **four direct Searchia calls before retries**. Query gates, options, facet flags, provider selection and caches can reduce this. It is a path maximum, not an observed average or a multiplier for ingress totals. Other routes have distinct paths in the scope inventory. [E03 §§5, 7, 9–10] |
| Retry/failure behavior | The BFF → GeneralData typed client has three immediate retries, up to four attempts for eligible failures. No explicit retry/circuit breaker was found in the direct Searchia adapters. Effective timeouts, external client/proxy configuration and realized failure amplification remain unknown. Benchmark failure amplification separately; `4 × 4` is not normal traffic or an unconditional deployed upper bound. Missing cancellation propagation can leave work running after the caller times out. [E03 §§4.7, 9, 11] |
| Search-suppressing caches | GeneralData search Redis hits return final hydrated results and prevent product/store calls; suggestion Redis hits prevent suggestion calls. Recommendation Mongo entries fresh within one day prevent a recommendation call; missing product also prevents it. Production enablement, TTLs and hit ratios are unverified. The recommendation memory flush is write-behind, not proof of an equivalent request-suppressing cache. [E03 §10] |
| Insight relationship | **DATA_DEPENDENCY**: ProductViewEvent → GeneralData subscriber → Mongo UserProductView → scheduled aggregation → GeneralData Product view counters. No synchronous Insight dependency is established for online search. Whether these counters feed Searchia's `views` field used by MostVisited is **UNKNOWN**. Support equivalent asynchronous ranking data if that pipeline is confirmed. [E03 §§8, 12–13] |
| Background activity | No direct Searchia background caller was found in the three repositories. The recommendation-cache flush and product-view aggregation jobs each make zero Searchia calls. External indexing/export pipelines and callers remain unknown. [E03 §§6, 12, 20] |
| Previous 2M/day | The scan found no code-level source for this metric. Its status remains **UNVERIFIED / NOT SUPPORTED BY CURRENT EXPLICIT SEARCH INGRESS DATA**. No new request count, daily rate or sizing input is inferred from source. [E03 §19] |

Compatibility acceptance must cover ordered IDs/ranking and existing hydration; grouping; page/total semantics; category/brand/vendor/price/attribute facets; suggestion text/category IDs; recommendation ordering; required pinned state; actual JWT/guest token behavior; and caller-visible null/error distinctions. Catalog matching adds caller-built filter syntax and score conversion. These are fixture requirements, not a claim of bit-for-bit ranking parity or a working replacement adapter. Reported quirks require explicit decisions before copying or correcting them. [E03 §§4, 10–11, 14–15]

The planned lexical milestone can migrate an accepted subset during coexistence. Full Searchia retirement additionally requires store, recommendation and Catalog matching/image acceptance. Existing admin image matching cannot be silently deferred as optional future image enrichment. New platform API examples, including pagination/response caps, remain subject to adapter compatibility; the current recommendation request of up to 1,000 IDs must not be silently truncated to the draft search API's smaller cap. These are P0 contract gaps, not implementation decisions.

**Source inconsistency retained:** E03 §4.1 says Catalog regular `SearchProductAsync` has no route caller, while §§5/17 positively identify `POST /simple-products/search` with a handler/code trace. Include that route using the detailed positive evidence and the user's scope instruction; record the contradiction for correction. It does not establish whether the route is used in production.

## E04 — QuickCommerce seven-route minute export

**Follow-up:** E05 subsequently closes the exact-predicate/zero-route query gaps described in this historical receipt assessment. Its counts match E04 and no prefix-only suggestion traffic was observed. [E05 verification record](EXACT_ROUTE_VERIFICATION.md).

Received and recorded 2026-09-09. Sources: [minute CSV](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_PER_MINUTE.csv) and [investigator summary/query](evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_SUMMARY.md), copied byte-for-byte from the supplied files. The summary is measurement evidence; its recommendation to use the new totals does not override validation of its query definition.

| Artifact | SHA-256 |
|---|---|
| Minute CSV, 5,845,206 bytes | `6112de22a45f9e21beba57adefd01b0b4535d640a863c52b305110405f350975` |
| Investigator summary | `3c513be7fb229bf487d0f4935db14ca62ffe9434d2a5ec57968eaf476be75b12` |

The CSV has exactly **70,560 rows**, seven expected method/path pairs on `qcommercegw.tapsi.shop`, each with **10,080 unique consecutive aligned UTC minutes** for `[2026-08-31T00:00:00Z, 2026-09-07T00:00:00Z)`. Counts are nonnegative integers; all coverage labels are `observed`. No duplicate route/minute keys, missing grid positions, unexpected hosts/routes or out-of-window timestamps were found. The [computed JSON](evidence/quickcommerce_route_minutes_analysis.json) retains statistics and provenance. Reproduce with the read-only helper:

```text
python docs/p0/tools/analyze_route_minutes.py docs/p0/evidence/P0_QUICKCOMMERCE_ROUTE_TRAFFIC_PER_MINUTE.csv
```

### Observed counts, not certified complete production demand

| Method / route | Observed week total | Count / 7 calendar days | Maximum aligned minute | First maximum UTC |
|---|---:|---:|---:|---|
| GET `/View/SearchView` | 0 | 0 | 0 | No positive bucket |
| GET `/View/v2/SearchView` | 0 | 0 | 0 | No positive bucket |
| GET `/View/SearchView-Store` | 0 | 0 | 0 | No positive bucket |
| GET `/View/StoreView-Search` | 0 | 0 | 0 | No positive bucket |
| POST `/View/v2/StoreView-Search` | 0 | 0 | 0 | No positive bucket |
| POST `/View/v3/SearchView` | 490,548 | 70,078.29 | 173 | 2026-09-01T09:41:00Z |
| GET `/Product/Search/Suggestion` label; broad prefix extraction | 476,841 | 68,120.14 | 152 | 2026-09-05T15:01:00Z |
| Combined exported series | **967,389** | **138,198.43** | **285** | **2026-09-05T15:01:00Z** |

The combined observed rate over the full calendar window is **1.599519 requests/s**; the peak aligned minute averages **4.75 RPS**. These arithmetic denominators describe the export window, not a claim that all production requests were logged. The five zero series were populated from a separately reported zero route-total result, not seven independently observed minute histograms. Record **zero observed at this host/window**; do not declare routes unused globally, remove them from compatibility scope, or infer a logging outage from zero.

Recomputed nearest-rank minute percentiles include all exported zeros:

| Series | P50 | P90 | P95 | P99 | P99.9 |
|---|---:|---:|---:|---:|---:|
| SearchView v3 | 52 | 80 | 88 | 104 | 129 |
| Suggestion-labeled export | 49 | 82 | 91 | 109 | 127 |
| Combined | 103 | 159 | 175 | **207** | 243 |

E01 reported combined minute P99=206; E04 computes 207. E01's estimator/raw series are unavailable, so no cause is assigned to that difference. Do not silently replace the earlier result or attribute the percentile change to the method filter. Minute data cannot validate the approximately 20-request second, recover one-second or rolling-10-second distributions, or supply arbitrary rolling-60-second peaks.

### Extraction reconciliation and remaining audit gap

- The source names `nginxlogs-production-*`, `@timestamp`, `host.keyword`, `request_method.keyword` and `request_uri.keyword`. It reports `timed_out=false`, 260 successful / 0 failed / 182 skipped / 260 total shards. Those execution details are accepted from the summary; a raw response is not attached. Skipped shards are not added to total shards.
- Compared with E01, SearchView is **5 fewer**, suggestion **13 fewer**, combined **18 fewer**. The investigator attributes this to adding HTTP-method constraints to earlier path-only filters. Record that explanation as reported; the differing-method buckets are not supplied as independent proof. This small refinement does not alter capacity requirements.
- SearchView v3's supplied filter correctly distinguishes the bare path and `path?query`. Suggestion instead uses prefix `/Product/Search/Suggestion`, so it can also count longer paths such as `/Product/Search/SuggestionExtra`. That example illustrates query matching, not an observed route. Its exact-path total is unverified; no contamination is claimed without a result. Elasticsearch documents that a prefix query matches terms beginning with the supplied characters. [Prefix query reference](https://www.elastic.co/docs/reference/query-languages/query-dsl/query-dsl-prefix-query).
- The query included in the summary extracts **only the two controls**. The separately reported query establishing zero for the five added routes is missing. Preserve their zero results as reported and as represented in the CSV; obtain reproducible predicates/result before closing exact-route measurement.
- The provided query has no status exclusion. Status-family counts, duplicate/re-ingestion handling, sampling and whether `@timestamp` represents request arrival or log completion remain unspecified. A continuous zero-filled histogram and successful shards establish neither complete log production/shipping/retention nor complete capture of long/missing `request_uri.keyword` values. No completeness claim is added here.

The new coverage label **`observed` is accepted as a useful distinction**: numeric zero means no matching indexed documents were reported by the query, not a certified absence of requests. Keep this export unchanged; do not replace those observations with manufactured complete-coverage assertions. Direct GeneralData/Catalog ingress, provider/cache distribution and actual Searchia attempts remain outside this export.

**Decision:** record Task 03 results with a narrow predicate/provenance follow-up, Task 03a. E04 refines observed ingress evidence but does not yet certify an exact-route replacement baseline. Keep both E01 and E04 definitions visible, preserve E03 scope and minimum-change adapters, retain ≥50-QPS per-pod qualification/scaling/campaign preparation, and keep 2M/day unsupported and hardware procurement unapproved.

## Measurements still unavailable

Full-week one-second percentiles, independently verified global maximum second, rolling 10/60-second peaks and burst durations await the complete series or equivalent reproducible results. E04 now supplies a full-week minute grid, index/field names and the two-control extraction query, with the predicate/provenance limits above. Actual missing telemetry intervals, sampling, arrival-versus-completion timestamp semantics and deduplication remain undocumented. E03 establishes source-level fan-out and one retry policy, but their realized production distributions remain unmeasured.

Concurrency, page-one/pagination mix, filters, sort/page-size/query-length distributions, cacheability/cache hits, Searchia latency/errors/resources, catalog shape, update rates, source freshness and behavioral joins are not present in this file. None are imputed from QPS. No assumptions about holiday or campaign representativeness are made.

E03 additionally leaves deployed provider selection, SearchOption/facet distribution, runtime cache settings/effectiveness, effective timeout/client configuration, direct GeneralData/Catalog traffic, deployed route prefixes and Insight-to-search export unverified. Public ingress, GeneralData ingress and adapter egress are separate observation boundaries. Do not sum overlapping hops or estimate backend QPS by multiplying ingress by the maximum fan-out.

## E05 — Exact-route verification complete

The [verification record](EXACT_ROUTE_VERIFICATION.md) and normalized [response](evidence/quickcommerce_exact_routes_response.json) record the user's Task 03a result. SearchView v3 490,548 + suggestion 476,841 = 967,389; all five additional routes and the prefix-only diagnostic are zero. All route totals reconcile to E04. The response reports `took=1658`, `timed_out=false`, 252 successful/total shards, 174 skipped and zero failed. The execution timestamp is not supplied. Changed shard totals versus E04 do not establish retention loss or completeness; both responses report 78 non-skipped shards.

Task 03a closes the two observed-log query gaps. Retain E04's minute CSV and computed distributions without re-export; E05 is totals-only and does not independently check every minute. Preserve the observed-coverage qualification, historical E01 distinction, full replacement scope, both adapter boundaries, capacity bands and procurement deferral.

## E06 — Product-search contract evidence

The supplied [Task 05 pack](evidence/P0_TASK05_GENERALDATA_PRODUCT_SEARCH_COMPATIBILITY.md) is archived unchanged; SHA-256 `f2cd8135deb4d4502b1c99683a8ec1cf083d5479c26b9cb339a8eee48ec61c74`. The [assessment](GENERALDATA_PRODUCT_CONTRACT.md) accepts it for adapter design. Reported ZIP types are commit-unverified and were not independently checked against that ZIP here. Four source-derived outlines are not actual tested fixtures. Grouped totals, exact current types and public empty-response behavior remain targeted integration/qualification checks, not new logging tasks.

## R04 — Source-agnostic SaaS boundary

Task 06 is [FROZEN FOR DESIGN for the Tapsi source-side connector](CATALOG_UPDATE_CONTRACT.md), not the canonical Core model. The user's correction supplies the source-specific mapping/cardinality boundary; this record does not claim an independently inspected SQL/event evidence pack. [Eight architecture conflicts](SAAS_BOUNDARY_REVIEW.md) were revised: public API-only customer ingestion, external bootstrap/connectors, optional groups/multiple offers, no-version modes and multi-tenant foundations. Core remains independent of customer DB/bus/schema.

The [canonical ingestion contract](CANONICAL_INGESTION_CONTRACT.md) and portability acceptance matrix are now separate platform design records. No next P0 task or P1 implementation is started as part of this correction. Traffic, minimal caller changes and qualification targets remain unchanged.
