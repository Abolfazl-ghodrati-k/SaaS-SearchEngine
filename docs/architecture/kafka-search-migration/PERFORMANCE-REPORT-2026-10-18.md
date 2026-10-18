# Latest-image performance report — 18 October 2026

The latest application image was actually benchmarked. All **5,740/5,740 operations** in the nine clean runs returned the expected results, but only **4/9 runs** passed every latency gate. All three 15-user runs failed. Correct answers and acceptable latency are separate results.

Image: `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`. Application source was checked against the built/tested image's [SHA256 manifest](evidence/T03/image81/source-manifest.json) before each benchmark workflow. The user explicitly approved schema 0081; [migration and unchanged-inventory checks passed](evidence/T03/retained81/result.json). No retention collection or normal serving cutover was performed.

## 1. Concurrent users and dataset

Tested **1, 5 and 15 concurrent users total across three tenants**. Each run had a 120-second load window, followed by completion of in-flight operations. Users waited one second after each complete operation. The same frozen workload, targets and API/PG/OpenSearch resource limits were used throughout the clean matrix.

The retained synthetic catalogs are reproducible Persian digital-goods, fashion and home-goods data, including mixed Persian/Arabic characters, digits, titles, categories and cross-tenant repeated identifiers. They are not a production traffic trace.

|Products per tenant|Tenants|Total active products|Category-filter matches per tenant|
|---:|---:|---:|---:|
|500|3|1,500|100|
|5,000|3|15,000|1,000|
|50,000|3|150,000|10,000|

Five query cases: exact identifier lookup (one match), category filtering, broad search, source/category facets and two-page pagination. A page returns 20 products; pagination returns 40. Broad queries and exact facet totals cover the full matching catalog, but these runs do not traverse every result page. Canonical/materialized expected values were prepared before timing. Every response was checked for membership, titles, order, exact totals, facets, generation provenance and cursor consistency. Operations include actual authenticated cursor release when needed.

### Clean results, diagnostics off

All rows had 100% observed operation success/correctness. Latencies below are **complete-operation milliseconds**, excluding think time.

|Products/tenant|Users total|Operations|Median ms|p95 ms|p99 ms|Successful ops/s|Full gate|
|---:|---:|---:|---:|---:|---:|---:|---|
|500|1|106|116.6|227.4|239.1|0.88|PASS|
|500|5|517|143.8|260.5|313.4|4.27|PASS|
|500|15|1,315|254.1|779.1|1055.6|10.87|FAIL|
|5,000|1|104|115.9|218.5|227.5|0.86|FAIL|
|5,000|5|521|118.0|257.2|327.7|4.31|PASS|
|5,000|15|1,269|314.8|837.0|1180.8|10.48|FAIL|
|50,000|1|105|120.6|259.8|275.0|0.87|PASS|
|50,000|5|505|154.1|291.6|473.3|4.17|FAIL|
|50,000|15|1,298|276.8|783.1|1095.3|10.71|FAIL|

The unchanged gate requires p95 < 400 ms, p99 < 800 ms and success ≥99%, both overall and separately for every tenant and query case. Two failures are hidden by acceptable aggregate percentiles:

- 5,000 products/one user: a pagination operation took 2,988 ms. Its first page took 1,740 ms, continuation 1,212 ms and release 35 ms. The pagination and affected tenant p99 fail.
- 50,000 products/five users: a pagination operation took 2,609 ms; two other operations took about 2,100 ms. Pagination and two tenant p99 values fail. Server logs confirm a simultaneous 2.1–2.4 s burst, rather than client-only delay.

Five users passed at 500 and 5,000 products. It did not consistently pass at 50,000. Fifteen users failed at every dataset size, with 10.48–10.87 observed operations/second. **Maximum acceptable concurrency is not established.** The one-second think time constrains throughput; these are not maximum-throughput or 50 ops/s saturation results. Short runs, especially the one-user rows with only 20–22 observations per query case, provide limited tail precision.

## 2. What takes how long

Dataset size has a modest effect on typical latency: one-user medians are 116.6/115.9/120.6 ms at 500/5,000/50,000 products. Concurrency is the stronger observed constraint: fifteen-user p95 reaches 779–837 ms across all sizes. The indexed path avoids canonical whole-match candidate verification, product reconstruction and canonical facet queries; the remaining authenticated control path still performs database round trips.

A separate diagnostic at 5,000 products/tenant and 15 users recorded 1,201 correct operations and 1,400 search HTTP requests. The diagnostic adds observer/timing overhead and recorded operation p95=1,104 ms; its timings explain behavior and do not replace the clean matrix.

|Search-request phase|Median ms|p95 ms|p99 ms|
|---|---:|---:|---:|
|Whole search HTTP request|288.7|768.0|975.2|
|SQL execution round trips|137.4|340.0|436.5|
|Database connection checkout|17.2|231.1|403.8|
|Waiting for a pool slot, subset of checkout|0.0|229.5|403.7|
|OpenSearch calls|45.7|131.1|199.9|
|DBAPI commit, two commits/request|14.7|42.4|72.4|
|DBAPI rollback|0.2|0.3|0.3|

