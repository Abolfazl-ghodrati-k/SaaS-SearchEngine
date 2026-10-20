# Phase 3 — API concurrency and isolated search qualification

Date: 2026-10-19. Campaign measurements and independent engineering tasks finished; **qualification FAILED**. Task 3.5 retains FAILED_TESTS for fifteen-user latency and incomplete S3 eligible-offer coverage. Th is is not release qualification. Phase 4 and Phase 5 were not started.

## A. Executive Result

Selected **D: two Uvicorn workers, pool three per worker, combined six connections, overflow zero**, sharing **1.5 CPUs and 768 MiB**. The optimized Phase 2 application image and schema 0082 were used throughout. The qualification Compose overlay now applies this uniform configuration and pins every application/test role to the optimized image; it does not rely on the stale local development tag.

Eight interleaved 120-second process/pool runs completed **10,788/10,788** operations correctly. At equal combined connection budgets, two processes consistently outperformed one. D's operation p95/p99 were **554.0/844.0 ms** and **520.9/753.4 ms**. Both fail the original full gates; pagination p95/p99 remained **775.9/1081.9** and **745.4/993.1 ms**. B overlaps D in aggregate latency, so the extra connections do not establish a precise aggregate speedup. D is preferred for its lower observed worst tails, much lower checkout waiting and modest connection headroom.

S1/500 and S2/5K pass all original aggregate, tenant and query gates at one and five users; every fifteen-user primary run fails. S3 has complete metadata identity/content/revision coverage, but all retained offer validity windows expired on October 16 and `PRD-NEW` has no offer/inventory. S3 results are explicitly **unqualified metadata-only diagnostics**, with original workload outcomes preserved separately. A five-user S3 aggregate pass still fails the pagination gate.

Across **24 completed timed workloads**, **19,447/19,447** operations satisfied the historical exact response assertions; **2,280 scheduled traffic seconds**. An additional post-idle-worker-replacement load completed 119/119 correctly. A separate untimed native-production probe verified a durable cursor across loss of both API workers, including continuation, replay, exact facets, generation binding and explicit release. These correctness results do not override failed performance/eligible-catalog gates.

Frozen gates remain operation p95 strictly <400 ms, p99 strictly <800 ms, success >=99%, plus every original tenant/query gate and all security/correctness requirements. No slow cases, failed attempts, releases or outliers were removed. Values below are rounded; gates use full-precision samples.

## B. Starting Source and Environment

HEAD remained `1ce46714f4adfae4e709f2accf3020359f1a3a9c`. The starting workspace contained the inherited Phase 1/2 implementation, migration, tests, reports and raw evidence. [starting-status.txt](../evidence/phase-3/starting-status.txt) and [inherited-manifest.json](../evidence/phase-3/inherited-manifest.json) preserve the initial inventory and hashes; original TASKS/PROGRESS bytes are retained as append-only prefixes.

Actual image: `sha256:b1debec4545fac76e37d36a5aa56b7b903a50098f0896ec386d405a79f60ffd7`. Each measured API container's image ID and all **361 baked source/migration/original-test paths** were checked against Phase 2's optimized manifest before traffic. All frozen host paths still match. HEAD alone does not describe the inherited uncommitted implementation. Native schema **0082** was required; the Phase 3 runtime does not install Phase 2's schema compatibility shim. Early result files retain an inherited `readiness_schema_override` metadata key, but the invoked Phase 3 entrypoint uses native readiness; later records name this `native_schema_required`.

Verified runtime: PostgreSQL 17.9, OpenSearch 3.8.0, Kafka 4.1.2; SQLAlchemy 2.0.52, Psycopg 3.3.5, FastAPI 0.141.1, Starlette 1.6.0, AnyIO 4.15.1, HTTPX 0.28.1 and Uvicorn 0.52.4. Per-worker startup identities and versions are retained in API logs. PostgreSQL: max_connections 64, shared_buffers 128 MB, work_mem 8 MB. OpenSearch: one node, 1 GiB initial/max JVM heap; concrete generation/index identities are in coverage evidence. Kafka remained healthy and all background publishers/consumers/indexers/reconcilers were stopped during timed windows.

|Component|CPU ceiling|Memory ceiling|
|---|---|---|
|API container, shared by both workers|1.5|768 MiB|
|PostgreSQL|1.25|1 GiB|
|OpenSearch|2.0|3 GiB|
|Kafka|1.0|1.5 GiB|
|Load driver|0.5|512 MiB|
|Observer|0.25|256 MiB|

