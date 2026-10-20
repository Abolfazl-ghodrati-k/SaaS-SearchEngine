# Phase 2 — control-plane and cursor optimization

Status: COMPLETE — 2026-10-19 (Phase 2 engineering and bounded diagnostics). This document records implementation and short diagnostic evidence, not final workload qualification. Frozen complete-operation p95 <400 ms, p99 <800 ms, success >=99%, tenant/query and correctness gates remain unchanged. Phase 3 process/pool selection, Phase 4 mixed Kafka traffic and Phase 5 sustained release qualification are excluded.

## A. Executive result

Implemented sequential authentication followed by consolidated RLS-governed authority/configuration reads at the initial boundary, a fresh authority read after engine execution, combined cursor session/boundary restoration, and one invoker-scoped cursor persistence call. Admission acquisition remains last in the initial transaction; budget release remains in the final transaction and is marked complete only after commit acknowledgement. Explicit release still authenticates before deleting owned durable state, then closes the PIT outside SQL ownership.

Fresh compilation and registry contents are still read each request. A bounded content-keyed interpretation cache reuses typed validation and registry normalization, retaining every live authority/provenance/digest/version check. Cached models are copied before exposure. No active generation, credential, source policy or suppression cache was added. Existing pure compiler LRU is reused.

Opt-in threshold diagnostics retain bounded private request phases, SQL-template hashes and backend PIDs, adapter time, loop-lag sample and CPU-pressure context. No JWT, query payload, tenant identity or PIT enters these records.

Across 20 completed short workloads, 7,247/7,247 logical operations passed exact response assertions; 960 scheduled traffic seconds. Two setup-only manifest failures are retained. The primary fifteen-user repetitions improve p95 from 1,410.6–2,108.8 ms to 809.7–901.5 ms and p99 from 1,779.1–2,904.3 ms to 1,112.4–1,188.1 ms at unchanged 1 process/pool 5. The optimized image still fails the frozen 400/800 ms targets. One/five-user paired samples pass, although five-user p99 worsens. These results complete Phase 2 engineering, not final workload qualification.

The full stabilized-source suite passed 1317 tests with 3 optional broker skips. Final audit confirms preserved inherited files, unchanged retained catalog/work/config inventories, forced RLS, zero sessions/leases/open client transactions, and only the three healthy retained services.

## B. Starting baseline and provenance

Starting HEAD: `1ce46714f4adfae4e709f2accf3020359f1a3a9c`. Inherited dirty files were Phase 1 reports, ledger entries and untracked diagnostics/evidence. [Starting inventory](../evidence/phase-2/starting-status.txt), [inherited hashes](../evidence/phase-2/inherited-manifest.json); original ledger/progress bytes are preserved separately. No reset, stash or inherited-source overwrite was used.

Baseline image: `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`, schema 0081. Intermediate authority-only image: `sha256:c04861fcb94e9516dc425bc32370f59ede17a11f1fdd73a83cee96e421069982`. The primary final comparisons check manifest bytes inside each actual API container, allowing independently built immutable images to be compared while host development continues. The first early baseline verified the historical image ID and unchanged host manifest against Phase 1's baked-image provenance; subsequent container-byte checks strengthen that evidence. HEAD alone does not identify uncommitted implementation; per-image source manifests do.

All primary runs fix one API process, pool 5, overflow 0, timeout 5 s, pre-ping; API 1.5 CPU/768 MiB, PostgreSQL 1.25 CPU/1 GiB, OpenSearch 2 CPU/3 GiB, Kafka 1 CPU/1.5 GiB. Driver 0.5 CPU/512 MiB, observer 0.25 CPU/256 MiB. Retained synthetic three 5K tenants, same five cases and one-second post-operation think time. No catalog writes or workers run during timed windows. Public page/release cost remains inside logical operation latency. Resource ceilings are shared-host limits, not reservations.

