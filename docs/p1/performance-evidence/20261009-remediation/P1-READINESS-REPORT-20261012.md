# P1 remediation readiness report — qualification incomplete

Status checked 12 October 2026, approximately 09:23 Asia/Tehran. This reports all completed and outstanding work; it is not the final successful qualification report. **P1 is not ready under the declared performance requirements. Performance issues remain unresolved.** Search hot-path profiling has been performed, but profiling completion does not establish P1 readiness.

## A. Executive result

The exact scalable path, bounded canonical verification, adaptive candidate retrieval, cursor/admission controls and several PostgreSQL/application/worker fixes are implemented. Individual SQL and codec measurements improved substantially. No completed frozen catalog workload campaign qualifies against p95 <400 ms, p99 <800 ms and success ≥99%. The newest serving build still requires fresh workload qualification. The scalable path remains disabled by default; the separate experimental API is enabled for qualification.

## B. Confirmed root causes

Measured causes include repeated canonical dependency lookups, offer JSON lookups that do not obtain the intended indexed plan under forced RLS, FIFO outbox sorting, repeated Python decoding/validation, pool checkout delay under load, projection/fanout backlog and whole-match cursor reconstruction. At 5K, continuation verification processed all 5,000 rows per page and dominated handler time. Exact totals/facets remain global operations. No single remaining cause has been proven sufficient to explain every failure; engine create/delete acknowledgement delays also affect full-suite setup and cleanup.

## C. Context7 usage

The retained experiment ledger records selective PostgreSQL 17 index/RLS/generated-column documentation, SQLAlchemy 2.0 Core streaming/result partition guidance, Psycopg JSON decoder configuration, Pydantic adapter reuse/JSON decoding, and OpenSearch PIT/search_after/Profile/Bulk metadata documentation. Installed runtime: Python 3.12.13, PostgreSQL 17.9, OpenSearch 3.8.0, SQLAlchemy 2.0.52, Psycopg 3.3.5, Pydantic 2.13.5/core 2.46.5, FastAPI 0.141.1, Starlette 1.6.0, HTTPX 0.28.1 and pytest 9.1.1. The engine adapter uses HTTPX; no OpenSearch Python SDK is installed. Installed interfaces and real integrations supplied compatibility evidence where documentation was not version pinned. See [experiment ledger](docs/p1/performance-evidence/20261009-remediation/EXPERIMENTS.md).

## D. PostgreSQL optimization

Implemented bounded dependency proof queries, runnable queue/readiness indexes and predicates, generated canonical offer lookup columns with ordinary indexes, and bounded inventory identity lookups. Forced RLS and canonical JSON remain intact. A retained bounded dependency diagnostic measured 143.827 →13.220 ms. Persistent schema 0069 offer lookup diagnostics performed 36 timed queries and 18 strict evidence comparisons across three tenants: median client times Pars 155.40 →3.77 ms, Aria 297.56 →6.13 ms, Khaneh 224.74 →4.32 ms. These are SQL diagnostics during preparation, not end-to-end latency qualification. See [persistent lookup assessment](docs/p1/performance-evidence/20261009-remediation/projection-lookup-persistent-v28d-assessment.json).

## E. Canonical verification optimization

Bounded proof batches, combined catalog/visibility evidence, fewer client round trips and explicit streaming limits are implemented. An earlier 100-row diagnostic reduced median proof client time 259.83 →216.94 ms and trips 5 →1. These measurements cover different scopes and cannot be multiplied or added into a claimed request speedup. Continuation reconstruction still performs full-match verification. No verification, tenant fence or exact metadata guarantee has been removed.

## F. FastAPI and Python optimization

Implemented cached mutation TypeAdapters, measured database/candidate JSON decoders, deferred unused group-key hashing and reduced repeated worker validation/reads. Eleven real bounded engine bodies containing 4,995 candidates retained strict types and float bits; codec medians were 461.05 →307.36 ms. Field assembly savings were approximately 21–33 ms per 5K rows. These are component measurements. No fresh full-workload improvement for the latest build is yet claimed.

## G. OpenSearch optimization

Candidate retrieval uses deterministic PIT ordering, frozen date math, bounded wire reads, adaptive page filling and shrinking retries. Engine structure, ownership, aliases and complete response evidence remain checked. Earlier adaptive 5K diagnostics found engine batch 500/proof batch 100 best among the tested grid; larger batches incurred byte retries. Expanded first-fetch/batch experiments are prepared, but actual 50K measurements are pending. No cluster-level throughput pass is claimed.

