# Task 09 — Executable Search Qualification and Capacity Benchmark

Recorded 2026-09-13. **Overall verdict: CONDITIONAL PASS.** Task 08 product-index correctness and the measured lexical profiles pass on the declared local setup. This does not approve production sizing, complete Searchia replacement, multi-pod scaling or P1.

Task 05–08 remained frozen. Execution exposed two harness defects—wrong Tapsi currency parameters in I19 and non-idempotent test-index cleanup—which were fixed in Task 09. Neither contradicted a frozen contract.

## Reproduction and raw evidence

- [Harness, commands and configuration](../../qualification/task09/README.md)
- [Correctness and dataset run](../../qualification/task09/results/20260912T211200Z/correctness-summary.json)
- [Clean performance run](../../qualification/task09/results/20260913T011500Z/benchmark-summary.json)
- [Synthetic dataset parameters](../../qualification/task09/results/20260912T211200Z/dataset-metadata.json)
- [Captured machine environment](../../qualification/task09/results/20260913T011500Z/environment.json)
- [Evidence hash manifest](../../qualification/task09/results/MANIFEST.json)

An intervening clean-cluster run was invalidated by an approximately one-hour host/task interruption. Its 100-QPS phase spanned the interruption and accumulated connection failures. It is retained in `20260912T211200Z/benchmark-partial.json`, excluded from conclusions, and caused the harness to persist every subsequent phase. A prior complete run in that directory had unassigned replicas on correctness-only indices and is also excluded. Those indices are now removed before load qualification.

## Executed environment and dataset

| Dimension | Setting |
|---|---|
| Host | Windows 10 Pro report, build 26200; Intel Core i7-12700K, 12 cores/20 logical processors, 34,088,599,552 bytes RAM |
| Runtime | WSL2 Ubuntu 24.04, Linux 6.6.87.2; 16,633,729,024 bytes visible RAM, 4 GiB swap, `vm.max_map_count=1048576` |
| Engine | OpenSearch 3.8.0 tar distribution, build `e5a3c5691be87af6c12dbe3e158c59c04ee72973`; bundled JDK 25.0.4 |
| Search topology | One node, one primary performance shard, zero replicas, 4 GiB fixed heap; performance index green |
| API | One Node.js 24.14.0 process using built-in HTTP/fetch on loopback; no TLS, auth, proxy, hydration DB, Redis or container resource limit |
| Dataset | Seed `20260912`; 100,000 items, 144,314 offers, 112,522 in-stock offers, 25,000 grouped items, two attributes/item, 200 brands, 500 sellers, eight categories and 20 service areas |
| Offer distribution | 2,932 items with zero offers; 65,102 with one; 20,091 with two; 8,933 with three; 2,479 with four; 463 with five |
| Index footprint/build | 444,314 Lucene documents including nested objects; 92,578,652 bytes; three segments; 12.512-second build, 7,992 root items/s, bulk size 500 |

The deterministic catalog exercises nested and grouped shapes. Its size, query skew, text length, offers and updates are not proven statistically equivalent to production. One unconstrained local process is not equivalent to a fixed-resource Kubernetes pod.

## Correctness result — PASS

All 25 Task 08 cases passed against real OpenSearch 3.8.0: strict mapping, both customer shapes, item/group totals, nested facets, grouping, offset and PIT pagination, expiry, lifecycle/tombstones, external-version rejection and generation replay safety.

The hard same-offer gate passed:

- Red offer: USD 10.00 and out of stock.
- Blue offer: USD 12.00 and stock 5.
- `available=true AND price<=USD 11.00` did not match the multi-offer item.
- At USD 13.00 it matched blue and sorted at 1200, never red's 1000.
- Eligible seller facet counts were red 0, blue 1 and green 1 distinct item; qualifying bounds were 1100–1200.

The compiler uses the same offer predicate for root eligibility, filtered nested sorting and offer-facet scope. A correlation failure exits nonzero and prevents load execution. Some cases combine OpenSearch behavior with executable spike-side policy validation: for example, OpenSearch demonstrates nesting/versioning while the harness enforces the safe-integer admission ceiling. This is not a claim that an unbuilt production API already implements that validation.

## Clean capacity result

Load was open-loop for 30 seconds per phase, except the 15-second cache-cleared proxy. Latency includes the disposable API and OpenSearch. The existing objectives are P95 <400 ms and P99 <800 ms.