Dependency lock unchanged. PostgreSQL 17.9, OpenSearch 3.8.0, Kafka 4.1.2; SQLAlchemy 2.0.52, Psycopg 3.3.5, FastAPI 0.141.1, Starlette 1.6.0, AnyIO 4.15.1, HTTPX 0.28.1, Uvicorn 0.52.4. Startup identities and resource/database settings are retained per run.

## C. Control-plane SQL changes

Application-visible SQLAlchemy execution counts exclude pre-ping and transaction protocol messages; helper-internal SQL still executes server-side. Consolidation removes client exchanges, not required server checks.

Initial authentication remains its own statement, before any RLS table read. A joined SELECT observes generation/security/policy and database time; the initial query also retrieves plan, exact compilation and exact registry input. All joins contain explicit tenant/identity predicates and retain forced RLS. Python verification uses the same extracted plan/provenance/registry/artifact verification routines as worker/API paths. Missing generations, missing compilations, corrupt artifacts, unsupported versions and rollout denial retain their established failure paths.

The initial frozen timestamp now comes from this authority read instead of a later standalone clock statement. Expiry is still fixed at no more than 120 seconds from that database timestamp; continuation restores the original frozen timestamp/expiry and never renews them. Invalid-request validation still occurs before budget acquisition.

The final boundary executes fresh authentication and a new generation/security/policy/time SELECT after OpenSearch I/O. It does not fetch immutable configuration again. GET uses the same live control read and retains its no-generation admission behavior.

Live verified ordinary POST counts (`focused-final.log`; detailed runtime counts are retained separately):

|Operation|Before initial/final SQL|After initial/final SQL|Before→after application SQL|Transactions/checkouts|
|---|---|---|---|---:|
|First page, no cursor|9/6|3/3|15→6|2→2|
|First page, retained cursor|9/11|3/4|20→7|2→2|
|Continuation, next boundary|11/7|4/4|18→8|2→2|
|Continuation, replay|11/8|4/4|19→8|2→2|
|Continuation, terminal|11/6|4/3|17→7|2→2|
|Explicit release|2/—|2/—|2→2|1→1|
|Two pages plus release|—|—|40→17|5→5|

Authority/time-only intermediate counts are 9/14/12/2. The SQL-count regression also verifies deterministic continuation/replay/terminal pages and zero engine-time SQL ownership. GET counts are source-derived 10→6 with a generation and 6→4 without one; its live final fences and empty-generation admission behavior pass focused regressions, but this phase's five-case timed workload remains POST. Grouped correctness is qualified separately; the timed table is the original ungrouped five-case mix.

## D. Security and temporal fences

No optimizer ordering assumption establishes tenant context. `authenticate_source_context` completes before the combined SELECT. It remains SECURITY INVOKER, with transaction-local context. Neither boundary is replaced with a request-start cache. The final boundary repeats live credential/source admission and compares serving generation identity/version/epoch/compiled digest and suppression after engine I/O. Regressions reject changes committed during engine execution before this final boundary. Existing authenticated fallback cleanup retains its own live authorization requirement.

Live mutation regressions cover revocation, credential rotation, generation removal, suppression and policy denial during engine I/O for POST and GET. The indexed activation/rollback regression, invoker/forced-RLS checks, zero-canonical-read and zero-engine-overlap gates pass. The complete repository suite passes (1317/3 optional skips).

## E. Cursor optimization

Migration 0082 adds only `platform.persist_indexed_cursor`; existing tables, RLS policies, grants and count semantics are untouched. It is VOLATILE SECURITY INVOKER with `search_path=pg_catalog,pg_temp`, fully qualified platform references and no PUBLIC/worker execute privilege. It runs inside the existing final authenticated transaction and does not commit or acquire a connection. The existing 5-second server statement timeout now bounds the consolidated helper call as one statement; timeout/error rolls back its mutations with the surrounding transaction and retains ordinary authenticated budget/PIT cleanup. It does not introduce an internal transaction, savepoint or relaxed timeout.