## H. Cursor and pagination

Private bounded spools/snapshots, signed cursor offsets, generation fences, forced source RLS, source/global durable admission, explicit memory/storage/execution errors, release and nonrenewable expiry are implemented. Default lifetime remains 120 seconds. Explicit 1,800-second qualification completed all three 5K traversals: 100 pages each, all 5,000 rows, independent PostgreSQL membership/title/total/facet/order/generation checks. Traversals took 384.58–392.32 seconds; page p95 was 4,341.98–4,587.93 ms. Earlier default-120-second traversals expired safely before completion. See [pagination assessment](docs/p1/performance-evidence/20261009-remediation/s5000-exact-v22-ttl1800-assessment.json).

## I. Ingestion and worker performance

All three extensions to 50K products completed through public durable APIs: 225,000 accepted records per tenant, 675,000 total, zero rejected. Invocation duration was 44,492.95 seconds with tests, diagnostics and rollout contention; it is not isolated ingestion throughput. FIFO/indexed lookup and worker batching/readiness fixes are active. Sixteen retained normal leased propagation jobs succeeded; warm median fanout/projection processing was 29.14/93.83 ms in that diagnostic. A fresh 48-claim reconciliation diagnostic completed with no captured exceptions, but it did not clear or resolve historical quarantines. Propagation remains incomplete.

## J. Generation performance

Three-tenant 5K rebuild/activation/rollback checks completed with exact prior ranking restoration and other tenants preserved. Functional invocation durations were approximately 944/1,049/1,104 seconds, overlapping independent work; these do not qualify isolated configuration-change latency. A 50K rebuild/rollback campaign and same-catalog ranking reference remain pending.

## K. Docker resource configuration

Latest read-only inspection verified experimental API and inspected workers healthy on immutable v28d. Experimental API: 2 CPU/768 MiB/pool 5. Projection: 1 CPU/256 MiB; two indexers: 0.5 CPU/256 MiB each; reconciliation and snapshot application: 0.25 CPU/256 MiB each; ingestion: 0.5 CPU/256 MiB. Retained rollout evidence preserves PostgreSQL 1.5 CPU/1 GiB and OpenSearch 2 CPU/3 GiB with 1 GiB heap. Serving caps stayed unchanged through the latest rollout. The regular API is intentionally paused and its health status is unhealthy while paused. This is an experimental local environment, not an available customer deployment.

## L. 500-product qualification

The retained optimized S1 target completed 361/361 operations successfully, but operation p95/p99 were 3,040.94/5,024.29 ms; HTTP p95/p99 were 2,400.87/3,528.33 ms. All 13 campaign profiles failed at least one frozen gate. The successful operation rate of 5.798/s is observed throughput, not throughput qualified against the latency gates. Later SQL fixes require a fresh paired workload measurement.

## M. 5,000-product qualification

The retained frozen S2 target completed 40/109 operations successfully: 36.70%; operation p95/p99 16,843.11/17,788.74 ms; HTTP p95/p99 13,329.89/15,010.99 ms. Successful operation rate 0.610/s. All 13 profiles failed. Subsequent serial correctness/pagination campaigns supply useful semantic evidence but do not qualify concurrency or latency. See [frozen S2 assessment](docs/p1/performance-evidence/20261009-remediation/s5000-scalable-v21b-frozen-assessment.json).

## N. 50,000-product qualification

Canonical active products are 50,000 for every tenant. Latest observed currently visible coverage: Pars 17,699 (35.40%), Aria 12,936 (25.87%), Khaneh 6,795 (13.59%). The original 12-hour observer timed out; that failure is retained. A fresh observer is running after worker restoration. There is no complete 50K broad-search, full-pagination, concurrency, mutation or generation performance result yet. Ingestion completion is not search readiness.

## O. Query selectivity analysis

Actual 1K and 5K broad cohorts have been exercised, including complete pagination. A broad 5K page of 50 used 50 page-fill candidates/proof inputs, while exact global metadata required all 5,000 candidates/proofs: 1 page-fill input versus 100 global inputs per returned result. Earlier diagnostic counts of 4,995 reflect their particular catalog snapshot and are retained separately. Exact identifier and corpus-dependent ranking oracle errors in the original serial campaign were corrected with fresh separately labeled passing runs; the original failed campaign remains failed. The 10K/50K cohorts and expanded first-fetch comparisons remain pending.

