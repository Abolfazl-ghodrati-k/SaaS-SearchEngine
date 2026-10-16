# Qualification checkpoint — 12 October 2026

This is an interim progress record. The remediation campaign and final A–Z report are unfinished. The scalable search path remains disabled by default, and the acceptance thresholds remain p95 <400 ms, p99 <800 ms and success ≥99%.

| Workstream | Verified outcome | Remaining work |
|---|---|---|
| Exact scalable search | Bounded deterministic candidate retrieval, canonical proof batches, private spool/snapshot, exact global metadata, replayable signed cursors, forced tenant/source RLS and explicit resource failures implemented | Actual 50K correctness, security, complete-pagination and performance qualification |
| Adaptive page retrieval | Actual 5K broad page fill used 50 candidates/proof inputs for 50 results; complete exact metadata needed all 5K matches | Expanded first-fetch/batch/round-trip comparisons at 50K, with page-only diagnostics clearly separate from global work |
| PostgreSQL/worker fixes | Bounded dependency proofs, indexed canonical offer lookups, FIFO runnable index, readiness indexes, reduced redundant validation/reads, atomic publication batching qualified in retained focused runs | Remaining propagation backlog and reconciliation quarantines require measured investigation |
| Catalog preparation | All three 50K catalogs submitted through public APIs; 675,000 records accepted, zero rejected | Materialization/current visibility incomplete; initial 12-hour observer timed out |
| Full regression | Immutable v28d full suite running on separate test dependencies; static source checks and strict mypy passed | Final exact suite result and resource assessment pending |
| Preservation | 344 inherited files byte-identical; same 12 intentional changes; no missing files; historical HTTP transcript prefix intact | Final audit after remaining changes |

Current 50K coverage before the isolated regression pause was approximately 17,347 /12,578 /6,444 currently visible products, out of 50,000 each. Canonical product count is 50,000 for every tenant. The long observation gap on 11–12 October is included in elapsed durations; neither that gap nor contended preparation qualifies ingestion or indexing throughput.

The retained 500-product target run returned 361/361 successful operations, operation p95 3,040.94 ms/p99 5,024.29 ms and HTTP p95 2,400.87 ms: latency failed. The retained 5,000-product target returned 40/109 successful operations (36.70%), operation p95 16,843.11 ms/p99 17,788.74 ms and HTTP p95 13,329.89 ms: all acceptance gates failed. These historical campaigns are not measurements of the latest v28d runtime.

The explicit 1,800-second cursor qualification completed all three 5K/100-page traversals with independent membership, titles, totals, facets, order and generation checks. They took 384.58–392.32 seconds, with page p95 4,341.98–4,587.93 ms. This demonstrates complete pagination under the tested limits; it does not qualify latency.

No 50K search performance pass, default enablement, qualified customer capacity or production deployment recommendation is claimed. The next measured steps are normal-handler failure diagnosis after the suite, renewed propagation observation with lower sampling overhead, then the real 50K search and frozen workload campaign.

Evidence: `SCALABLE-QUALIFICATION-STATUS.md`, `EXPERIMENTS.md`, `s5000-scalable-v21b-frozen-assessment.json`, `s5000-exact-v22-ttl1800-assessment.json`, `s50000-public-ingestion-v25b-first-execution.json`, `propagation-backlog-post-ingestion-v28d.json` in the pilot remediation directory, and `preservation-resume-v28d-post-helpers.json`. Original failures and superseded fixture/benchmark attempts remain retained separately.

Update at 05:27 UTC: the immutable full suite reached 56% with one cleanup error and two generation-setup failures; final counts remain pending. A bounded fixture-only cleanup correction and its real-engine regression are queued sequentially after the suite and backlog diagnostic. The running failed revision is preserved. No final regression or performance pass is claimed.
