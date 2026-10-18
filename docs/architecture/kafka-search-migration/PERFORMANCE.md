# Performance evidence

Current consolidated assessment: [18 October2026 full performance report](PERFORMANCE-REPORT-2026-10-18.md). The latest image c11c3d5 has now been benchmarked: nine clean runs at1/5/15 users and500/5,000/50,000 products per tenant;5,740/5,740 correct operations,4/9 full-gate passes. All15-user rows fail. The separate two-process trial improves latency but still fails. See the report for timings, diagnosis and proposed fixes.

## Frozen gates

Operation p95 <400ms; p99 <800ms; expected-operation success >=99%; retained independent throughput gates unchanged. S1/S2/S3 are 500/5,000/50,000 products per tenant across three tenants. User matrix: 1,5,10,15,30,50 plus mixed ingestion, noisy neighbor and 50ops/sec profiles. Measure HTTP and complete-operation latency separately, with actual matching cardinality and fixed resource allocation.

## Historical comparison (request-supplied v48; not rerun)

| Products/tenant | Users | p95 ms | p99 ms | Success |
|---|---:|---:|---:|---:|
|500|1|1161|1344|100%|
|500|15|10014|11147|100%|
|5000|1|9507|9507|100%|
|5000|15|15024|15098|6.25%|

Initial clean S1/u1 paired measurements have now executed and failed latency gates; see the2026-10-18 evidence below. The latest1/5/15-user matrix at all three dataset sizes is complete; users10/30/50 and mixed/noisy/50ops/s profiles remain pending. Freshness objectives: healthy-workload p95 <=120s and p99 <=180s; >180s delays must degrade health.

## Qualification harness preparation (not a performance result)

`qualification/kafka/paired_load.py` derives from the retained focused-v48 five-cohort workload. Its exact identifier/moderate/broad/facets/two-page traversal, authenticated release, one-second think time, per-case/per-tenant gates and 400/800ms/99% thresholds are preserved. It adds explicit indexed/verified scope checks, p50, S3 and 10/30/50-user choices. Help/format/lint checks pass; actual initial S1/u1 runs below fail latency gates.

`compose.kafka-qualification.yaml`, applied after the base/Kafka/worker files, declares a single-host allocation: PostgreSQL 1.25 CPU/1GiB, OpenSearch 2 CPU/3GiB (1GiB heap), API 1.5 CPU/768MiB, Kafka 1 CPU/1536MiB (512MiB heap), publisher 0.25 CPU/256MiB, consumer 0.75 CPU/512MiB, lifecycle/visibility indexer 0.5 CPU/384MiB, reconciler 0.125 CPU/384MiB, snapshot applier 0.125 CPU/256MiB. Steady-state ceilings total 7.5 CPUs; transient initialization/migration is separate. Fixed Docker host: 8 CPUs, 25,196,257,280 bytes RAM. This allocation was used for the latest matrix; overall performance acceptance remains failed.

Independent fresh canonical/engine baseline comparisons now pass for all three owned tenants at500/5000/50,000 active products each. These snapshots establish baseline correctness; S3 validity renewal, Kafka propagation and load qualification remain open. Historical data volumes are preserved. Those comparisons establish snapshot correctness; actual latest-image latency measurements appear in the report and the2026-10-18 latest matrix below.

| Metric | Historical verified path | New Kafka/indexed path |
|---|---|---|
|500 products, 1 user operation p95|1,161ms (request-supplied v48); clean pair2 1082.63ms|Latest image227.42ms, observed full-gate PASS at1 user|
|500 products, 15 users operation p95|10,014ms (request-supplied v48)|Latest image779.10ms, FAIL|
|5K products, 1 user operation p95|9,507ms (request-supplied v48)|Latest image218.54ms overall; FAIL per-tenant/per-case p99|
|5K products, 15 users operation p95|15,024ms; 6.25% success (request-supplied v48)|Latest image836.98ms,100% correctness; FAIL latency|
|50K products, 15 users operation p95|Unavailable|Latest image783.09ms,100% correctness; FAIL latency|
|Canonical candidate/product/facet reads per search|Whole-match verification in retained implementation|0 in focused indexed initial/continuation SQL instrumentation; scale workloads pending|
|Database occupancy during engine requests|Connection retained by legacy admission|0 checked-out API connections in focused live indexed tests; occupancy percentiles pending|
|Freshness p95/p99|Unavailable here|Instrumented; declared healthy-workload samples pending|
|Search correctness/isolation|Historical and current legacy regressions scoped to their revisions|Focused snapshot, group, nested facets, suppression/revocation/foreign-cursor tests pass; full matrix pending|
|Infrastructure cost|Earlier declared allocation in historical reports|Kafka adds actual broker and consumer overhead; workload CPU/RAM measurements pending|