Only separately named quota experiments use API 2.0 CPUs. Other service images/ceilings are unchanged in every measured run, as asserted by [final-verification.json](../evidence/phase-3/final-verification.json). Host: AMD Ryzen 5 3500U, four physical cores/eight logical threads; [host-cpu.txt](../evidence/phase-3/host-cpu.txt). Limits are shared-host ceilings, not reservations.

Three retained 5K tenants were the fixed matrix population. Catalogs were never modified. Every workload preloaded the unchanged historical oracle and asserted active/materialized cardinality. Fresh complete engine scans and unchanged prior independent assembly boundaries further verify S1/S2/S3 coverage; section J separates metadata from offer eligibility.

## C. Process/Pool Experiment

A=1×4, B=2×2, C=1×6, D=2×3; historical/reference=1×5. All pools have max_overflow=0, pre-ping, pool timeout 5 s. The per-process driver connect timeout is 5 s, server statement timeout 5 s and bounded client wait deadline 5.5 s. No asymmetric allocator was promoted.

Order: **A1 → B1 → C1 → D1 → D2 → C2 → B2 → A2**. Every candidate used 15 users, three unchanged 5K tenants, the historical five cases, one-second post-operation think time and 120 scheduled seconds. See [matrix-plan.json](../evidence/phase-3/matrix-plan.json). This reversed second block reduces monotonic drift; it is not randomized experimental control.

|Run|Users|Correct/attempts|Ops/s|p50 ms|p95 ms|p99 ms|Original workload gates|
|---|---|---|---|---|---|---|---|
|matrix-a-r1|15|1289/1289|10.65|283.5|891.0|1,216.6|FAIL|
|matrix-b-r1|15|1425/1425|11.76|159.5|593.9|1,055.9|FAIL|
|matrix-c-r1|15|1259/1259|10.40|323.4|942.0|1,289.1|FAIL|
|matrix-d-r1|15|1441/1441|11.89|155.1|554.0|844.0|FAIL|
|matrix-d-r2|15|1445/1445|11.93|161.5|520.9|753.4|FAIL|
|matrix-c-r2|15|1227/1227|10.13|367.3|1,008.0|1,323.9|FAIL|
|matrix-b-r2|15|1450/1450|11.98|169.2|505.6|767.7|FAIL|
|matrix-a-r2|15|1252/1252|10.35|319.9|945.3|1,302.5|FAIL|

The short reference 1×5 run completed 293/293 correctly, operation p95/p99 858.1/990.0 ms, FAIL. The obsolete pre-Phase-2 two-process result was not used as evidence for this source image.

Process benefit exceeds the observed within-configuration variation at both matched budgets. Enlarging a single-process pool from four to six did not improve its measured tails. B's p95 varied 505.6–593.9 ms; D's 520.9–554.0 ms range overlaps it. D's throughput is similar to B's, not a reliable large gain. Its selection is supported by lower observed worst p99/pagination tails and consistently reduced waiting, at two additional connections under max_connections 64. No statistical confidence interval or exact causal percentage is claimed from two repetitions.

## D. PostgreSQL Behavior

Startup pool identities, actual per-worker size/checkout maxima and database observer sessions confirm the allocations: A/B use at most four combined app connections; C/D at most six. Each D worker reports size three and maximum three checked out; overflow remains zero. No other search_app clients were active during comparisons.


|Run|Max app sessions|Mean busy|Mean waiting|SQL p95 ms|Waiting checkout p95 ms|Hold p95 ms|Adapter p95 ms|
|---|---|---|---|---|---|---|---|
|matrix-a-r1|4|1.51|0.51|156.2|141.2|218.0|186.4|
|matrix-a-r2|4|1.63|0.62|179.8|176.2|232.6|189.0|
|matrix-b-r1|4|1.02|0.28|91.4|76.1|142.9|103.6|
|matrix-b-r2|4|0.98|0.26|82.0|77.3|122.4|101.0|
|matrix-c-r1|6|1.80|0.14|206.4|65.9|277.5|217.2|
|matrix-c-r2|6|1.89|0.13|228.9|61.0|302.3|258.9|
|matrix-d-r1|6|1.09|0.08|106.6|26.7|164.8|108.7|
|matrix-d-r2|6|1.06|0.07|95.6|24.4|140.8|109.0|