For a new cursor, sequential statements take the existing tenant/source advisory transaction lock, delete expired RLS-visible state, call the existing live all-credential count (including legacy and exact snapshot cursors), and insert the owned session. Subsequent statement snapshots after the lock include commits made while waiting. Fixed expiry, credential ownership, signed tokens, group/page limits and database constraints remain unchanged.

The same call bulk-inserts page groups and verifies exact ordered replay, then inserts the boundary or verifies the existing value. Conflict status raises the established application error and rolls back the surrounding transaction. Existing cursors do not take the new-session quota lock. Budget release remains separate and last, avoiding semantic changes to its cleanup/commit boundary. No unrelated artifact compilation occurs inside the cursor lock.

Explicit release retains two statements, one transaction, RLS ownership and idempotent deletion. PIT closure follows successful transaction completion. Expired maintenance deletion is retained; durable expiry sweep remains available. Failed/lost final commit acknowledgement continues authenticated idempotent budget cleanup and newly unretained PIT cleanup; expiry bounds uncertain durable sessions as before.

Detailed paired traces (`baseline-full-u15`, `optimized-full-u15`) retain 309/312 search final transactions, 514/519 fully correlated HTTP traces and zero dropped events. Final transaction body p50/p95 is 89.3/201.1→43.2/138.5 ms; through commit acknowledgement 100.5/213.5→54.9/164.4 ms. Cursor creation mutation-start through commit acknowledgement (n 205/207) is 63.7/136.3→28.0/93.3 ms p50/p95, but p99 worsens 173.6→208.7 ms. Continuation mutation-through-ack (n 43/45) also worsens 16.6/47.9→21.8/64.9 ms p50/p95. All commit events were present. These are single attribution samples; no uniform cursor-tail improvement is claimed.

The creation envelope begins at the advisory-lock statement (baseline) or helper invocation (optimized), includes lock waiting, subsequent mutation/budget work and commit acknowledgement, and is not a direct measurement of pure advisory-lock hold time. Continuation starts at boundary insertion/helper invocation. [Counts and critical sections](../evidence/phase-2/counts-and-stages.json) retain separate kinds rather than mixing creation-only baseline samples with all optimized helpers.

## F. Immutable artifact reuse

Migrations 0024/0027 give ordinary application roles SELECT/INSERT rather than UPDATE on revision/compilation history. Administrative repair can update content; no universal administrator-proof immutability/invalidation contract exists. Therefore skipping fresh row reads by tenant/generation/digest alone was rejected. Stored digest fields alone cannot detect changed content.

Reuse keys contain canonical freshly loaded content plus its semantic digest and interpretation compiler/schema version. Registry normalization uses its exact content/digest; artifact validation uses exact content/compiler/schema/digest. Identity and authority metadata are not cached: tenant/source/compilation/plan/generation bindings remain freshly verified. Identical pure content can safely share interpretation across tenants because no ownership metadata or authorization result enters cached values. Modified content with unchanged stored digest misses and fails validation. Activation/rollback changes fresh bindings immediately.

Each cache retains at most 64 entries, accepts at most 65,536 UTF-8 input bytes per entry, and bypasses cache for larger inputs. Python LRU protects its internal mapping across threads; duplicate concurrent misses may safely compute the same pure result. Registry output strings are immutable; compiled models are deep-copied before returning. Existing 128-entry pure compiler LRU remains unchanged and is not duplicated.

[Microbenchmark](../evidence/phase-2/cache-microbench.json): 400 interleaved cold/warm repetitions on a single-field synthetic registry, existing pure compiler LRU warm. Median thread CPU 2.296→1.184 ms (48.4% reduction); wall 2.581→1.336 ms. This is an interpretation diagnostic, not a full-search speedup claim. Saturating both 64-entry caches with maximum-size input keys measured 9,908,816 retained and 10,105,628 peak traced bytes. Serialized key ceiling is 4 MiB/cache; model/interpreter overhead is additional and entry-bounded. Cold/warm mutation, unsupported versions, cross-tenant metadata, concurrency, eviction, oversize bypass and model isolation tests are included.

## G. Connection lifetime

