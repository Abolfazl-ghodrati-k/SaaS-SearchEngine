# Phase 3.7 — Final performance qualification and baseline freeze

Date: 20 October 2026. Evidence timestamps are UTC. Evidence root: [phase-3.7](../evidence/phase-3.7/). **ENGINEERING COMPLETE — PERFORMANCE FAIL.** Correctness/security gates pass for the selected unchanged implementation; commercial performance readiness remains unqualified. No Phase 4 implementation began.

## A. Executive summary

The bounded first-page hits/facets fusion hypothesis was investigated and **unconditional fusion rejected**. Representative live searches are compatible at the same PIT, but fusing independently bounded response bodies changes the resource/failure boundary. The unchanged production implementation is selected. No new optimization campaign or Phase 4 implementation is authorized by this report.

Engineering: **COMPLETE** after the bounded investigation, final gates, preservation audit and local checkpoint. Correctness/security: **PASS** for unchanged selected source, with fresh focused/static checks and historical full-suite reuse explicitly distinguished. Performance: **FAIL**. Native measurements completed **2323/2323** correct operations; the separate WAL diagnostic completed **26** correctly. The unresolved historical PostgreSQL WAL durability tail remains a release risk. Next milestone is Phase 4 architecture review using the dependency handoff, not a commercial certification.

## B. Starting baseline

Clean `main` at **7e67e9665092c2a74fa2f1b23cb7a82df23a2bbb**, the final Phase 3.6 documentation/evidence commit. Implementation checkpoint **6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67**. Starting HEAD is deliberately distinguished from that implementation checkpoint.

[Starting manifest](../evidence/phase-3.7/starting-baseline.json) verifies all **364** frozen paths against the host, committed HEAD and actual bytes in both local images:

- Selected historically full-suite-tested and performance-measured image: `sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e`.
- Independent Phase 3.6 rebuild: `sha256:c5960194e50019423178c20cf6afe68f514ae607b741126cac9c5180604f347e`. Matching source is verified; this rebuild is not substituted for the selected image or independently performance-qualified.

Live PostgreSQL 17.9/schema **0083**. Native command: `uvicorn search_platform.main:app --host 0.0.0.0 --port 8000 --workers 2 --limit-concurrency 128 --no-access-log`. Pool three per worker, six API connections, overflow zero; pre-ping and deadlines retained. API 1.5 CPU/768MiB, PostgreSQL 1.25 CPU/1GiB/max_connections64, OpenSearch 2 CPU/3GiB/1GiB JVM, Kafka 1 CPU/1.5GiB, driver 0.5 CPU/512MiB, observer 0.25 CPU/256MiB. Docker inspection and per-run manifests verify actual deployment rather than relying on tags.

Fresh read-only [500](../evidence/phase-3.7/coverage-n500.json) and [5K](../evidence/phase-3.7/coverage-n5000.json) full scans pass for all three tenants each, with canonical/materialization hashes and full indexed document identity/version/content matching and stable before/after boundaries. Eligibility is measured at the scan time, not assumed permanent. This reuses the existing scanner and does not claim a new independent dependency-assembly audit. No retained catalog SQL/OpenSearch write or validity repair occurred. Normal authenticated cursor/admission writes and ephemeral read contexts retain their ordinary lifecycle. Exact dataset/generation identities and expiry bounds are in the coverage files. The frozen five-case workload, release requirement, one-second think time and original 400/800ms/99% gates are preserved.

## C. Remaining OpenSearch cost analysis

`src/search_platform/search/indexed.py:run` creates a PIT, submits hits with `track_total_hits=true`, validates exact totals (`relation=eq`), and calls `_facets` when no durable snapshot exists. `_facets` enumerates up to four independent composite facets per response, with independent after_key boundaries and up to 250 buckets per page. It performs a terminal request whenever a nonempty batch returns after_key; it cannot assume that first-batch buckets exhaust the facet domain.

The fresh [fusion probe](../evidence/phase-3.7/fusion-probe.json), captured from the real application adapter, observes four first-page calls in each retained 5K tenant: PIT creation; hits **including exact totals**; initial source/category facet batch; terminal enumeration. There is no separate total-hit request. Composite continuation is not a second PIT or a canonical verification call. Historical correlated traces in Phase 3.5 distinguish these roles and retain engine took versus adapter wall time.