D's waiting-checkout p95 is 24.4–26.7 ms versus B's 76.1–77.3 ms; mean waiting occupancy falls from approximately 0.26–0.28 to 0.074–0.075 requests. Mean busy connections are about 1.06–1.09 for D, so the pool is not uniformly saturated. Uneven request affinity can still queue one worker while the other has capacity. D's SQL/hold p95 does not uniformly improve over B; extra connections are not a universal latency fix.

Primary waiting-checkout includes pre-ping/readiness and is **not pure queue time**. Bounded detailed runs measure QueuePool's queue get separately; section F reports those spans. SQL, checkout, hold and adapter distributions overlap and must not be added as request percentiles. The Phase 2 6/7/8 search-statement and two-authority-boundary contract remains; the fresh SQL-count/security regression passed. Explicit release retains two statements and one checkout. Every captured canonical-verification/reconstruction/facet/full-match-reconstruction counter is zero. Every captured engine/SQL-ownership overlap counter and detailed interval intersection is zero.

## E. API Concurrency

Engines and HTTPX clients are created in `main.lifespan` independently after each spawned worker starts and are disposed/closed on normal shutdown. No engine, client, live authorization result or active-generation decision is shared from a pre-created parent. Content-keyed interpretation caches remain per process, bounded, and based on fresh verified contents; mutable models are copied. This duplicates cache memory, not authority. Targeted Context7 findings and local Uvicorn source inspection are recorded in [context7-notes.md](../evidence/phase-3/context7-notes.md); Phase 1/2 pooling/content findings were reused.

D1 distributed HTTP requests {'10': 1352, '9': 1474}; D2 {'9': 1571, '10': 1268}. Both workers ran and reached their configured pool limits. B's greater skew ({'9': 1603, '10': 1198} and {'10': 1158, '9': 1693}) is compatible with persistent-client socket affinity; no new balancing layer was introduced. All primary containers stayed healthy, with zero unexpected container or worker restarts.

Metrics remain process scoped. A single `/metrics` response is not a container total; the campaign correlates logs across PIDs. Native readiness checks PostgreSQL through the responding worker; it is not an all-worker/OpenSearch health certificate. Uvicorn's supervisor monitors/replaces children, tested below. `--limit-concurrency 128` is per worker: two workers can theoretically admit up to 256 connections/tasks under this setting. This is declared, not a hardware-limit increase; only the specified <=15-user workload was qualified for memory/latency here, and database admission/security remains durable. Overload at that concurrency ceiling is not established.

The historical diagnostic asymmetric slot allocator invalidated replacement. Phase 3's qualification-only factory uses uniform pools and per-PID slots. It does not enter production. The native `search_platform.main:app` smoke and all-worker cursor restart validate the selected settings without that factory or schema shim.

## F. Pagination Tail

Primary 5K pagination p95/p99: A 1216.6/1371.6 and 1325.2/1480.5 ms; B 795.1/1678.5 and 656.8/972.9; C 1330.1/1473.4 and 1371.4/1832.4; D 775.9/1081.9 and 745.4/993.1. Two processes materially reduce this tail, but no candidate passes the pagination gate.

Two separate 30-second attribution windows retain complete request correlation: reference 526/526 HTTP traces, selected 614/614, zero dropped events. Selected attribution also enables threshold slow capture; reference does not. These heavily instrumented, short, differently captured windows are **not clean capacity comparisons** and provide no precise speedup claim. Post-idle-restart traffic is excluded by its distinct request IDs from the initial window's SQL/occupancy distributions and retained separately; the raw combined log remains unchanged.

The following p50/p95/p99 milliseconds are nested stage distributions, not additive components. Engine-search rows are per adapter call; queue/facet/signing/dispatch rows are per HTTP request envelopes.