## 2026-10-18 — initial S1/u1 measured diagnostic (FAILED gates)

All three500-product catalogs passed a complete fresh canonical/dependency/unfiltered engine comparison before this run. The same frozen five cohorts,60s schedule,1s think time and actual public cursor-release cost were used on both paths. Primary ceilings match the declared allocation, with0.5CPU/512MiB load driver; pipeline workers were stopped, so these are clean read-path diagnostics, not mixed-load, freshness or full deployment acceptance. All correctness drivers were paused for timing; actual CPU/RAM samples are in `evidence/T14/s1-pair1/resources.jsonl`.

| Serving path | Operations | Success | Operation p50 ms | p95 ms | p99 ms | Successful ops/s | Gates |
|---|---:|---:|---:|---:|---:|---:|---|
|Verified|37|100%|714.55|1221.33|1232.24|0.6079|FAIL|
|Indexed|45|100%|171.81|721.89|9197.61|0.6823|FAIL|

Image: `sha256:f06e503baf6551c2c0da3f78f286610f900023e5767126f1c2197f077efc390e`; exact workload hash and unchanged target hash are recorded in both result files. No membership, title, ordering, exact total, facet, cursor-scope or generation-provenance violations. The high indexed p99 is preserved: its final two-page operation took9197.61ms; first search8478.82ms, continuation697.40ms, release20.88ms. No successful performance qualification is claimed.

A same-workload instrumented repeat also fails: p50 154.70ms, p95 521.63ms, p99 5244.64ms;100% success. In its slowest search request, total3127.37ms versus SQL45.24ms / engine76.56ms / connection occupancy3032.24ms / transaction body52.98ms, with no pool waiter. Four authenticated transactions occur per search. Forbidden canonical product/facet/reconstruction counters remain0. Evidence: `evidence/T14/s1-phases1/`. Remaining transaction completion/pool-return wait needs diagnosis; do not call it query or engine cost.

A separate200-commit logged scratch-counter probe, with default PostgreSQL durability unchanged, observed commit p50 3.19ms / p95 4.28ms / p99 6.47ms / max14.28ms. Scratch table removed afterward; no canonical records changed. This does **not** establish the cause of API completion stalls, nor justify weakening mutation durability. `evidence/T14/commit-probe1.log`.

## 2026-10-18 — two-transaction control and facet batching (FAILED gates)

The qualified focused implementation reduces a normal indexed search from four to two authenticated control transactions, releases the SQL connection before engine I/O, and batches at most four independent facet aggregations per engine request. Admission acquisition is the last initial control query. Live commit-failure, engine-failure, budget-release and independent nested-facet continuation checks pass; no canonical verification or authorization cache was introduced.

The next clean frozen S1/u1 pair used image `sha256:a935cefd49cf5e7f3b538da20ce2d71f72901b9b6d69536e04022b4261e367c0`. No other client transaction was open before timing; no correctness driver or test service ran concurrently. Pipeline workers remained stopped. Evidence: `evidence/T14/s1-pair2/`.

| Serving path | Operations | Success | Operation p50 ms | p95 ms | p99 ms | Successful ops/s | Gates |
|---|---:|---:|---:|---:|---:|---:|---|
|Verified|39|100%|661.59|1082.63|1243.39|0.6391|FAIL|
|Indexed|50|100%|119.16|644.84|2117.37|0.8233|FAIL|

Correctness assertions all pass. The indexed moderate-cohort outlier includes a2102.23ms first request. Instrumented repeats identify completion waits but have not established their cause. One repeat meets overall percentiles while its per-cohort broad/pagination gates fail; it is not a performance PASS. Added opt-in DBAPI wait/commit/rollback timers will separate actual driver completion from the wider transaction-finish/pool-return interval. Durability settings and the400/800ms/99% gates remain unchanged.