The existing durable facet snapshot gives ordinary first/continuation/release **4/1/1 = 6** actual calls; continuation facets are not recomputed when the bounded snapshot is eligible. Large/multiple facet domains can require more first-page batches. Grouped paths have separate group-total/representative execution and are not silently treated as ordinary hit searches.

## D. Search/facet fusion investigation

The diagnostic captures requests in memory without persisting PIT IDs, payloads or credentials, then replays the exact hit query plus the initial aggregation definitions at the **same PIT and frozen query/time**. All three tenants and all nine replay responses preserve hits, exact total and initial aggregation objects. Normal separate hit responses are approximately 46.5KB, initial facets 856B and terminal facets 506B; the fused JSON re-encoding is approximately 54.8KB (a Python re-encoding size, not a wire-byte comparison). Short fused adapter timings are retained as diagnostics only, not an operation-speedup estimate.

The production `_json` limit is `min(search_batch_bytes, search_memory_bytes // 64)` = **2,097,152 bytes** under selected settings. The diagnostic exercises the **actual streaming adapter guard** with controlled synthetic JSON: independent 1,258,393B and 1,258,401B responses both pass, but their 2,516,719B fusion fails `ENGINE_RESPONSE_BYTE_LIMIT`. This is a transport-boundary counterexample, not a claim that the retained 5K catalog produced that oversized response or a complete rich-catalog validity proof.

Decision: reject **unconditional** first-page fusion within this bounded phase because it has no established combined-response eligibility proof or equivalently bounded fallback/deadline contract. This does not establish that all possible conditional fusion designs are impossible. Doubling the response/memory budget violates the frozen limits; blindly retrying hits/facets separately after a large/failed fused response adds work and changes deadline/cancellation behavior without demonstrated safety or benefit. Neither is retained. No redundant complete control/candidate campaign is run after targeted rejection, as allowed by task 3.7.6.

| Question | Finding / limit |
|---|---|
| Can hits + initial facets share a request? | Yes in all three representative live probes. |
| Exact totals? | Already part of hits; fusion does not remove a separate total request. |
| Complete facet enumeration? | Subsequent independent after_key/terminal batches remain necessary. No approximate terms/cardinality substitute. |
| Nested/root counts? | Existing `facet_aggregation` uses nested eligible filters and reverse_nested item counts. A safe future design must reuse those definitions and all parser limits; representative source/category probes do not freshly qualify every nested/grouped variant. |
| Failure behavior? | Existing whole API result already fails closed on invalid facets/shards. Fusing also couples previously separate streamed byte budgets and engine request deadlines. |
| All shards / timeout? | Retain `allow_partial_search_results=false`, `timed_out=false` and `complete_shards`; a combined request cannot relax any check. |
| PIT / time / suppression / bindings? | Probe checks identical PIT/query; production fingerprint/config/generation/security binding stays unchanged. |
| Memory / response / CPU? | Small normal responses fit; combined worst-case allocation/engine CPU benefit has not been proved. No memory or engine-CPU improvement claim. |
| Cancellation / cleanup? | Existing public path and finally/owned release remain unchanged; no speculative retry lifecycle introduced. |
| Actual concurrent improvement? | Not established; no retained candidate. Fewer potential calls alone is insufficient. |