|Stage|Reference p50/p95/p99 ms|Selected p50/p95/p99 ms|
|---|---|---|
|First-page HTTP|446.3/813.3/867.0|162.8/646.3/712.4|
|Continuation HTTP|260.4/643.8/1,101.6|135.8/255.8/400.7|
|Release HTTP|48.7/95.6/144.1|29.1/101.2/114.7|
|First initial control through commit|84.4/209.3/226.0|28.3/189.1/201.8|
|First final control through commit|69.5/177.5/267.8|31.2/94.1/100.9|
|Continuation initial control through commit|75.4/133.8/155.8|31.3/83.0/95.3|
|Continuation final control through commit|46.9/106.1/146.9|20.3/62.4/68.8|
|Release control through commit|19.0/43.3/54.1|10.9/26.3/79.1|
|First cursor persistence SQL call|8.3/23.2/48.8|3.8/17.7/22.5|
|Continuation persistence SQL call|6.1/17.2/29.2|2.3/7.5/10.4|
|PIT creation|20.3/85.1/143.9|8.2/39.0/86.4|
|First-page engine search calls|38.3/117.7/187.9|16.0/62.3/103.3|
|Continuation engine search calls|22.6/65.8/91.3|11.8/37.4/60.7|
|First-page facet enumeration|76.5/162.3/284.4|28.1/96.1/146.5|
|Continuation facet enumeration|40.6/115.2/159.0|19.5/46.8/72.1|
|PIT closure|9.3/35.6/42.0|5.1/26.5/51.1|
|First-page pure pool queue|14.0/109.1/221.1|0.1/95.5/217.9|
|Continuation pure pool queue|6.4/86.0/286.8|0.0/34.0/62.7|
|Release pure pool queue|0.0/1.7/10.0|0.0/0.0/9.0|
|First cursor signing|0.1/0.2/0.2|0.1/0.1/0.9|
|Continuation cursor decoding|0.1/0.2/0.2|0.1/0.2/10.4|
|First-page thread dispatch|15.3/47.2/66.5|2.6/38.9/87.2|
|Continuation thread dispatch|8.6/34.6/64.7|3.0/25.8/65.8|

Cursor signing/decoding p95 is about 0.2 ms or less and is not a demonstrated material tail source. Cursor persistence calls are smaller than the surrounding control envelopes. Pool waiting, required fresh control transactions/commit, thread scheduling and adapter/facet work all remain visible. Exact facets are computed again on continuation; the source and traces establish this repeated work, but no semantics-preserving conventional defect was demonstrated. Release and PIT closure remain explicitly included; detailed release p95 does not uniformly improve. Client non-HTTP parsing/assertion/scheduling envelopes are retained separately in analysis, not mislabeled as pure scheduler time.

No cursor semantics or production source was changed: snapshot, ownership, expiry, replay, release, generation fences, exact counts/facets, and response/memory bounds remain intact. [pagination-attribution.json](../evidence/phase-3/pagination-attribution.json) and the raw attribution folders contain every measured substage.

## G. Selected Deployment

`compose.kafka-qualification.yaml`, applied after the base/Kafka/worker overlays, now defaults all eleven application/test roles to the exact optimized image using `QUALIFICATION_APP_IMAGE`. This is a local immutable image ID, not a published registry digest; it must exist locally or be replaced only with an equivalently verified build. The historical `search-platform-dev:local` tag still resolves to c11c3d5 and was preserved rather than retagged. Pinning avoids silently running that old schema-0081 build.

The actual tested native command is:

```text
uvicorn search_platform.main:app --host 0.0.0.0 --port 8000 --workers 2 --limit-concurrency 128 --no-access-log
```

Pool three per process, combined six; overflow zero; pool timeout 5 s; pre-ping true; API 1.5 CPU/768 MiB; native schema 0082. Aggregate diagnostics and slow capture default off. Indexed serving remains an explicit `SEARCH_INDEXED_ENABLED=true` qualification opt-in; its normal flag default was not changed. Source image/command/limits in `production-smoke/result.json` match the sanitized resolved [effective-deployment.json](../evidence/phase-3/effective-deployment.json). Other service resource ceilings remain unchanged. No CPU-quota increase was promoted.

## H. 500-Product Results

Three tenants, 500 active/eligible products each; complete engine content/revision/identity scan and unchanged prior independent assembly digests PASS. All three selected-configuration workloads ran 120 seconds.

|Run|Users|Correct/attempts|Ops/s|p50 ms|p95 ms|p99 ms|Original workload gates|
|---|---|---|---|---|---|---|---|
|scale-n500-u1-r2|1|109/109|0.90|89.2|189.1|228.3|PASS|
|scale-n500-u5|5|535/535|4.42|103.0|210.0|312.8|PASS|
|scale-n500-u15|15|1423/1423|11.76|157.7|675.1|900.2|FAIL|

The fifteen-user failure remains even at this small catalog size. It cannot be explained solely by 50K search cardinality.

