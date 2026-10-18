# Performance report — 18 October 2026

## Assessment

The indexed search path substantially reduces typical latency, but performance acceptance currently fails even at the smallest dataset and one concurrent user. The latest clean pair reports a119.16ms median versus661.59ms for the verified path:5.55× faster, an82.0% reduction. Its p95 improves40.4%, but its p99 is70.3% worse than the paired verified result because occasional requests stall for seconds.

Correctness and recovery work has advanced further than performance qualification. Passing Docker tests demonstrate the tested behavior; they do not establish latency, sustained throughput or mutation-freshness acceptance. The newest rebuilt image has not been benchmarked. No production-readiness claim is supported yet.

## Latest equivalent paired measurement

Source: `evidence/T14/s1-pair2/result.json`, with individual operation/HTTP samples in the adjacent `indexed-result.json` and `verified-result.json`.

| Measure | Verified serving | Indexed serving | Required indexed gate |
|---|---:|---:|---:|
| Complete operations |39|50|Larger representative workload still needed|
| Successful operations |100%|100%|≥99%|
| Operation median |661.59ms|119.16ms|Diagnostic, no frozen median gate|
| Operation p95 |1082.63ms|644.84ms|<400ms: FAIL|
| Operation p99 |1243.39ms|2117.37ms|<800ms: FAIL|
| Completed operations/second |0.6391|0.8233|Capacity not established by this run|

The indexed p95 is1.61× the400ms threshold and its p99 is2.65× the800ms threshold. Both paths fail the latency limits in this comparison. Indexed execution is not consistently faster: its broad cohort improves substantially, while its moderate cohort includes the worst latest outlier.

Conditions: three tenants with500 active products each; one concurrent user in total, rotating among tenants;60-second schedule; five fixed cases; one-second think time between complete operations. Operation latency excludes think time and includes one or two search pages plus actual authenticated cursor release when required. Pipeline workers were stopped. No other client transaction was open before timing, no regression services ran concurrently, and diagnostics were disabled.

This is a short read-path diagnostic. It is not a sustained-capacity test or an ingestion/search coexistence test. The observed0.8233 operations/second is constrained by the deliberate one-second think time; it is not evidence that the service's maximum capacity is0.8233 operations/second, and it does not demonstrate50 operations/second.

Sample counts are small:50 indexed operations,10 per cohort and16–17 per tenant. The harness uses nearest-rank percentiles. Its indexed p99 and cohort p95/p99 therefore select the worst observed sample. These results establish observed failures, not stable population-tail estimates or a statistically established99% success rate.

## Cohort and tenant results

| Complete-operation cohort | Verified p95 | Indexed p95 | Indexed p99 | Indexed result |
|---|---:|---:|---:|---|
| Identifier |277.67ms|503.59ms|503.59ms|p95 fails|
| Moderate match set |361.60ms|2117.37ms|2117.37ms|p95 and p99 fail|
| Broad match set |793.73ms|122.04ms|122.04ms|Observed sample passes|
| Facets |826.01ms|644.84ms|644.84ms|p95 fails|
| Two-page pagination |1243.39ms|927.90ms|927.90ms|p95 and p99 fail|

All latest cohort operations passed their expected correctness assertions. The broad improvement is encouraging, but one10-operation cohort is insufficient to qualify broad-search scale or consistency under concurrent mutations.

Indexed per-tenant operation p95/p99: pars644.84ms, aria2117.37ms, khaneh234.75ms. All observed operations succeeded; two tenants fail the p95 gate. Good aggregate medians cannot substitute for per-tenant and per-cohort acceptance.

HTTP-only percentiles also require care. Across all indexed HTTP requests, p95=141.57ms and p99=524.26ms, but that pool includes many inexpensive release calls. First-search HTTP p95=503.44ms and p99=2102.23ms. Pagination continuation p95=500.38ms, and release p95=58.43ms. The full operation remains the acceptance unit.

Concrete latest outliers:

- Moderate operation2117.37ms: first search2102.23ms, then release about14.9ms.
- Pagination927.90ms: first page336.13ms, second page500.38ms, release90.68ms.
- Facets644.84ms: search524.26ms, release120.34ms.