Normal search retains two checkouts, release one; no checkout spans engine I/O. Fewer database exchanges and cached local interpretation reduce work inside existing ownership intervals. Query compilation remains before admission to preserve invalid-request behavior. Phase 1 measured its median approximately 0.3 ms: moving it after commit would either charge invalid requests differently or require another transaction. That move was rejected; no extra transaction was added.

Search HTTP aggregate milliseconds below include first pages and continuations, with identical aggregate instrumentation in each pair. Waiting-checkout includes readiness/pre-ping and is not pure queue time. Percentiles of nested stages must not be summed into a request percentile.

|Run|SQL p50/p95|Connection hold p50/p95|Waiting checkout p50/p95|Adapter p50/p95|
|---|---:|---:|---:|---:|
|baseline2-u15|226.8/540.1|277.7/650.1|54.7/581.3|76.5/280.7|
|optimized-u15|52.7/175.9|81.4/228.3|0.0/64.3|48.1/181.5|
|baseline2-u15-r2|171.3/403.6|208.6/466.4|11.3/391.3|53.9/161.4|
|optimized-u15-r2|70.3/192.6|102.4/247.2|0.0/103.1|53.0/180.4|

Aggregate mean busy connections across the active-operation window fell 2.99→1.55 and 2.63→1.66; mean waiting-checkout occupancy 1.69→0.15 and 1.26→0.27 (the latter retains the same readiness/pre-ping limitation). PostgreSQL observer maximum application sessions remained 5. All primary request phases correlate completely: 880/880→1225/1225 and 1027/1027→1212/1212. Every captured engine/connection-overlap counter and detailed interval intersection is zero. Normal-path regression assertions retain zero canonical verification, reconstruction and canonical facets.

Release SQL remains 2, yet its HTTP p95 falls 510.2→207.7 ms and 346.5→212.2 ms in the primary pairs, consistent with reduced shared queue/ownership pressure; this is not a direct release-query optimization. All request-kind distributions, including the artifact wall-time outliers, remain in [counts-and-stages.json](../evidence/phase-2/counts-and-stages.json).

## H. Request latency

Short diagnostic complete-operation milliseconds, including required release. Primary source pairs use one process/pool 5, identical aggregate/light instrumentation, image-byte verification and unchanged harness/targets. Run order is optimized then baseline, repeated at 15 users. No process/pool change is attributed to source work.

|Run|Users|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|Frozen gates|
|---|---:|---:|---:|---:|---:|---:|---|
|baseline2-u1|1|27/27|0.87|109.0|238.2|250.3|PASS|
|optimized-u1|1|27/27|0.88|105.0|214.5|222.6|PASS|
|baseline2-u5|5|125/125|4.02|138.2|309.2|393.0|PASS|
|optimized-u5|5|128/128|4.15|100.9|246.4|428.0|PASS|
|baseline2-u15|15|460/460|7.50|702.8|2,108.8|2,904.3|FAIL|
|optimized-u15|15|629/629|10.33|269.9|809.7|1,112.4|FAIL|
|baseline2-u15-r2|15|531/531|8.67|536.9|1,410.6|1,779.1|FAIL|
|optimized-u15-r2|15|624/624|10.20|327.5|901.5|1,188.1|FAIL|

The fifteen-user direction improves in both pairs, with throughput 7.50→10.33 and 8.67→10.20 operations/s. Host pressure and baseline run variation prevent a precise causal percentage claim. At one user the difference is small and the sample only 27 operations/image. At five users p95 improves 309.2→246.4 ms while p99 worsens 393.0→428.0 ms; no uniform tail benefit is claimed. Closed-loop response time changes the operation mix and these short samples do not establish capacity or sustained tail stability.

Earlier source-stage evidence, retained separately:

|Run|Users|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|Frozen gates|
|---|---:|---:|---:|---:|---:|---:|---|
|baseline-u1|1|24/24|0.79|167.6|648.0|661.1|FAIL|
|baseline-u5|5|95/95|3.05|318.0|1,683.2|2,500.6|FAIL|
|baseline-u15|15|249/249|3.87|2,184.3|5,754.8|8,314.6|FAIL|
|control-u15-r2|15|261/261|4.21|2,052.8|4,480.3|5,868.9|FAIL|