## I. 5,000-Product Results

Three tenants, 5,000 active/eligible products each; all 15,000 match complete engine scans and unchanged canonical/dependency/generation boundaries. One/five-user scale rows and both selected 120-second matrix repetitions provide this stage.

|Run|Users|Correct/attempts|Ops/s|p50 ms|p95 ms|p99 ms|Original workload gates|
|---|---|---|---|---|---|---|---|
|scale-n5000-u1|1|108/108|0.90|95.0|207.9|230.8|PASS|
|scale-n5000-u5|5|533/533|4.41|101.1|231.4|287.8|PASS|
|matrix-d-r1|15|1441/1441|11.89|155.1|554.0|844.0|FAIL|
|matrix-d-r2|15|1445/1445|11.93|161.5|520.9|753.4|FAIL|

No additional identical fifteen-user run was needed after the equivalent repeated candidate comparisons. Neither D repetition passes the original full gates.

## J. 50,000-Product Results

Fresh scans match **150,000 active metadata products plus 26 tombstones**: pars 50,022 total documents, aria 50,002, khaneh 50,002. All identities, full converted document hashes and external revisions match. All six per-tenant canonical/dependency/scope/order/generation digests match the prior independent canonical assembly audit and remain unchanged across the new scans. Thus stale materializations were not substituted for an independent source baseline.

**Eligible-offer coverage is incomplete: 0 valid products under the declared offer-validity check for each tenant.** All retained offer/commercial/stock expiry ranges are `2026-10-16T07:14:46.628031Z`, before this campaign. Earlier renewal preparation stopped at 49,999 inventory associations and applied no mutations; prior/live-unchanged association evidence shows each `PRD-NEW` is metadata-only, with no offer or inventory. Complete metadata index coverage is distinct from eligible price/stock coverage. The historical five-case workload is metadata-only, so its response assertions can pass despite this offer gap; no price/stock qualification is inferred.

The strict preflight failure is preserved as [coverage-n50000.json](../evidence/phase-3/coverage-n50000.json) and its log. Explicit `--diagnose-ineligible` then completes the full read-only scan, and `--ineligible-diagnostic` records original workload-gate results separately while keeping overall catalog qualification FALSE. No existing assertion or latency threshold is relaxed. Every row below is **UNQUALIFIED for eligible-catalog coverage**, including any original metadata-workload PASS.

|Run|Users|Correct/attempts|Ops/s|p50 ms|p95 ms|p99 ms|Original workload gates|
|---|---|---|---|---|---|---|---|
|scale-n50000-u1-ineligible|1|108/108|0.89|97.4|235.9|244.6|PASS|
|scale-n50000-u5-ineligible|5|519/519|4.30|128.0|274.8|436.1|FAIL|
|scale-n50000-u15-ineligible|15|1357/1357|11.21|189.5|857.1|1,358.2|FAIL|

Five-user aggregate p95/p99 274.8/436.1 ms passes the aggregate targets, but pagination p95 421.0 ms fails the per-query gate. Fifteen-user tails fail independently of the eligibility problem. No catalog mutation, invented offer or validity renewal was used to conceal these failures. See [s3-validity-ranges.txt](../evidence/phase-3/s3-validity-ranges.txt), [coverage-n50000-diagnostic.json](../evidence/phase-3/coverage-n50000-diagnostic.json) and prior `T13/association-probe-oct18/result.json` / `T13/validity-s3-prepare-oct18/`.

## K. Per-Tenant and Per-Query Results

[cohort-and-resource-tables.md](../evidence/phase-3/cohort-and-resource-tables.md) publishes every original tenant and query cohort: attempts, success, p50/p95/p99, matching cardinalities and frozen gate. [analysis.json](../evidence/phase-3/analysis.json) additionally retains every tenant×query distribution, scheduling, HTTP-kind timings, worker pools, resource windows and outliers. Each raw `load.json` retains every operation and every first/continuation/release request. No worst cases were filtered.

Every measured operation has exact membership/title/order, totals, supported facet completeness, serving generation and compiled semantic digest assertions. All 24 timed workloads have 100% expected-operation correctness. Fresh security regressions separately test unauthorized/foreign cursors and immediate revocation. No tenant-isolation violation was observed.

A D2 aggregate p99 PASS (753.4 ms) does not override pagination p99 FAIL (993.1 ms). The S3 five-user aggregate PASS similarly does not override pagination p95 FAIL. S3 eligibility failure remains separate from original metadata-gate outcomes.