## Where the time is going

A recorded instrumented request from `evidence/T14/s1-phases2/api-phases.log` is the clearest diagnostic:

| Recorded interval | Time |
|---|---:|
| Whole server request |3056.16ms|
| SQL execution,20 statements |54.80ms|
| OpenSearch calls |91.65ms|
| Authenticated transaction bodies |64.84ms|
| Transaction completion and pool return |2872.17ms|
| Database connection occupancy |2946.74ms|
| Requests waiting for a pool slot |0|

These measurements include nested spans and must not be added as independent buckets. They show that most of this request's elapsed time occurs after transaction bodies, while completing the transactions and returning connections. They do not establish that PostgreSQL COMMIT itself took2872ms. That wider interval can include driver/server waits, connection/pool work and runtime scheduling.

This request had two authenticated transactions. It recorded zero canonical candidate verification, product reconstruction, canonical facet queries and full-match cursor reconstruction. Focused live tests also verify no API database connection remains checked out during engine I/O.

An earlier four-transaction slow request had3127.37ms total duration,45.24ms SQL,76.56ms engine time and3032.24ms database occupancy. Cutting transaction count reduced normal overhead, but did not eliminate the intermittent completion stalls.

Three separate200-commit scratch-counter probes observed commit p99 values6.47ms,10.20ms and9.55ms, with ordinary durability unchanged. They did not reproduce the multi-second API completion stalls. This does not rule out a server or storage contribution in the actual API workload; it means a general claim that disk or PostgreSQL commits are always slow is unsupported.

The exact cause remains unresolved. Payload-free DBAPI commit, rollback and wait timers have now been implemented and functionally tested in the newest image. A new controlled performance run has not yet used them. The next useful measurement correlates those timers, transaction-finish timing and PostgreSQL wait observations for the same slow request.

## What changed and what it achieved

The indexed path serves a selected OpenSearch snapshot directly. Product-proof SQL, whole-match canonical reconstruction and canonical facet recalculation are absent from the instrumented indexed search path. Initial and final authoritative authorization/generation checks remain.

Successful normal indexed searches now use two authenticated control transactions rather than four. Admission acquisition occurs after the initial control reads, immediately before commit; successful finalization releases admission in the final control transaction. Failure and lost-commit-response paths retain authenticated cleanup.

Facet execution batches up to four independent aggregations per engine request while retaining individual continuation, exact nested counts and error/size bounds. These changes preserve correctness and reduce repeated work. They are implemented and focused-tested, but the latest clean pair still fails tail-latency acceptance.

Measured indexed runs, retained without selecting only the best result:

| Run | p50 | p95 | p99 | Overall acceptance |
|---|---:|---:|---:|---|
| First clean pair |171.81ms|721.89ms|9197.61ms|FAIL|
| First instrumented repeat |154.70ms|521.63ms|5244.64ms|FAIL|
| Two-transaction instrumented repeat |133.91ms|566.53ms|3093.22ms|FAIL|
| Repeat with additional wait observer |130.44ms|356.09ms|521.01ms|FAIL per cohort/tenant|
| Latest clean pair, late admission and batched facets |119.16ms|644.84ms|2117.37ms|FAIL|

The observer repeat meets the aggregate400/800ms thresholds, but its broad cohort p95=521.01ms, pagination p95=466.71ms and one tenant p95=521.01ms still fail. It used an additional diagnostic observer and a different preceding source version, so it cannot replace the latest clean result. All these indexed runs report100% observed correctness/success.

The first pair paused an old audit process which retained a PostgreSQL snapshot. That limits attribution from that run. The later clean pair explicitly required zero other client transactions and still shows long-tail failures; the original paused audit cannot explain all failures.

## Dataset correctness, scale and freshness

| Dataset, per tenant | Independent baseline comparison | Indexed load qualification |
|---|---|---|
|500 products, three tenants|PASS for all three|Only one-user diagnostics; latency FAIL|
|5000 products, three tenants|PASS for all three|Not measured|
|50,000 products, three tenants|PASS for all three|Not measured|