## P. Scalability assessment and measured comparison

Costs depend on match cardinality as well as total catalog size. Full-match proof reconstruction, exact global aggregation and propagation scale materially. Historical measurements below use the same three-tenant target workload: 15 virtual users, one-second think time and 60 scheduled seconds. Implementations differ; this is not a paired measurement of the latest v28d changes. Operation latency includes cursor release; HTTP latency is separate.

| Metric | Original 500 | Optimized S1 500 | Frozen S2 5,000 | 50,000 |
|---|---:|---:|---:|---|
| Products per tenant | 500 | 500 | 5,000 | 50,000 canonical |
| Tenants / users | 3 /15 | 3 /15 | 3 /15 | Target 3 /15; not measured |
| Successful / attempted operations | 348 /348 | 361 /361 | 40 /109 | Pending |
| Success | 100% | 100% | 36.70% | Pending |
| Operation p95 /p99, ms | 3,038.23 /3,344.46 | 3,040.94 /5,024.29 | 16,843.11 /17,788.74 | Pending |
| HTTP p95 /p99, ms | 2,450.48 /2,796.37 | 2,400.87 /3,528.33 | 13,329.89 /15,010.99 | Pending |
| Successful operations /second | 5.599 | 5.798 | 0.610 | Pending |
| Acceptance | Failed latency | Failed latency | Failed latency and success | Unqualified |
| Target-window PostgreSQL /engine CPU | Not consolidated in this comparison | Not consolidated | Campaign resource samples retained separately | Pending |
| Target-window canonical proof cost | Not consolidated | Not consolidated | Campaign phase records retained separately | Pending |
| Target-window memory | Not consolidated | Not consolidated | Campaign API sampled peak 419 MB; not target-specific | Pending |

Missing aligned resource metrics are explicit; no values are fabricated from contended preparation or whole-campaign peaks. See [comparison provenance](docs/p1/performance-evidence/20261009-remediation/target-comparison-retained-v28d-checkpoint.json).

## Q. Tenant isolation

Forced RLS, canonical/source authority, credential/principal/generation cursor fences and cross-tenant negative tests remain required. Focused migration/RLS/security regressions passed. Under the frozen S2 overload, some foreign probes returned 503 and therefore did not establish confirmed denial; no data leak was observed in that campaign. Security qualification is not complete merely because zero semantic violations were recorded. 50K adversarial checks remain pending.

## R. Load generator validity

Closed-loop operation latency, HTTP latency, explicit release and offered-work queue delay are reported separately. Offered 50 operations/second profiles retain all 3,000 scheduled operations per profile. Failed/rejected work is excluded from successful throughput. Frozen campaigns had no concurrent build, pytest or profiler. Functional and diagnostic runs that overlapped preparation are explicitly labeled. No target acceptance threshold was reduced.

## S. Full test suite

Immutable v28d completed **1,011 passed, 2 failed, 3 errors, 0 skipped reported, 2 warnings; exit 1**. Two failures occurred during generation rollback setup: a raw index replacement PUT timed out, and compiled-index setup remained in durable retry_wait/ENGINE_UNAVAILABLE. Two fixture teardowns failed index deletion/read-back; the session audit also found one surviving concrete index. These are failed gates, not a green suite. Pytest reports 40,978.10 seconds (11:22:58), including the long observation/suspend gap; the runner's monotonic duration is 2,994.15 seconds. Neither duration qualifies performance.

The subsequent fixture-only v29 run passed all **20 uncertain-index tests, 2 warnings, 33.17 seconds, exit 0**, including bounded delayed-delete read-back and surviving-index rejection. Production source is identical to v28d. This focused pass does not fix or replace the failed full-suite result, the setup failures or the surviving index audit. Resource coverage for the full run is incomplete: original collector one sample; resumed collector 342 samples within the suite window with 4 reported collection errors. Focused run retained 14 resource samples with zero reported collection errors. See [full-suite log](docs/p1/performance-evidence/20261009-remediation/v28d-clean-full-suite.log) and [focused log](docs/p1/performance-evidence/20261009-remediation/delayed-delete-v29-fixture-regression.log).