## L. Host Resource Analysis

Primary fixed-resource matrix observations, bounded to active-operation UTC windows:


|Run|API CPU cores|API throttled s|API peak MiB|Host CPU busy %|Host CPU PSI some s|Swap in/out pages|
|---|---|---|---|---|---|---|
|matrix-a-r1|0.856|6.53|109.3|58.4|13.55|5/0|
|matrix-b-r1|1.000|25.78|220.4|61.6|15.18|2/0|
|matrix-c-r1|0.906|7.74|96.2|61.0|14.21|2/0|
|matrix-d-r1|1.009|23.21|220.6|62.5|14.75|8/0|
|matrix-d-r2|1.006|20.26|218.2|61.6|14.91|5/0|
|matrix-c-r2|0.894|7.48|104.4|61.1|14.66|7/0|
|matrix-b-r2|1.013|20.61|219.5|62.2|14.50|5/0|
|matrix-a-r2|0.900|7.73|95.5|60.4|13.99|3/0|

Matrix host CPU busy is approximately 58–63%, CPU PSI 13.6–15.2 s per run, with negligible swap-in and zero swap-out. Two workers average about one CPU core but incur approximately 20–26 s of quota throttling per 120-second run; below-quota average use does not exclude burst throttling. D's sampled API memory is about 218–221 MiB. Maximum across all API samples is 222.2 MiB and across drivers 212.9 MiB, under unchanged ceilings. These are sampled cgroup charges, not a worst-case cache-capacity/RSS guarantee for many distinct tenant configurations. PostgreSQL cache charges approach its 1 GiB limit; raw memory events/pressure, swap and disk counters are preserved rather than inferred from average CPU.

### Separately labeled CPU-quota sensitivity

Only API quota changes, 1.5→2.0 CPUs, with D pools/processes, same five cases, 15 users, three 5K tenants, unchanged other resources. Order fixed1→2CPU1→fixed2→2CPU2. Each is a bounded 60-second sensitivity sample, not a substitute for 120-second fixed-resource qualification.


|Run|API quota|p95 ms|p99 ms|Ops/s|Throttled s|Host busy %|Full gates|
|---|---|---|---|---|---|---|---|
|quota-fixed-r1|1.5|580.6|1,028.9|11.33|10.55|61.9|FAIL|
|quota-2cpu-r1|2.0|507.1|715.7|11.52|1.20|62.6|FAIL|
|quota-fixed-r2|1.5|905.7|1,790.7|11.16|11.84|65.5|FAIL|
|quota-2cpu-r2|2.0|622.4|877.4|11.06|2.34|62.0|FAIL|

Higher quota reduces measured throttling from 10.55→1.20 and 11.84→2.34 s, and improves adjacent-pair tails. Mean API CPU remains about one core. Throughput does not consistently improve; the second fixed run also has higher host CPU/PSI (65.5% busy, 9.54 s PSI versus roughly 62%/7.2–7.5 s in the other samples). No exact causal percentage or new-hardware prescription follows. Every quota sample still fails full gates. The fixed-resource 1.5-CPU deployment remains selected; two CPUs is an explicit sensitivity result for future controlled work.

Per-service PostgreSQL/OpenSearch/Kafka/driver CPU, throttling, memory, first/last cgroup events and IO are in [cohort-and-resource-tables.md](../evidence/phase-3/cohort-and-resource-tables.md) / [analysis.json](../evidence/phase-3/analysis.json); each run's `resources.jsonl` retains host CPU/memory/IO PSI, runnable load, swap, disk I/O/await/utilization, and cgroup CPU/IO/memory/OOM counters. These sampled records do not establish every historical rare stall's cause.

## M. Load Generator Validity

The historical `phase1-five-cases-closed-loop-scheduling-v1` workload and its hash/targets hash remain unchanged. Each operation includes one or two public pages and every required authenticated release. HTTP-only latency is reported separately. Oracle preparation is before the timed window. Client construction contributes initial scheduling lateness and the original closed-loop deadline behavior is retained; no startup/slow-operation exclusion was introduced.

All primary and sensitivity drivers retain 0.5 CPU/512 MiB. Maximum steady-state scheduling-lateness p95 across completed runs is **3.4 ms**; initial lateness and client non-HTTP parsing/assertion/scheduling envelopes remain raw. No measured driver failure/OOM occurred. The prior Phase 1 driver-cap findings were reused; a new driver resource increase was not used to obtain a PASS.