The authority/time-only intermediate reduces first-page/no-cursor, retained and continuation SQL to 9/14/12, but its single noisy latency comparison does not isolate a reliable percentage gain. Final combined SQL counts are 6/7/8. The isolated interpretation microbenchmark supplies the cache-specific CPU evidence; no factorial full-workload speedup is assigned independently to every source edit.

Final image: `sha256:b1debec4545fac76e37d36a5aa56b7b903a50098f0896ec386d405a79f60ffd7`; 361 exact frozen paths in `optimized-source-manifest.json`. Historical baseline readiness is allowed on additive schema 0082 by the qualification shim only (`phase2_runtime.py`), with no baseline search/authority behavior patched. This avoids migration downgrades while interleaving; per-run identities/hashes record the shim. [All 20 completed runs and two setup failures](../evidence/phase-2/measurement-tables.md) include separate detailed and capture regimes. Heavy detailed total-operation p95/p99 is 1161.0/1302.0→1109.7/1365.0 ms; these samples likewise do not show a uniform tail gain and are not substituted for the primary light comparison.

## I. Per-tenant and per-query results

All results below have 100% response correctness. Every optimized fifteen-user query still fails at least one frozen tail gate; pagination is the slowest case. Tenant identifiers are declared synthetic fixtures. All other users, regimes, sample errors, HTTP correlation IDs and slowest operations remain in each `load.json` and [analysis.json](../evidence/phase-2/analysis.json); no outliers are removed. Small-case p99 is an extreme order statistic.

### Fifteen-user primary per-query comparison

|Query|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|identifier|110|1,384.6/1,789.6|140|474.3/741.6|
|moderate|94|2,011.9/2,881.6|128|722.8/1,044.2|
|broad|93|1,957.8/2,969.9|130|764.7/1,034.3|
|facets|93|2,235.9/2,521.8|124|774.2/825.1|
|pagination|70|2,904.3/3,528.8|107|1,112.4/1,341.5|

### Fifteen-user primary per-tenant comparison

|Tenant|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|pilot-focused-20261015-pars|154|1,933.7/2,521.8|211|842.2/1,066.5|
|pilot-focused-20261015-aria|153|2,359.4/2,949.8|210|775.0/1,112.4|
|pilot-focused-20261015-khaneh|153|2,160.6/2,793.6|208|825.1/1,052.8|

### Fifteen-user repeat per-query comparison

|Query|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|identifier|122|920.8/1,299.3|140|516.5/994.6|
|moderate|107|1,275.3/1,499.7|127|684.7/943.8|
|broad|110|1,353.6/1,518.4|129|698.2/948.4|
|facets|105|1,439.8/1,576.1|124|882.0/925.2|
|pagination|87|2,117.5/2,313.0|104|1,203.0/1,259.5|

### Fifteen-user repeat per-tenant comparison

|Tenant|Baseline n|Baseline p95/p99 ms|Optimized n|Optimized p95/p99 ms|
|---|---:|---:|---:|---:|
|pilot-focused-20261015-pars|176|1,335.5/2,117.5|207|901.5/1,136.5|
|pilot-focused-20261015-aria|177|1,374.0/1,518.4|209|913.0/1,204.6|
|pilot-focused-20261015-khaneh|178|1,576.1/2,242.2|208|871.4/1,180.0|

## J. Host resource conditions

Limits stay fixed (section B). The analysis uses resource samples bounded to actual operation timestamps; startup/teardown samples are retained raw but excluded from these summaries. Sampled cgroup memory is not process RSS or a worst-case cache capacity guarantee.