## T. Static and migration qualification

Immutable full and focused images passed Ruff formatting/lint for 315 source/test/migration files and strict mypy for 129 production files. Whole-repository/helper static results and quiet Compose checks are retained; latest diff whitespace check passed. Fresh schema, populated 0068→0069 downgrade/reupgrade, generated-column write denial, forced RLS and cursor/admission controls have focused evidence. A final clean whole-suite and final aligned migration/static summary remain required.

## U. Remaining conventional engineering issues

Resolve index acknowledgement/setup/cleanup failures and audit the surviving fixture index; rerun a clean complete suite. Diagnose historical reconciliation quarantines, complete projection/fanout propagation, and collect fresh indexing/configuration timings. Measure supported 1K/5K/10K/50K queries, candidate batch choices, cursor/memory/execution limits and complete pagination. Run clean frozen workloads on the latest qualified build. Background jobs are running; no completed success is inferred from their being scheduled.

## V. Architectural decisions requiring feedback

ADR-001's exact scalable direction is approved. No additional fundamental consistency or public-contract change has been committed. Whole-match continuation proof cost is a measured concern: median 5K cursor verification was 3,350.34 ms. A future canonical witness or exact metadata cache would need a defined invalidation/freshness model and separate approval if it changes the verification contract. That is a candidate for evaluation, not an adopted fix or a current request to accept weaker guarantees. The remaining 50K measurements must inform a concrete decision.

## W. Recommended deployment

Keep this configuration as an isolated qualification environment. There is no evidence-backed CPU/RAM/API/worker sizing that currently qualifies three tenants with 50K products each at the declared workload. No production or controlled customer pilot deployment meeting those requirements is recommended yet. Additional servers have not been proven necessary or sufficient; optimize and measure the existing architecture first. High availability is outside this single-node qualification result.

## X. P1 qualification impact

Search profiling, conventional fixes and several focused correctness/security checks are complete. P1 acceptance is incomplete: frozen performance fails, the complete suite fails and actual 50K qualification is pending. Synthetic tenant catalogs are engineering evidence, not real customer validation. If “phase 1” means only hot-path profiling, that work has been performed; if it means the P1 release, it is not ready.

## Y. Worktree preservation

Fresh read-only audit confirms 344 inherited manifest files byte-identical, the same 12 intentional changed files, zero missing files and the original 32,766,831-byte historical HTTP transcript prefix SHA intact. New files and the two fixture-only corrections are recorded separately. No staging, commit, reset or stash was performed. See [current preservation audit](docs/p1/performance-evidence/20261009-remediation/preservation-readiness-report-20261012.json).

## Z. Engineering assessment

1. **Original latency:** measured canonical lookup/reconstruction, queue/pool delay, repeated Python work and background contention; several component causes are fixed, the entire request problem remains.
2. **PostgreSQL gain:** bounded dependency diagnostic 143.827→13.220 ms; current offer lookup client medians roughly 41–52 times faster in their specific diagnostic. These are not request speedups.
3. **Optimized p95/p99:** retained S1 target 3,040.94/5,024.29 ms; S2 target 16,843.11/17,788.74 ms. Latest-build frozen values pending.
4. **Qualified throughput:** no target-workload throughput satisfies all frozen gates. Observed successful rates are 5.798/s at S1 and 0.610/s at S2.
5. **Indexing completion:** 50K propagation incomplete; no isolated end-to-end indexing completion rate qualified.
6. **Configuration/weight change:** three 5K functional campaigns approximately 944–1,104 seconds with contention; no clean 50K timing.
7. **Three simultaneous customers:** tested synthetically; declared performance not qualified.
8. **Reliable 50K search each:** not established; current visible coverage remains incomplete.
9. **Broad correctness:** exact complete 5K/100-page traversals passed under explicit 1,800-second lifetime; full 50K contract pending.
10. **Catalog degradation:** retained larger-match workloads and cursor measurements show material degradation; exact magnitude for newest build pending.
11. **Remaining bottleneck:** whole-match canonical reconstruction is a major measured search cost; projection/fanout currently blocks the 50K campaign.
12. **More servers:** no justified requirement yet; adding capacity alone is not a qualified remedy.
13. **Feedback:** ADR-001 approved; any further witness/cache consistency change must be presented as a concrete separate decision.
14. **Controlled customer pilot at declared requirements:** **not ready**.