Official [OpenSearch composite documentation](https://docs.opensearch.org/latest/aggregations/bucket/composite/) explains after_key pagination; [aggregation documentation](https://docs.opensearch.org/latest/opensearch/aggregations/) describes search aggregation execution. These are rolling documentation, not falsely version-pinned 3.8 guarantees. Actual installed 3.8 execution above supplies the version-specific compatibility check.

## E. Production source changes

**None.** No schema, dependency, public API, compiled contract, image or runtime resource change is retained. Added files are bounded diagnostic/reproduction/analysis helpers, sanitized evidence, this report, the handoff and appended task/progress records. The Phase 3.5 exact durable facet snapshot is untouched. No global cache, canonical product verification, authority cache or extra infrastructure is introduced.

## F. PostgreSQL durability monitoring

Historical 6,280.8ms operation and sampled COMMIT/WalSync waits remain in Phase 3.5/3.6. The exact physical storage/VM cause remains unknown. Fresh before/after snapshots preserve fsync, synchronous_commit, full_page_writes, fdatasync, existing WAL/I/O timing, WAL/write/sync/checkpointer statistics, scoped backend activity, host/container PSI and throttling. Counters are bounding cumulative observations; observer/healthcheck/background work prevents assigning them to individual requests.

Normal native runs disable aggregate/detailed/slow-request capture. A separate 30-second one-user diagnostic enables existing bounded capture and timeline correlation. It retains logical operation identity, request IDs, API PIDs, commit and adapter envelopes, sampled backend waits and available counters. Fast detailed traces cannot uniquely join a backend PID; threshold capture carries backend IDs when it fires. No absence of stalls proves elimination. No durability setting or required transaction boundary is changed.

Fresh diagnostic: 26/26 correct operations; 51 correlated HTTP requests; commit p50/p95/max 3.83/10.57/21.50ms; 0 sampled WalSync/WalWrite states; 0 threshold capture records. [WAL diagnosis](../evidence/phase-3.7/wal-diagnosis.json) retains every operation/request, API PID, commit interval, request counts and bounding WAL/checkpointer deltas. Sampled waits and commit envelopes do not establish a physical storage cause. The historical multi-second COMMIT/WalSync stall did **not reproduce** in the separate diagnostic: maximum observed commit envelope was 21.50ms and operation maximum 303.2ms. This is non-reproduction, not elimination of the risk.

## G. Correctness and security

The selected implementation keeps PostgreSQL canonical and Kafka/outbox propagation intact. Search remains indexed-first only under explicit qualification opt-in; no normal deployment cutover. Both live authentication/generation/security/policy checks, forced RLS, credential rotation and immediate revocation retain their exact source. PIT/frozen time/config/query/security-bound durable owner state, replay, fixed expiry, limits and authenticated explicit release are unchanged. No connection is held during OpenSearch I/O. Fresh focused tests pass, including the 17-statement/five-transaction complete-operation contract and failure cleanup. See N for exact counts/commands; the historical full suite is explicitly reused.

## H. Native 15-user benchmark

|Run|Seconds|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|All original gates|
|---|---:|---:|---:|---:|---:|---:|---|
|native-n5000-u15|120|1368/1368|11.30|197.7|842.2|1312.7|FAIL|

Native production entrypoint, capture off, 120 seconds, original three eligible 5K tenants/five cases/one-second think time and authenticated releases. Every query/tenant/tenant×query gate and every sample is preserved in [cohort/resource tables](../evidence/phase-3.7/cohort-and-resource-tables.md), [analysis](../evidence/phase-3.7/analysis.json) and the raw run. This is a selected-source status measurement, not a matched source regression comparison.

|Query|Operations|p95 ms|p99 ms|Gate|
|---|---:|---:|---:|---|
|broad|280|683.8|1316.5|FAIL|
|facets|269|780.3|1311.1|FAIL|
|identifier|298|499.5|827.4|FAIL|
|moderate|279|843.6|1222.4|FAIL|
|pagination|242|1209.0|1574.9|FAIL|

First/continuation/release HTTP distributions are separate in the raw summary and analysis. Native internal SQL, commit, engine-took and pool-wait spans are unavailable, not zero. Detailed values come only from the separate diagnostic in F.


|Service|Mean CPU cores|Throttled seconds|Sampled peak MiB|
|---|---:|---:|---:|
|api|1.011|31.042|220.5|
|postgres|0.240|0.356|1018.4|
|opensearch|0.348|0.076|2107.7|
|kafka|0.381|36.751|599.1|
|phase1-driver|0.119|2.791|89.6|

Resource values are sampled-window observations, not reservations or worst-case capacity guarantees. CPU throttling and host PSI are retained; this unchanged-source/unpaired measurement cannot establish a precise cause for the difference from historical windows.

## I. Small-catalog results

|Run|Seconds|Correct/attempted|Ops/s|p50 ms|p95 ms|p99 ms|All original gates|
|---|---:|---:|---:|---:|---:|---:|---|
|native-n500-u1|60|53/53|0.88|106.5|233.4|338.7|PASS|
|native-n500-u5|60|255/255|4.18|124.8|306.2|471.0|FAIL|
|native-n500-u15|60|647/647|10.57|266.6|769.1|1036.1|FAIL|

Existing eligible 500-product-per-tenant fixture, native production entrypoint/capture off, 60 seconds each. Aggregate-only success cannot replace the full cohort gate; the five-user run fails a required cohort despite aggregate 306.2/471.0ms. All cohorts and raw samples remain in the linked tables. Historical Phase 3.5 final 500/u1 p95/p99 was 203.6/1168.0ms (repeat 187.1/280.1ms, still cohort FAIL), u5 was 222.6/334.7ms PASS, u15 was 543.2/812.9ms FAIL. These are unpaired windows and different durations; no causal speedup/regression or stable per-cohort tail claim follows. No new paired campaign is justified without a source change or a concrete new hypothesis.

## J. Controlled before/after comparison

No production candidate retained after the targeted response-boundary rejection. Therefore no matched 120-second control/candidate pairs, speedup estimate or candidate CPU/tail benefit is claimed. Representative replay compatibility and response-boundary evidence are in D. New selected-source measurements remain separately labeled from historical controls.

## K. Failed experiments

Unconditional fusion rejected on the response-budget boundary; terminal bucket enumeration cannot be removed merely because the first batch is small. Widened limits and speculative retries are not retained. The synthetic adapter rejection is an expected diagnostic result, not a fresh product regression. An initial controller preparation used unavailable `python` before creating scripts; it ran no database/load action and was corrected to the existing `.venv/bin/python`. Historical failed experiments and benchmark samples are preserved.

## L. Final performance qualification

**ENGINEERING COMPLETE — PERFORMANCE FAIL.** Fresh 5K/15-user complete-operation p95 and p99 fail the original 400/800ms limits, as do required query/tenant cohorts. Success and correctness remain 100% in these bounded windows. 500/u1 passes, 500/u5 and 500/u15 fail the full original gates. There is no replacement 500ms criterion. Best selected configuration remains historically tested 31379c6, schema 0083, two workers × pool 3, overflow 0 and unchanged quotas. No alternate configuration or untested rebuild is promoted.

The bounded engineering campaign is closed. Correctness/security qualification, engineering completion, unresolved storage risk and product readiness are separate: commercial performance readiness remains **NOT QUALIFIED**. Phase 4 architecture may proceed with this risk recorded, but no routing/database implementation is part of this phase.

## M. Remaining risks

Required authority/commit exchanges, exact first-page enumeration, adapter/response processing and shared quota/host scheduling remain. In five separately instrumented one-user pagination operations, exclusive mean contributions were server residual 67.8ms, SQL 48.1ms, other engine adapter 43.2ms, commit 24.8ms, facet adapter 23.9ms, client/assertion residual 16.1ms and pure pool queue 0.13ms. Residuals include scheduling/pre-ping/runtime/transport; they are not measured pure Python CPU. These are partitioned means from the separate diagnostic, not summed percentile components or a 15-user bottleneck attribution. The 15-user 5K native resource window observed API 1.011 mean CPU cores with 31.04s of cgroup throttling, host 75.1% busy and 22.94s CPU PSI some across 114.44 sampled seconds. Burst quota/host pressure is material evidence of scheduling constraints, not proof of a unique root cause; API memory sampled peak 220.5 MiB did not establish memory-cap exhaustion. The higher host pressure than historical native windows makes an unpaired causal source-regression claim unjustified. PostgreSQL sampled peak memory was 1,018.4 MiB under its 1 GiB ceiling; the memory-cap event counter did not increase and no OOM event was observed in that native window. This is cgroup memory, not a measurement of database working-set demand. No limit was raised. PostgreSQL durability-tail recurrence and exact physical cause remain unresolved. Native runs do not expose internal SQL/stage spans: those values are unavailable, not zero, and separate diagnostics/tests address them. Short small-catalog per-cohort p99s are extreme samples, not stable sustained-tail confidence. No mixed indexing/import fairness or future tenant-database performance isolation is established. Before commercial release requalify every original aggregate/cohort gate, long-lived cursor/security/durability behavior, eligible catalog validity and separately approved mixed-load/operational recovery conditions.

## N. Full regression gate

Fresh focused selected-source result: **88 passed, 2 warnings in 318.26s (0:05:18)**, exit 0. Exact command, image/environment, elapsed time, warnings and output are in [focused result](../evidence/phase-3.7/focused-tests-result.json), `focused-configuration.json` and `focused-tests.log`. This is the established focused probe role, not a full-suite runner. No production/shared-test changes were retained, so a fresh full suite is not required; historical **1337 passed / 3 skipped / 16 warnings / exit 0** from the established isolated full-suite roles is reused. It is not represented as a fresh run. All 364 source/test/migration paths match the selected immutable image; exact image identity retains the tested dependency runtime, and unchanged lock/build inputs are separately hashed in `build-runtime-inputs.json`.

Fresh Ruff source/tests/migrations/newhelpers PASS, Ruff format PASS, strict mypy PASS and Alembic head 0083 PASS. Exact commands/results/logs: `ruff-result.json`, `format-result.json`, `mypy-result.json`, `migration-heads-result.json`. No schema change needed a new migration round-trip. The historical full-suite isolated Compose roles remain the required replay harness if future production/shared contracts change; no under-resourced focused-probe full suite was run.

## O. Reproducible baseline

The source manifest, image identities/versions, schema, resource/runtime settings, dataset coverage, workload hash, campaign plan, per-run commands and raw outputs are under phase-3.7. Private runtime environments/state are required locally and remain ignored. Both image IDs are local-only, not portable registry references. Dockerfile/uv.lock and Phase 3.6 committed-source rebuild instructions remain the build authority. Rebuilt bytes need their own qualification before promotion.

Replay from repository root, after fresh eligible coverage and image/schema verification, using a new unused label:

```sh
PYTHONPATH=. .venv/bin/python docs/architecture/kafka-search-migration/evidence/phase-3.7/reproduce.py \
  --label replay-unique --image sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e \
  --source-manifest docs/architecture/kafka-search-migration/evidence/phase-3.7/source-manifest.json \
  --schema 0083 --pools 3,3 --count 5000 --users 15 --seconds 120 --production --no-aggregate
```

The evidence helper refuses existing output labels; the campaign orchestrator is a single-use recorded plan. Do not replay over these historical outputs. Native capture-off metrics must stay distinct from the diagnostic factory. No broad matrix, larger catalogs or Phase 4 code belongs to this replay.

## P. Database-per-tenant handoff

[Handoff](../DATABASE-PER-TENANT-HANDOFF.md) maps the actual authentication/RLS, canonical/receipt/outbox/fanout, Kafka, generation/rollback, cursor/admission, worker/reconciliation, pool/migration/provisioning and backup/relocation dependencies. It identifies transactions that would cross a naive split, and recommends invariant/placement decisions before routing code. Canonical mutations/outbox remain atomic; cross-database dual commits cannot preserve that by assumption. Separate databases on one instance share CPU/WAL/memory/disk. No Phase 4 implementation began.

## Q. Git and worktree preservation

Starting worktree was clean on main. The final audit confirms preserved original ledger prefixes, unchanged production/shared-test/build/runtime inputs, retained catalog/head/work/config/generation inventories, 10 forced-RLS tables, schema 0083, zero sessions/leases/other client transactions and only the original three healthy services running. The scoped known-secret/JWT/private-key scan found no matches; it is not proof against unknown secret formats.

Reviewed new helpers, report/handoff, appended ledgers and sanitized evidence are checkpointed locally. `evidence/phase-3.7/checkpoint-paths.json` records exact staged paths; `closing-checkpoint.json` records the resulting implementation/evidence commit SHA and final source identity. The staged whitespace check returned exit 2 for preserved raw Docker log trailing spaces and a generated table blank line; `staged-whitespace-check.txt` retains the warnings. This is separate from the passing Ruff/format checks. Historical/raw measurement bytes were not normalized. The later closing-record commit is discoverable with `git log` and reported to the user; a commit cannot embed its own SHA. No push, branch switch, reset, blind staging, historical evidence deletion or retained fixture repair occurred. Private environments, token-bearing fixture state, `.runtime`, caches and customer payloads remain excluded.