|Primary 15-user run|API CPU cores|API throttled s|Peak cgroup MiB|Host CPU busy %|CPU PSI some s|Swap-in/out pages|
|---|---:|---:|---:|---:|---:|---:|
|baseline2-u15|0.997|4.621|106.6|70.5|11.7|498/24178|
|optimized-u15|0.875|2.989|107.2|57.4|5.6|568/32947|
|baseline2-u15-r2|0.963|4.471|106.4|65.2|8.3|9/0|
|optimized-u15-r2|0.873|3.165|103.8|59.0|7.0|5/0|

The first primary pair includes host swapping and unequal CPU pressure, so it is not a matched host-state experiment. Repeat 2 has near-zero swap, yet host scheduling still differs. Both pairs show lower SQL/hold/wait and higher achieved throughput with the new source; neither proves that all of the latency change comes from source. Resource ceilings are not reservations, and average CPU below 1.5 cores does not rule out burst throttling or process scheduling contention.

Earlier baseline-u15 ran at 85.4% host busy, 24.325 s CPU PSI some, 0.970 s memory PSI full and 4764/11455 swap-in/out pages. It is not a clean denominator for a large speedup claim. Full tables retain CPU/memory/I/O PSI, swap, cgroup throttling and resources for every run. Capture pairs span 59.2–65.1% host CPU and 7.1–7.9 s CPU PSI, with 0–7 swapped-in and zero swapped-out pages, but still exhibit large tail variation. Detailed runs show a different host/instrumentation regime. None of this proves the cause of every historical stall.

## K. Regression results

- Initial unit selection: 24 passed, 1 failed because the new test matched explanatory text instead of `AcceptanceError`'s actual code string. Test corrected to assert the established code; application corruption rejection was already correct. Failure retained in `unit-tests-initial.log`.
- Corrected pure selection: 25 passed, 1 live test deselected; two upstream Starlette/AnyIO warnings preserved. `unit-tests.log`.
- Initial whole-package strict mypy:PASS 142 modules. Ruff production/new tests/migration/campaign:PASS.
- Initial live selection: 65 passed, 3 optional real-broker skips, 1 failed new SQL-count test because its size 10 exceeded the fixture maximum 4. Corrected size 4; application rejection was correct. `focused-initial.log` preserves the failure.
- Corrected/expanded live gate: 18 passed, including exact SQL counts, both temporal boundaries for POST/GET, quota across credentials and concurrent requests, expiry cleanup, indexed activation/rollback, lost commit acknowledgement and PIT cleanup, slow-capture privacy and two complete 0081→0082→0081 migration round trips. No existing schema/RLS/ACL inventory changes; helper invoker/volatile/private semantics pass. `focused-final.log`.
- Completion static gate:whole-package strict mypy 142 modules PASS, Ruff PASS, 369 Python files format PASS including all new qualification helpers. Final pure diagnostic/cache/privacy selection 14 PASS/2 upstream warnings (1.53 s). Logs: `mypy-completion.log`, `ruff-completion.log`, `format-completion.log`, `completion-unit-tests.log`. Production source remained frozen throughout measurements; only analysis/audit helpers were refined after workloads stopped. No assertions were removed or relaxed.
- Full stabilized-source repository regression: **1317 passed, 3 skipped, 11 warnings, exit 0**,2987.48 s. Skips are the optional real-broker tests. Runtime dependencies were healthy; source/tests/migrations were mounted at exact frozen bytes over the unchanged dependency image. Host output controllers ended 143 while the same test container continued; logs/wait were reattached without restarting the suite. Complete output is `full-suite-container-r2.log`; `full-suite-result.json` records the exact command, exit and controller note. Partial captures remain preserved. Final actual-image authenticated workloads separately verify baked manifest bytes.

## L. Failed or rejected optimizations and observability

- No ID/digest-only row cache: administrative modification must still fail closed.
- No new compiler cache: existing pure compiler LRU retained.
- No extra transaction for submillisecond query construction; no pool enlargement.
- Authority-only p95 improvement remains a single noisy sample; it is not accepted as a precise percentage benefit.
- Two control-benchmark setup attempts rejected host/image manifest mismatch before load. While development continued, host bytes no longer matched the independently built intermediate image. Both failures are preserved; the corrected harness verifies actual baked container bytes against its manifest rather than asserting a moving host checkout identifies that older image. No traffic occurred in failed attempts.