At five/fifteen users, each virtual user has a fixed query class, rotating tenants. Slow pagination completes fewer cycles, so completed shares are not exactly 20% each. D1/D2 pagination shares are about 17.6%, while identifier shares are higher. The original contract is preserved; no balanced-mix replacement was silently introduced. Every tenant/query cohort receives coverage, and its independent gate prevents a fast-case aggregate from concealing slow cases. Small one-user per-tenant/query p99s are extreme order statistics, not sustained-tail confidence estimates.

Main comparisons use aggregate/light diagnostics and fixed external observation; slow capture and detailed tracing are disabled. They are not asserted to be completely uninstrumented production ceilings. Detailed attribution/slow capture and the short native default-off production smoke are labeled separately. The latter validates runtime correctness, not final capacity. No workload ran concurrently with a full regression suite or indexing workload.

## N. Correctness and Regression Tests

- Selected pool-three focused run: **71 passed, 1 failed**, 2 upstream warnings, 278.82 s. The sole failure is the unchanged telemetry test's explicit default-pool assertion `3 == 5`, not loss of capacity enforcement or a product failure. Its default-specific scope was invoked under the wrong environment. Failure/trace and command are preserved in `focused-regression.log` / `focused-regression-result.json`.
- Correct default-scope rerun: **1 passed**, 2 upstream warnings, 3.45 s, `DATABASE_POOL_SIZE=5`. No production or existing test assertion was changed. Thus the 71 selected-pool security/configuration tests and the separate default-specific telemetry test are validated; this is not represented as a fresh single 72-test all-pool-three PASS. See `default-telemetry-regression.log` / `default-telemetry-result.json`.
- The 71 include authentication, tenant/source isolation, live revocation/credential/policy/suppression/generation changes during engine I/O, activation/rollback, exact SQL counts and zero engine overlap, cursor ownership/release/expiry/quota/replay, lost commit ACK cleanup, grouped/exact facets, cache mutation/concurrency/eviction, telemetry bounds, and two new strict-gate/evidence regressions. Assertions were retained.
- Idle selected worker kill: replacement starts with pool three; 119/119 subsequent operations correct. Initial load and subsequent post-kill traffic are analyzed separately.
- Native entrypoint `production-smoke`: 329/329 timed operations correct with aggregate/slow diagnostics off. A separate active-cursor probe killed both workers, observed both replacements, and verified first/continuation/replay/facets/generation/explicit release through the public API. No in-flight transaction crash/retry guarantee beyond the tested boundary is claimed. See `production-smoke/cursor-restart-result.json`.
- Ruff PASS; **374 files formatted**; strict mypy **142 source files PASS**. Compose quiet validation PASS and sanitized resolved image/pool/worker/limits assertions PASS. Compose emits memory as a decimal string; the audit normalizes it to integer bytes, with no resource change. [static-results.json](../evidence/phase-3/static-results.json), [effective-deployment.json](../evidence/phase-3/effective-deployment.json).
- Production source and migration behavior are unchanged. The inherited frozen-source full suite remains **1317 passed, 3 optional skips, exit 0** (Phase 2 `full-suite-result.json` / complete log). It was **not rerun in Phase 3**; no fresh whole-suite claim is made. The unchanged 361-path manifest ties that full-suite source to this campaign, with fresh focused/runtime evidence for the selected configuration.
- Final read-only audit PASS: schema 0082/PostgreSQL 17.9; ten checked forced-RLS tables; cursor helper remains invoker/VOLATILE; indexed sessions 0, request leases 0, other open client transactions 0. All retained canonical/work/config inventories and inherited hashes/prefixes are unchanged. Only healthy retained PostgreSQL/OpenSearch/Kafka remain running.

## O. Failed Experiments

All eight fixed-resource matrix rows and all quota sensitivity rows fail full performance gates. S1 fifteen users and both S2 fifteen-user repetitions fail. S3 five-user pagination fails despite an aggregate pass; all S3 eligible-catalog rows remain unqualified. Every failure and worst operation is retained.

Two scale setup attempts stopped before traffic: missing private output parent, then no stage-local targets file for S1. The parent handling and shared frozen targets path were corrected; failed controller logs and the setup-only run remain intact. S3 strict eligibility preflight failed before load; a separately labeled read-only diagnostic completed identity scanning and measured the unchanged metadata workload without converting its eligibility result to PASS.