Baseline comparison reconstructs fresh canonical products and dependencies and compares every owned engine document, identity, version, content hash, tombstone and boundary. It proves the observed snapshot matches the canonical baseline. It does not measure request speed or establish convergence during concurrent mutations.

Users5/10/15/30/50,50 operations/second, mixed ingestion/search, noisy tenants, complete large-result traversal, and the full sorting/weighting/resource matrix remain unqualified. There is no new measured evidence that the indexed path has solved the historical5000-product/15-user collapse. Historical verified-path figures in the original request remain references, not current indexed results.

Healthy ordinary-mutation freshness targets are p95≤120s and p99≤180s. Representative healthy-load percentiles have not been established. A real broker-outage probe accepted durable writes and recovered one product to search visibility in51.05s, including the outage/restart. One failure-injection sample cannot establish healthy p95/p99 or indexing capacity.

S1/S2 offer/inventory validity windows require no renewal. Original S3 windows are expired. Preparation stopped on a fixture-association assumption; live read-only diagnosis confirms PRD-NEW is an active product without an offer/inventory in every tenant. Each still has50,000 active products. Renewal must preserve that declared absence, all prices/stock states and frozen query expectations. No renewal has been applied. Price/stock qualification must wait for correct supported renewal and fresh convergence.

## Resources and capacity limits

| Component | CPU ceiling | Memory ceiling |
|---|---:|---:|
| PostgreSQL |1.25|1GiB|
| OpenSearch |2|3GiB,1GiB heap|
| API |1.5|768MiB|
| Kafka |1|1536MiB,512MiB heap|
| Publisher/consumer/indexer/reconciler/snapshot workers, combined |1.75|1.75GiB|
| Complete deployment, combined |7.5|8GiB|
| Load driver, additional |0.5|512MiB|

Docker's recorded host allocation is8 CPUs and about23.5GiB RAM. API qualification uses one server process, a five-connection database pool and no overflow. These ceilings are the declared experiment, not proof of achieved capacity.

The timed read-path runs stopped the pipeline workers. Therefore the same API/PG/OpenSearch/Kafka ceilings do not demonstrate that the complete deployment meets the goals within the total allocation. Earlier partial resource sampling includes startup, unequal phase sample counts and a paused audit; it is unsuitable for a strong CPU-per-operation, memory-per-operation, cost-efficiency or bottleneck claim. The latest clean pair lacks a comparable full resource series. No hardware increase or resource-limit relaxation has been justified by these measurements.

## Current image and priorities

Latest timed image: `sha256:a935cefd49cf5e7f3b538da20ce2d71f72901b9b6d69536e04022b4261e367c0`, retained schema0080.

Newest built/tested image: `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`, source schema0081. Broad retention/lifecycle checks146 PASS, isolated real-broker follow-up21 PASS and rebuilt-image checks55 PASS; these suites overlap. Its added retention protection and diagnostic timers are not a new measured speed improvement. Retained schema remains0080, and its0081 upgrade awaits explicit approval. Normal indexed cutover is disabled. Latest complete regression predates these changes; subsequent focused passes do not replace it.

The pending retained migration does not explain the already observed latency failures. Those failures were measured against the compatible0080 environment.

The next performance work should be:

1. Make the tested image compatible with the retained environment through the separately approved metadata upgrade; keep serving cutover disabled.
2. Run a longer isolated S1 workload with request-correlated DBAPI completion and PostgreSQL wait diagnostics. Establish the driver/server/pool/runtime contribution to the multi-second stalls before prescribing a fix.
3. Fix the demonstrated cause, preserve authorization and durability, then repeat clean equivalent before/after workloads with enough samples for meaningful tail estimates and complete resource recording.
4. Progress to5000 and50,000 products and users1/5/10/15/30/50. Require per-tenant and per-cohort400/800ms/99% acceptance, then mixed ingestion, noisy-neighbor and50ops/s profiles.
5. Establish healthy mutation-freshness percentiles, sustained indexing capacity, cleanup/fairness capacity and the remaining failure/security/full-regression gates before cutover.

Performance work is unfinished. The supported conclusion is improved typical read latency, correct tested snapshots and recovery behavior, with unresolved tail stalls and unmeasured scale/capacity.