`SEARCH_SLOW_REQUEST_MS=0` leaves new capture disabled by default. When enabled, at most 32 SQL hashes/PIDs per request, 64 slow records per process and 10-minute in-memory retention are enforced; old records expire on heartbeat/access. SQL parameters and printable SQL are excluded. Existing phase metrics provide checkout/hold/SQL/adapter/transaction timings; checkout duration includes pre-ping and is explicitly not pure queue latency. One-second loop-lag sample and threshold-only bounded CPU-pressure reads add scheduling context without continuous detailed traces. Container logs retain existing bounded rotation; no public diagnostic endpoint was added. Privacy/bounds unit and live integration checks pass. An additional 2000-pair isolated probe measures median SQL-capture CPU 0.022→0.072 ms for ten statements and median threshold-only pressure CPU 0.213 ms (`slow-capture-microbench.json`); it excludes DB/logging cost. The macro capture-off/on pairs disable aggregate diagnostics in both runs, so turning slow capture on includes its full activation cost from that default. Common external observer/runtime sampling remains declared; these are not uninstrumented production capacity runs. The first two off→on pairs worsen p95 by 14.1% and 32.4%; the reversed on→off pair instead favors on by 11.6%. Off-mode p95 itself varies 838.7–1205.1 ms, more than the individual observed pair deltas. Thus the end-to-end tail cost is **inconclusive**, not certified negligible. Isolated capture work is small, but these samples do not establish an enabled-mode tail-cost ceiling. Retain default-off and enable for bounded diagnostic windows; no always-on deployment recommendation follows.

The six exact same-image comparisons below keep aggregate diagnostics disabled. Order:off 1→on 1→off 2→on 2→on 3→off 3. The bounded reverse pair was added because both original on runs had slower tails; commands and rationale are retained in `capture-reverse-campaign.json`.

|Run|Users|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|Frozen gates|
|---|---:|---:|---:|---:|---:|---:|---|
|optimized-capture-off-u15|15|599/599|9.80|380.6|998.8|1,296.8|FAIL|
|optimized-capture-on-u15|15|570/570|9.35|436.4|1,140.1|1,488.4|FAIL|
|optimized-capture-off-u15-r2|15|625/625|10.24|305.2|838.7|1,030.4|FAIL|
|optimized-capture-on-u15-r2|15|594/594|9.67|382.9|1,110.1|1,371.2|FAIL|
|optimized-capture-on-u15-r3|15|588/588|9.56|378.0|1,065.3|1,260.1|FAIL|
|optimized-capture-off-u15-r3|15|558/558|9.17|482.8|1,205.1|1,634.9|FAIL|

API mean CPU is approximately 0.9 core in all six windows, without a stable enablement penalty distinguishable from this run variation. Capture-on logs contain 213/203/193 threshold records, each>=400 ms, maximum 8 SQL hashes/PIDs per event; capture-off logs contain zero. Successful release records correctly use HTTP 204. In-memory storage remains 64 records/10 minutes; existing Compose log rotation is 10 MiB×3. [Capture field/threshold audit](../evidence/phase-2/capture-summary.json) and privacy/bounds tests distinguish rotated log output from the ring size. Aggregate-off occupancy and timing fields are labeled not captured rather than fabricated as zero.

## M. Context7 findings

[Consultation notes](../evidence/phase-2/context7-notes.md). One PostgreSQL 17 resolve and one narrow query confirmed VOLATILE internal snapshots after advisory locking, READ COMMITTED visibility, explicit search path and invoker/RLS semantics. Phase 1 SQLAlchemy connection lifetime findings reused. No dependency changes or broad documentation retrieval.

## N. Remaining bottlenecks