| Profile | Achieved QPS | P50 ms | P95 ms | P99 ms | Errors | Launches >1 interval late |
|---|---:|---:|---:|---:|---:|---:|
| Mixed cache-cleared, offered 50 | 50.00 | 12.14 | 25.55 | 32.91 | 0 | 0.0% |
| Mixed warmed, offered 50 | 50.00 | 12.22 | 24.48 | 31.37 | 0 | 0.0% |
| Mixed warmed, offered 100 | 99.96 | 12.22 | 25.22 | 31.87 | 0 | 10.2% |
| Mixed warmed, offered 250 | 249.87 | 10.88 | 21.52 | 29.64 | 0 | 16.4% |
| Mixed warmed, offered 500 | 499.75 | 10.06 | 19.15 | 21.15 | 0 | 19.4% |
| Lexical relevance, offered 50 | 50.00 | 14.17 | 25.83 | 30.48 | 0 | 0.1% |
| Nested offer filter, offered 50 | 50.01 | 12.21 | 21.06 | 26.79 | 0 | 0.0% |
| Same-offer price sort, offered 50 | 50.00 | 8.11 | 16.45 | 23.52 | 0 | 0.0% |
| Faceted lexical, offered 50 | 50.01 | 9.38 | 18.18 | 24.16 | 0 | 0.0% |
| Grouped lexical, offered 50 | 50.00 | 18.04 | 29.69 | 33.46 | 0 | 0.0% |

Lower high-rate latency reflects a warmed local working set and concurrent cache reuse, not an expectation that production latency improves with load. The client achieved the average requested rates, but 307/3,000, 1,232/7,500 and 2,911/15,000 launches at 100/250/500 QPS were more than one target interval late. Arrival timing was therefore increasingly bursty.

## Resource and saturation evidence

| Signal | Observation |
|---|---|
| OpenSearch CPU | Maximum sampled OS endpoint 21% and process endpoint 20% during mixed 500 QPS; these are point samples, not integrated core-seconds |
| JVM | 4,096 MiB heap; maximum sampled use 2,645 MiB overall and 2,401 MiB at mixed 500; maximum phase young-GC delta 77 ms; zero old-GC delta |
| Search thread pool | Zero rejections; maximum active 5; maximum queue 1 overall and 0 in 100/250/500-QPS phases |
| Shards | Performance index stayed green: one started primary, no replicas, relocation, initialization or unassigned shard |
| OpenSearch process memory | Post-run RSS 5,441,260 KiB (5.19 GiB), virtual 16,828,488 KiB, zero swap, 204 threads; point-in-time, not a peak bound |
| API CPU | About 10.0%, 13.2%, 16.9%, 36.4% and 68.5% of one CPU-equivalent over cache-cleared/50/100/250/500 mixed phases |
| API memory/concurrency | Maximum sampled RSS 185 MiB and eight in-flight requests at mixed 500 QPS |
| Connections/network | Maximum sampled OpenSearch HTTP connections 38; at most 11 new connections per phase, showing keep-alive reuse. Traffic was loopback/WSL and does not qualify a real network. |

Before, one-second in-phase and after snapshots include JVM/GC, CPU, search pool, HTTP/transport, filesystem, index search/segments/store and API counters. The built-in API pool does not expose lease/wait metrics; in-flight requests, connections, errors and latency are proxies. Production qualification requires explicit pool wait/saturation telemetry.

## Verdict and remaining gates

**Task 08 executable correctness: PASS.** **Measured product-search profiles: PASS for this local spike.** Each profile sustained approximately 50 QPS with zero errors and stayed well inside latency objectives; mixed 100/250/500 QPS also passed. The optional 1,000-QPS test was not run.

**Overall Task 09: CONDITIONAL PASS**, because:

1. Suggestion/autocomplete, store search, recommendation, and Catalog text/detail/image matching lack their own executable contract and ≥50-QPS result.
2. The catalog is synthetic and contains only 100,000 root items; production scale and distributions remain unknown.
3. One unbounded API process, one OpenSearch node/shard and zero replicas do not qualify pod limits, high availability, multi-node behavior or the proposed three-node topology. No linear scaling is assumed.
4. High-rate generator launch timing needs an independent calibrated rerun.
5. Cache-cleared testing did not clear the OS page cache or restart JVM/node; true cold-start/recovery remains.
6. Concurrent updates/rebuild, replica recovery, shard relocation, network faults/latency, pool-wait instrumentation and long soak remain unexecuted.
7. Task 05 grouped-total/facet/deep-page and some sort-input semantics still need accepted compatibility fixtures before migration qualification.

No three-node sizing is declared sufficient. No P1 production implementation was started.