The focused telemetry default-environment failure and successful scope-correct rerun are preserved above. The local development tag was still c11c3d5; qualification-image pinning fixes this deployment provenance defect without retagging/deleting historical images. A Compose JSON type assertion initially expected integer memory; the actual unchanged limit is a string representation. No benchmark or runtime configuration failure was concealed by that normalization.

## P. Remaining Bottlenecks

Two-process scheduling helps far more than enlarging a one-process pool. Additional pool headroom reduces waiting, but required temporal control transactions, quota bursts/host scheduling, repeated exact facet work, adapter latency and public continuation/release still produce failing pagination tails. Signing is too small to explain them, and no conventional cursor serialization/persistence defect was demonstrated. Nested stage p95s are not a causal additive budget.

Next narrow work: retain D and correlate critical-path pagination outliers under matched host/CPU conditions; separately assess whether modest CPU entitlement changes improve every tenant/query gate. Do not add connections or infrastructure based on one average or one outlier. For full S3 eligible-catalog qualification, first resolve the expected eligible set versus legitimate metadata-only `PRD-NEW`, then renew existing synthetic validity through supported authenticated CAS/propagation paths where appropriate, re-audit independent coverage, and rerun S3. Do not invent offers or remove the problematic product to obtain a PASS. That retained-data repair was not performed here.

## Q. Phase 4 Handoff

Reproducible fixed-resource baseline: optimized image b1debec above, native schema 0082, **two workers × pool three, overflow zero, API 1.5 CPUs/768 MiB**, pool/pre-ping/timeouts above; PostgreSQL 1.25 CPU/1 GiB/max_connections64, OpenSearch 2 CPU/3 GiB/1 GiB JVM, Kafka 1 CPU/1.5 GiB; driver 0.5 CPU/512 MiB and observer 0.25 CPU/256 MiB. Use the base, Kafka, Kafka-workers and Kafka-qualification overlays in that order with the existing private pilot environment, and explicitly opt into indexed serving. The sanitized resolved deployment is retained; application role images are now consistent even though the historical local tag is not.

For API-only reproduction, `phase3_campaign` accepts pool `3,3`, frozen manifest, `--production --light --no-aggregate` and the desired bounded duration. Worker-loss probing is now a separate explicit `--cursor-restart-probe` switch; the recorded native smoke included that probe. Do not treat its 30-second timing as final qualification.

S2's same three retained 5K tenants are the valid search reference. Recheck current validity before future campaigns; earliest eligible expiry is in coverage evidence. S3 metadata completeness does not grant eligible-catalog qualification. Before any later concurrent indexing run, inspect global connection budgets including publisher/consumer/indexer/control sessions under 64, verify source/image identity, and preserve exact operation/tenant/query/correctness gates. Mixed-workload freshness, process distribution and shared CPU competition are not established by these isolated runs. Worker images are pinned but no Kafka writer/indexer was started in this phase.

**Stop here. Phase 4 requires a separate subsequent instruction.** Its future comparisons must retain this failed fixed-resource baseline and may not reinterpret it as a release PASS. Phase 5 sustained release qualification remains excluded.

## R. Architectural Decisions

No decision beyond the approved Kafka-driven, OpenSearch-first architecture was needed. Uniform pools, built-in Uvicorn workers, image pinning and qualification-only observability are deployment/testing choices. No security, cursor, canonical consistency, indexing semantics, schema, dependency or production implementation was changed.

## S. Worktree Preservation

[final-verification.json](../evidence/phase-3/final-verification.json) confirms all inherited non-ledger files except the intentionally updated qualification Compose file remain byte-identical; TASKS/PROGRESS retain their original byte prefixes. All 361 frozen source/migration/original-test paths match. The retained twelve-tenant catalog/head sums, outbox/fanout/index-work/transport and configuration inventories match Phase 2 exactly. Private fixture state remains ignored and credentials/cursor contents were not copied into public evidence.

No reset, stash, branch switch, commit, push or unrelated-source overwrite occurred. Historical images/evidence were retained. Temporary drivers/observers/regression containers use `--rm`; owned API containers are stopped after runs. Only the original three healthy retained services remain active. The final task ledger records measured completion separately from failed latency/eligible-catalog qualification; Phase 4/5 were not started.