Fewer exchanges materially reduce hot-path work, but optimized 15-user p95 809.7–901.5/p99 1112.4–1188.1 ms still exceed 400/800 ms. Search HTTP SQL p95 175.9–192.6 ms, hold 228.3–247.2 ms, waiting-checkout 64.3–103.1 ms and adapter 180.4–181.5 ms remain. These are overlapping/nested distributions, not additive operation-percentile components. Repeat 2 loop-lag p95/p99 130.8/186.3 ms and measured quota throttling support continued process/scheduling investigation without proving a single stall mechanism.

Pagination remains worst: optimized case p95 1112.4/1203.0 ms versus baseline 2904.3/2117.5 ms. Explicit release still costs separate live authentication plus owned deletion and contributes 207.7–212.2 ms HTTP p95 under this load. A new authentication/release RPC was not justified by the remaining one-exchange opportunity after the larger safe consolidation; it is not called a theoretical minimum. Single detailed continuation mutation timings regress and creation p99 worsens; retain these for follow-up rather than claiming all cursor stages improved.

Cache churn across many distinct configurations and per-process cache duplication beyond these three fixture tenants remain capacity questions. Enabled slow-capture tail cost is unresolved within observed run variation; default-off is retained. Protocol packet counts, exact pure lock-hold time and every historical isolated stall cause are not established. No pool growth, extra transaction, authority cache, canonical reconstruction or consistency relaxation was used to conceal these limits.

## O. Phase 3 handoff

Do not adopt deployment tuning in Phase 2. After this source/image freeze, retain 1 process/pool 5 as the reference, then run a controlled combined-budget 4 pair: 1 process/pool 4 versus 2 processes/pool 2 each. Follow with combined-budget 6 pair: 1 process/pool 6 versus 2 processes/pool 3 each, only after accounting for worker/control sessions under max_connections 64. This separates process execution from total-connection changes without an experimental uneven 2+3 allocator. Keep API 1.5 CPU/768 MiB, zero overflow, existing timeouts/pre-ping and all other service/driver limits fixed initially. Repeat/interleave and inspect actual per-process/backend maxima, memory, restart/health behavior and uneven pool use, together with complete-operation and tenant/query tails. Default/configuration changes belong to Phase 3. Use frozen optimized image b1debec and schema 0082, same three 5K tenants/five cases/one-second think time, exact response assertions and unchanged 400/800 ms targets. Start with the 15-user pagination/release tail, distinguish pure queue from readiness/pre-ping in detailed samples, and retain per-case/tenant results and host CPU PSI/throttling. Source pairs show fewer held intervals while one-process tails still fail, which supports process-vs-budget isolation rather than a blind larger pool. Slow capture stays off for primary throughput runs and is declared separately when used for attribution; Phase 4 mixed indexing and Phase 5 sustained 30-minute run remain separate.

## P. Worktree preservation

Inherited Phase 1 evidence, qualification helpers and report contents are preserved. TASKS/PROGRESS receive appended Phase 2 entries; their original bytes are separately recorded and checked as prefixes. No branch reset, stash, commit, push, production infrastructure change, canonical mutation, Kafka rebuild or final deployment selection was requested or performed. Owned isolated regression resources were removed after the passing suite. Qualified local pilot migration 0081→0082 preserved all 12 retained tenant catalogs/head sums, 1,174,302 outbox, 1,174,557 fanout, 233,770 index-work, 2,582,629 transport and 19 compilation rows plus 19 registry revision rows exactly (`retained-before-upgrade.json`, `retained-after-upgrade.json`). Authenticated synthetic search leases/sessions use normal cleanup. Final read-only audit PASS (`final-verification.json`): all 361 frozen optimized manifest paths match, every inherited file hash/prefix is preserved, canonical/work/config inventories match exactly, schema 0082/PostgreSQL 17.9, all 10 audited tables retain forced RLS, helper remains invoker/VOLATILE, indexed sessions 0, request leases 0 and other open client transactions 0. Only healthy retained PostgreSQL/OpenSearch/Kafka remain, with their original image/resource limits; all temporary APIs, observers and drivers stopped. Phase 3/4/5 were not started.