These are per-search HTTP-request timings, not the full multi-page/release operation. Percentiles are independently calculated and some spans nest, so the columns must not be added. SQL timing measures application-observed cursor round trips, including network/driver/runtime delays; it is not PostgreSQL CPU time or proof of a slow query plan.

The five-connection pool had up to nine waiting requests. One 1,365 ms search request (`cee34530-ba05-4a0c-8fc9-3b2d0990a3d2`) recorded 743 ms SQL round trips, 338 ms connection checkout, 147 ms OpenSearch and 48 ms commit. This directly shows substantial control-path and connection-delay costs. At the separate 500-product/one-user diagnostic, median SQL/OpenSearch/commit were 24.8/23.1/6.5 ms and there were zero pool waiters.

PostgreSQL samples frequently showed backends waiting for the application between statements, with some advisory/transaction lock and WAL waits. Diagnostic resource sampling, including preparation, recorded API CPU p95≈143% of one core against a 150% ceiling; PostgreSQL≈31% against 125%, and OpenSearch≈39% against 200%. This supports investigating API/control-path work and scheduling. It does not prove a single root cause. The new diagnostic did not reproduce the exact earlier multi-second completion stall: commit max was 229 ms, while earlier wider completion spans reached seconds. The clean 2–3 s stalls therefore remain unresolved. Checkpoint log times do not align with the cited clean-run burst.

Fixed limits: API 1.5 CPU/768 MiB, initially one process with pool 5/no overflow; PostgreSQL 1.25 CPU/1 GiB; OpenSearch 2 CPU/3 GiB with 1 GiB heap; Kafka 1 CPU/1.5 GiB. Load driver 0.5 CPU/512 MiB. Only diagnostics add a 0.125 CPU/128 MiB observer and host resource sampler. Pipeline workers were stopped; host Docker allocation is 8 CPU/~23.5 GiB RAM. Clean-run resource snapshots are not a full peak-utilization series.

## 3. Solution and measured configuration trial

I tested two API processes under the **same 1.5 CPU/768 MiB limits**, using the exact same image and 5,000-product/15-user workload with diagnostics off. Each process retains a five-connection pool: the combined API connection limit therefore rises from 5 to 10. This changes both process parallelism and total connections; it cannot isolate their individual effects.

|Configuration|Operations|Success|Median ms|p95 ms|p99 ms|Ops/s|Full gate|
|---|---:|---:|---:|---:|---:|---:|---|
|One API process, pool 5|1269|100%|314.8|837.0|1180.8|10.48|FAIL|
|Two API processes, combined pool 10|1454|100.00%|138.5|514.7|802.4|12.00|FAIL|

This trial still fails the frozen tenant/cohort latency gates. It is not a qualified fix. The measured configuration change alone does not solve the problem.

The engineering priority is to reduce the work and occupancy of the control path: combine metadata reads into fewer round trips and evaluate caching immutable compiled artifacts by verified binding/digest. Live authorization, source admission, suppression and generation fences must still run on every request. These are proposed source changes, not implemented or benchmark-proven fixes in this report. Increasing connections alone needs controlled validation because it can shift contention into PostgreSQL.

Keep request-correlated commit/wait/checkout timings for the intermittent stall, and capture CPU throttling and server waits when it recurs. PostgreSQL durability stays unchanged. After a source/configuration fix, rebuild and test its exact image, then repeat the complete matrix and longer runs before qualifying concurrency.

Remaining performance coverage: users 10/30/50, sustained/open-loop throughput, noisy tenants, concurrent ingestion/search, healthy mutation-freshness percentiles, full result traversal and broader sorting/filtering. S3 price/stock validity renewal is still pending; this metadata-only workload does not qualify price/stock filters. Existing baseline canonical/engine comparisons pass at all three sizes, but do not establish freshness under writes. Latest-image focused regression 55 PASS/3 broker opt-in skips is recorded separately; final full-source regression remains due.

### Evidence

- [Nine-run clean matrix and per-run summaries](evidence/T14/latest81-matrix/result.json); adjacent JSON files contain individual operations/HTTP request IDs and API logs.
- [One-user diagnostic analysis](evidence/T14/latest81-analysis.json).
- [Fifteen-user diagnostic analysis](evidence/T14/latest81-diagnostic-n5000-u15-analysis.json); adjacent directory contains raw phases, PostgreSQL samples and resource series.
- [Two-process configuration trial](evidence/T14/latest81-trial-w2-n5000-u15/result.json).
- [Earlier report, preserved before these latest-image benchmarks](PERFORMANCE-REPORT-2026-10-18-before-latest-benchmark.md).

Normal indexed cutover remains disabled. The API and diagnostic/load containers are stopped after the experiments; retained PostgreSQL/OpenSearch/Kafka remain available. Overall performance acceptance remains failed until the full frozen gates pass.
