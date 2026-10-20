# Kafka search migration tasks

Created 2026-10-16. Tasks execute in dependency order. COMPLETE requires acceptance evidence, not source completion. Status values: PENDING, IN_PROGRESS, COMPLETE, FAILED_TESTS, NEEDS_ARCHITECTURAL_DECISION.

## T00 — Repository and architecture audit

- **Status:** COMPLETE
- **Objective:** Trace canonical writes, outbox, workers, generations, security and search to actual source and migrations.
- **Scope:** Trace canonical writes, outbox, workers, generations, security and search to actual source and migrations.
- **Dependencies:** none
- **Implementation checklist:** Inventory entry points; map existing guarantees; identify reusable components; record rollback.
- **Acceptance criteria:** Architecture traceable to source and migration history; no competing publication system.
- **Required tests:** Read source and existing regression contracts.
- **Required performance/correctness evidence:** Source references and baseline environment inventory.
- **Changed files:** Migration documentation files.
- **Evidence references:** ARCHITECTURE.md T00 source-grounded audit; DECISIONS.md D01/D02; local source inspection, schema 0071; clean initial git state.

## T01 — Kafka infrastructure

- **Status:** COMPLETE
- **Objective:** Add pinned persistent single-broker KRaft infrastructure and reproducible topic initialization.
- **Scope:** Add pinned persistent single-broker KRaft infrastructure and reproducible topic initialization.
- **Dependencies:** T00
- **Implementation checklist:** Inspect runtime resources; pin official image; configure listeners, limits and readiness; initialize bounded topics.
- **Acceptance criteria:** Publish/consume succeeds; restart retains messages; unavailable health fails; existing services start.
- **Required tests:** Compose validation; broker smoke, restart and health tests.
- **Required performance/correctness evidence:** Image version, topic settings, resource limits and command output.
- **Changed files:** `compose.kafka.yaml`, `infrastructure/kafka/init-topics.sh`, `scripts/kafka-smoke.sh`, `tests/test_kafka_infrastructure.py`, `KAFKA-RUNBOOK.md`
- **Evidence references:** `evidence/T01/`; final two-topic unit run 4 passed; live broker smoke/restart and coexistence with PostgreSQL/OpenSearch passed.

## T02 — Transactional outbox integration

- **Status:** COMPLETE
- **Objective:** Preserve atomic durable evidence for every supported search-relevant mutation.
- **Scope:** Preserve atomic durable evidence for every supported search-relevant mutation.
- **Dependencies:** T00
- **Implementation checklist:** Audit all entry points; reuse outbox; define validated versioned envelope and stable identity; preserve deletes/revisions.
- **Acceptance criteria:** Commit/rollback, idempotency, concurrent revisions and durable deletes verified.
- **Required tests:** Focused mutation/outbox integration tests.
- **Required performance/correctness evidence:** Mutation coverage matrix, migrations and exact test results.
- **Changed files:** `migrations/versions/0072_kafka_transport.py`, `events/schema.py`, `tests/test_kafka_integration.py`, `tests/test_kafka_transport.py`
- **Evidence references:** T00 mutation coverage audit; 96-test focused pass; first full suite 1,191 passing functional regressions; original orphan test fixture repaired and passing. New envelope strictness focused rerun pending final full suite.

## T03 — PostgreSQL to Kafka delivery

- **Status:** IN_PROGRESS
- **Objective:** Reliably relay the existing committed outbox into Kafka with at-least-once recovery.
- **Scope:** Reliably relay the existing committed outbox into Kafka with at-least-once recovery.
- **Dependencies:** T01,T02
- **Implementation checklist:** Choose bounded publisher or CDC with reasons; partition by aggregate; confirm broker durability before acknowledging; bound retention/retry.
- **Acceptance criteria:** No uncommitted delivery or silent loss; duplicates, restart and downtime recover.
- **Required tests:** Create/update/delete delivery; publisher crash/restart; broker outage; replay.
- **Required performance/correctness evidence:** Delivery identities, offsets and retained restart evidence.
- **Changed files:** `events/{broker,publisher,store}.py`, `compose.kafka-workers.yaml`, outage/lost-ack probes
- **Evidence references:** `evidence/T15/broker-outage-result.json`; stable lease/retry tests pass; literal lost-ack process crash and real committed-group lag passed in `evidence/T03/focused-freeze1.log` (103 tests). Delivery/recovery subgates qualified; complete bounded SQL transport-history retention remains under T03-D/T11-B.

## T04 — Kafka indexer workers

- **Status:** IN_PROGRESS
- **Objective:** Consume asynchronously with bounded resources and durable versioned OpenSearch outcomes.
- **Scope:** Consume asynchronously with bounded resources and durable versioned OpenSearch outcomes.
- **Dependencies:** T03
- **Implementation checklist:** Reuse projection/fanout/index routines; validate tenant envelope; persist retry/dead-letter outcomes; commit only completed work; preserve tombstones.
- **Acceptance criteria:** Older events cannot overwrite/resurrect; partial bulk failures remain recoverable; no premature offsets.
- **Required tests:** Create/update/delete, duplicates, reordering, crash, rebalance, outages, partial failure and DLQ recovery.
- **Required performance/correctness evidence:** Consumer configuration, per-item handling and focused failure results.
- **Changed files:** `events/worker.py`, exact claims in `projection/store.py`, `catalog/worker.py`, `indexing/store.py`, original worker mode switches
- **Evidence references:** `evidence/T05-T11/kafka-migration-focused77b.log` (58 passed): active/building, delete/recreate/stale writes; full rebalance/outage/DLQ matrix remains.

## T05 — Consistency and freshness contract

- **Status:** IN_PROGRESS
- **Objective:** Measure eventual catalog freshness against p95 120s and p99 180s healthy-workload objectives.
- **Scope:** Measure eventual catalog freshness against p95 120s and p99 180s healthy-workload objectives.
- **Dependencies:** T04
- **Implementation checklist:** Instrument commit, publish, processing, refresh visibility and oldest unfinished mutation; define unhealthy states.
- **Acceptance criteria:** Backlog and outages produce degraded health; averages cannot imply compliance.
- **Required tests:** Freshness calculations, stalled/outage/backlog health tests.
- **Required performance/correctness evidence:** End-to-end percentile samples and objective conditions.
- **Changed files:** `events/store.py`, visibility trigger in0072, operational rollups in0076
- **Evidence references:** Single real outage visibility sample51.05366s; end-to-end healthy workload percentile qualification pending.

## T06 — Replace search hot path

- **Status:** IN_PROGRESS
- **Objective:** Serve ordinary search directly from authorized OpenSearch snapshots without canonical product verification.
- **Scope:** Serve ordinary search directly from authorized OpenSearch snapshots without canonical product verification.
- **Dependencies:** T00,T04,T05
- **Implementation checklist:** Trace existing hot path; add gated implementation; release database before engine calls; instrument zero canonical verification/reconstruction/facets.
- **Acceptance criteria:** All four forbidden canonical operations have count zero; control-plane cost separately measured.
- **Required tests:** Endpoint instrumentation; indexed-state divergence; generation and authorization regressions.
- **Required performance/correctness evidence:** Call counts, timings and source references.
- **Changed files:** `search/indexed.py`, `search/api.py`, `settings.py`, `compose.yaml`, `.env.example`
- **Evidence references:** Initial/continuation live SQL/connection instrumentation passes; normal cutover remains gated under T12-E.

## T07 — Search result contract

- **Status:** IN_PROGRESS
- **Objective:** Preserve lexical weights, filters, exact supported facets, sorting and bounded snapshot pagination.
- **Scope:** Preserve lexical weights, filters, exact supported facets, sorting and bounded snapshot pagination.
- **Dependencies:** T06
- **Implementation checklist:** Use PIT/search_after; sign and bind small cursors; preserve expiry/release/limits; reject incomplete aggregations.
- **Acceptance criteria:** Complete broad-query pagination has no missing/duplicate entries relative to PIT; exactness honest.
- **Required tests:** Search cohorts, count/facet completeness, tie ordering, cursor ownership and final-page tests.
- **Required performance/correctness evidence:** Snapshot identity comparisons, cursor sizes and API compatibility.
- **Changed files:** `search/indexed.py`, `contracts/profile_search.py`, migrations0073/0074/0077, grouped/expiry tests
- **Evidence references:** 96-test pass includes live grouped/PIT/nested facet/replay/owner tests; broad S3 traversal/resource qualification pending.

## T08 — Tenant security and immediate revocation

- **Status:** IN_PROGRESS
- **Objective:** Keep authorization and critical exclusions immediately authoritative during transport outages.
- **Scope:** Keep authorization and critical exclusions immediately authoritative during transport outages.
- **Dependencies:** T02,T06,T07
- **Implementation checklist:** Derive scope server-side; enforce every engine query; validate events; use authoritative fail-closed revocation/fencing; handle suppression.
- **Acceptance criteria:** No foreign data disclosure; revoked access fails while Kafka is stalled.
- **Required tests:** Adversarial scope/event/cursor tests under delayed delivery and worker outage.
- **Required performance/correctness evidence:** Security gate results and immediate exclusion design.
- **Changed files:** `search/indexed.py`, bounded operator suppression in0073, `events/schema.py`
- **Evidence references:** Live cross-tenant cursor/revocation/suppression tests pass; adversarial tests under declared load/outages remain.

## T09 — Generation lifecycle integration

- **Status:** IN_PROGRESS
- **Objective:** Retain durable generation rebuild/catch-up/validation/activation/rollback/retirement.
- **Scope:** Retain durable generation rebuild/catch-up/validation/activation/rollback/retirement.
- **Dependencies:** T04,T08
- **Implementation checklist:** Map revisions to Kafka delivery; cover building/active generations; preserve activation fence and rollback catch-up.
- **Acceptance criteria:** Concurrent ingestion loses no changes at activation; rollback preserves contract.
- **Required tests:** Rebuild/validation races; crashes around activation; replay; multiple tenants; retirement.
- **Required performance/correctness evidence:** Watermark/revision invariants and lifecycle regression output.
- **Changed files:** Generation work capture in0072; Kafka exact claim path; original lifecycle modules retained
- **Evidence references:** Original generation regressions pass within1,191 passing tests; Kafka active/building and late recreate pass; concurrent managed rebuild/rollback qualification remains.

## T10 — Reconciliation and self-healing

- **Status:** IN_PROGRESS
- **Objective:** Detect and repair scoped missing/extra/stale/deleted projection state asynchronously.
- **Scope:** Detect and repair scoped missing/extra/stale/deleted projection state asynchronously.
- **Dependencies:** T04,T09
- **Implementation checklist:** Reuse reconciliation checkpoints; bound scans; respect revisions/generation ownership; expose repair progress.
- **Acceptance criteria:** Injected recoverable drift repaired through supported mechanisms.
- **Required tests:** Missing/extra/stale/delete drift; concurrent indexing and restart tests.
- **Required performance/correctness evidence:** Independent identity/revision comparison and repair checkpoints.
- **Changed files:** `reconciliation/{store,reverse,worker}.py`, migration0075, reverse tests/runbook
- **Evidence references:** 96-test pass includes orphan finding, lease-restart and tenant isolation; known canonical repairs automatic; replacement lifecycle handoff/completion open.

## T11 — Metrics, backpressure and operations

- **Status:** IN_PROGRESS
- **Objective:** Expose actionable pipeline/search/resource health with bounded processing and fair progress.
- **Scope:** Expose actionable pipeline/search/resource health with bounded processing and fair progress.
- **Dependencies:** T05,T10
- **Implementation checklist:** Add metrics and failure runbook; bound batch/queue/retry; document tenant fairness and resource budgets.
- **Acceptance criteria:** Backlog, worker failure and stale projection accurately surfaced.
- **Required tests:** Metrics, overload, failure, retry and noisy-tenant tests.
- **Required performance/correctness evidence:** Metric samples, resource settings and runbook.
- **Changed files:** `events/{operations,store,publisher}.py`, migration0076, `OPERATIONS.md`, resource overlays
- **Evidence references:** Operational pure/live cases pass; broker low-watermark recovery implemented; SQL retention deliberately conservative, full bounded-history/fairness gates remain.

## T12 — Migration and safe cutover

- **Status:** IN_PROGRESS
- **Objective:** Stage shadow indexing/convergence/search/experimental serving before gated normal cutover and cleanup.
- **Scope:** Stage shadow indexing/convergence/search/experimental serving before gated normal cutover and cleanup.
- **Dependencies:** T07,T08,T09,T10,T11 for T12-A–D; T14,T15 and software regressions for T12-E–F
- **Implementation checklist:** Keep legacy rollback; compare stable snapshots; require security/correctness gates; remove obsolete behavior only after qualification.
- **Acceptance criteria:** Cutover permitted only after measured gates; rollback tested with differing consistency contracts.
- **Required tests:** Shadow comparison and feature-flag/rollback tests.
- **Required performance/correctness evidence:** Gate matrix and staged rollout evidence.
- **Changed files:** `qualification/kafka/advance_after_regression.py`; guarded stage logs.
- **Evidence references:** `evidence/T12/after-suite3.json` (waiting; no shadow writer or cutover yet).

## T13 — Complete 50K-product propagation

- **Status:** IN_PROGRESS
- **Objective:** Converge three 50K catalogs with independent eligible identity/revision evidence.
- **Scope:** Converge three 50K catalogs with independent eligible identity/revision evidence.
- **Dependencies:** T10,T12-D
- **Implementation checklist:** Inventory actual catalogs; diagnose quarantine/fanout/backlogs; replay/rebuild supported paths; compare eligible sets.
- **Acceptance criteria:** All eligible products correct in serving generations; no foreign/missing/stale records.
- **Required tests:** Three-tenant eligible set and revision comparison.
- **Required performance/correctness evidence:** Per-tenant expected/actual counts and identity differences.
- **Changed files:** Retained-data inventory and private pre-upgrade backup.
- **Evidence references:** `evidence/T13/convergence-s3-oct18-restart1.json`: fresh canonical/engine baseline comparison passes for all three 50,000-active-product tenants; S1/S2 baselines also pass. S3 validity renewal, Kafka propagation and workload gates remain open.

## T14 — Performance qualification

- **Status:** FAILED_TESTS
- **Objective:** Run frozen equivalent workload matrix at fixed resources and report truthful before/after measurements.
- **Scope:** Run frozen equivalent workload matrix at fixed resources and report truthful before/after measurements.
- **Dependencies:** T12-D,T13
- **Implementation checklist:** Run S1/S2/S3; users 1/5/10/15/30/50; mixed/noisy/50ops cohorts; record cardinalities and CPU/RAM.
- **Acceptance criteria:** Operation p95<400ms, p99<800ms, success>=99% plus retained throughput gates actually measured.
- **Required tests:** Existing workload harness with cohort and resource measurements; no concurrent full suite.
- **Required performance/correctness evidence:** Raw workload identities, samples, percentiles, throughput and resource records.
- **Changed files:** `qualification/kafka/{paired_load.py,README.md}`, `compose.kafka-qualification.yaml`
- **Evidence references:** Latest image c11c3d5: nine clean1/5/15-user runs across500/5,000/50,000 products per tenant,5,740/5,740 correct operations,4/9 full-gate passes; all15-user rows fail. Separate two-process S2/u15 trial1,454/1,454 correct, p95/p99514.73/802.40ms, still FAIL. See evidence/T14/latest81-matrix/, latest81-trial-w2-n5000-u15/ and PERFORMANCE-REPORT-2026-10-18.md. Users10/30/50, mixed/noisy/sustained throughput and freshness remain open.

## T15 — Failure and security qualification

- **Status:** IN_PROGRESS
- **Objective:** Exercise end-to-end failure recovery, fencing, tenant isolation and PIT cleanup.
- **Scope:** Exercise end-to-end failure recovery, fencing, tenant isolation and PIT cleanup.
- **Dependencies:** T12-D,T13
- **Implementation checklist:** Execute specified broker/publisher/consumer/engine/database/replay failures; test revocation and activation races.
- **Acceptance criteria:** No silent loss/disclosure; degraded health accurate; recovery converges.
- **Required tests:** Failure matrix including delayed delete/recreate/stale events, partial bulk, foreign cursors, backlog and PIT expiry.
- **Required performance/correctness evidence:** Exact failure injection, recovery and security evidence.
- **Changed files:** `qualification/kafka/outage_probe.py`, Kafka failure/security tests
- **Evidence references:** Real canonical-write/broker-outage/index-recovery PASS; remaining specified failure matrix unqualified.

## T16 — Final tests and documentation

- **Status:** IN_PROGRESS
- **Objective:** Run full regressions, strict static checks, schema/migration and release qualification.
- **Scope:** Run full regressions, strict static checks, schema/migration and release qualification.
- **Dependencies:** T14,T15
- **Implementation checklist:** Run established Docker tests; Ruff format/lint; strict mypy; fresh schema/migrations; summarize task evidence and remaining risks.
- **Acceptance criteria:** Exact results retained; no unqualified release claim; unrelated work and history preserved.
- **Required tests:** docker compose --env-file .env.example --profile test run --rm tests; static and migration commands.
- **Required performance/correctness evidence:** Counts/exit codes, changed-file inventory and final release gate matrix.
- **Changed files:** Migration qualification docs; updated schema-head and canonical-ownership test fixtures
- **Evidence references:** First full suite 1 failed/1191 passed/1 skipped retained. Repaired complete suite2: **1242 passed, 3 optional broker cases skipped**, 2622.48s; separate broker-focused run **103 passed**. Ruff and strict mypy140 source files pass. Dataset/performance/failure release gates remain.


## Scoped execution subtasks and rollout ordering

These resolve the staged rollout dependency: experimental serving must precede
performance qualification; normal cutover follows it. T12 is not complete merely
because its early stages are available.

| ID | Status | Objective / acceptance evidence still needed |
|---|---|---|
|T03-A|COMPLETE|Real broker outage accepts durable writes and recovers to visible index; evidence/T15.|
|T03-C|COMPLETE|0078/0079 preserve history, exclude proven completion from delivery, import fenced visibility, and distinguish causal timing;106-test real-broker pass.|
|T03-D|IN_PROGRESS|0081 replay-preserving cleanup is applied to source. Frozen broad gate146 PASS/3 opt-in skips; same-source real-broker follow-up21 PASS/0 skips, including all17 retention cases. Exact rebuilt image55 PASS/3 broker opt-in skips (covered by21-test real-broker pass); retained schema0081 upgrade explicitly approved and PASS with unchanged inventories (T03/retained81). Automatic scheduling and measured capacity remain T11-B.|
|T03-B|COMPLETE|Literal process exit after broker acknowledgement; stable identity replay and one projection; 103-test pass.|
|T04-A|COMPLETE|Reuse fenced claims and persistent tombstones across active/building generations;58-test pass.|
|T04-B|IN_PROGRESS|Full consumer rebalance/crash/outage/retry/DLQ recovery matrix.|
|T05-B|COMPLETE|Unknown original age in unfinished historical/unlinked work degrades health immediately;152-test0080 real-broker focused PASS, retained schema0080. Healthy workload percentiles remain T05 overall.|
|T07-A|COMPLETE|Small snapshot paging, exact nested facets and grouped representative/replay semantics;96-test pass.|
|T07-B|IN_PROGRESS|Broad50K traversal and max resource ownership/expiry evidence.|
|T09-C|COMPLETE|Durable inactive-generation deferral and same-ID rollback wakeup with producer/indexer live/expired lease fences;152-test focused PASS and retained schema0080. See evidence/T09/retry1.|
|T10-A|COMPLETE|Fresh dependency drift comparison plus bounded reverse orphan/foreign detection;96-test pass.|
|T10-B|PENDING|Bind and qualify managed replacement after extra/corrupt documents; no direct arbitrary engine deletion.|
|T11-A|COMPLETE|Scoped lag/backlog/dead-letter metrics and conservative replay/retention guards; focused tests.|
|T11-B|PENDING|Prove complete bounded SQL history retention and noisy-tenant fairness.|
|T13-A|COMPLETE|Independent complete pre-renewal baselines PASS for all three tenants at500/5000/50,000 active products; full content/identity/version/tombstone and unchanged-boundary checks. See evidence/T13/convergence-{s1,s2}-oct18.json and convergence-s3-oct18-restart1.json. Post-renewal/Kafka convergence remains required separately.|
|T13-B|IN_PROGRESS|S1/S2 require zero changes. S3 preparation stopped at49,999 associated inventories: historical product-only PRD-NEW has no frozen inventory. Zero mutations applied; inspect current associations before changing assumptions or renewing through authenticated bulk CAS. Live read-only diagnosis confirms PRD-NEW has no offer/inventory in all three tenants while each retains50,000 active products. Preserve this declared absence in renewal preparation; no renewal mutation has been applied.|
|T12-A|PENDING|Kafka shadow indexing against declared owned catalogs.|
|T12-B|PENDING|Independent eligible identity/revision/dependency convergence.|
|T12-C|PENDING|Stable-snapshot old/new search comparison across complete cohorts.|
|T12-D|IN_PROGRESS|Experimental flag and focused security/correctness tests; full pilot workload gates open.|
|T12-E|PENDING|Normal cutover only after T13/T14/T15 and software regression gates.|
|T12-F|PENDING|Remove obsolete mandatory canonical serving/snapshot code after gate E and tested rollback.|
|T16-A|IN_PROGRESS|Full0079 suite3 PASS1245/3 optional broker skips;0080 lifecycle152 PASS, poison84 PASS, broker runtime PASS; control/facet56 PASS plus runtime probes;0081 broad146 PASS/3 broker skips, real-broker21 PASS/0 skips, actual image55 PASS/3 skips covered separately; final latest-source complete regression remains due.|
|T16-B|PENDING|Final all-task evidence, migration, security/performance and release-readiness report.|

|T04-C|COMPLETE|84 focused tests plus real broker poison-copy quarantine, preserved SQL authority, same-ID stalled redelivery and same-partition progress; evidence/T04/recovery1 and runtime2. Operational failures still leave offsets uncommitted.|
|T14-A|FAILED_TESTS|Latest c11c3d5 matrix:5,740/5,740 correct,4/9 full-gate passes; all15-user cases fail (p95779–837ms). S2/u1 andS3/u5 fail cohort/tenant tails despite acceptable aggregate p99. Two-process S2/u15 trial improves to514.73/802.40ms p95/p99 but still FAIL. Historical failures preserved.|
|T06-C|COMPLETE|Two authenticated transactions per normal indexed search, admission acquisition last, fallback cleanup on engine/commit errors and zero engine-time connection occupancy.56-test control3 gate and runtime/resource probes PASS; pair2 measurements recorded. Overall latency/concurrency gate remains T14.|
|T14-B|IN_PROGRESS|Latest15-user diagnostics: SQL p95340ms, checkout231ms, OpenSearch131ms, commit42ms; peak9 pool waiters. PostgreSQL often waits for client; API CPU approaches quota. Two-process/combined-pool10 trial improves but does not pass; reduce control-path work and isolate intermittent2–3s stalls. No root-cause or complete-fix claim.|
|T07-C|COMPLETE|Batch up to four independent exact composite facets per engine request; own continuations, nested root counts, completeness/error and byte/bucket bounds preserved.56-test control3 focused gate PASS, including8 indexed units. Broad50K/resource acceptance remains T07-B.|

## P1 — Search latency root-cause investigation (Phase 1 only)

- **Status:** COMPLETE
- **Scope:** Tasks 1.1–1.9 in `performance/PHASE-1-DIAGNOSIS.md`; source trace, correlated timelines, SQL/occupancy, outliers, controlled process/pool tests, resources and Phase 2 plan. No production optimization or cutover.
- **Actions:** Verified clean `1ce4671` starting worktree; read latest81 matrix/diagnostic/trial evidence; frozen-image source hash verification; prepared disposable instrumentation/driver/observer and bounded 5K experiments.
- **Evidence:** `evidence/phase-1/`; prior `evidence/T14/latest81-*` remains unchanged.
- **Findings:** Indexed POST executes15/20 application SQL statements on first page,18 on ordinary continuation,2 on release; canonical verification and connection/engine overlap are zero. Reproduced2.88s operation with858ms pure queue plus537ms SQL on first page. Pool enlargement alone is insufficient; two processes improve execution at the same total pool. Six scoped warm metadata plans execute0.063–0.278ms; host scheduling pressure is measured. All15-user configurations fail frozen gates.
- **Uncertainty:** Exact historical clean burst mechanism, GIL-versus-OS/VM scheduling split, transport residual and precise process effect under temporal host variability remain explicitly unproven. First concurrent CPU profile rejected; corrected single-user sanity passes, concurrent hotspots remain follow-up.
- **Next:** Stop at Phase1 boundary. Phase2 implementation plan is report sectionN; future Phase3 configuration validation remains gated. Historical T14/T16 release gates are unchanged.


Phase1 subtasks use the requested COMPLETE / NEEDS_FOLLOWUP statuses below. NEEDS_FOLLOWUP records bounded causal uncertainty, not permission to begin Phase2.

|Subtask / status|Exact actions|Evidence|Findings|Remaining uncertainty|Next action|
|---|---|---|---|---|---|
|1.1 COMPLETE|Traced JWT dependency, compact auth, metadata, PIT/search/facets, cursor create/continue/release, serialization/cleanup; reviewed GET and grouped branches.|ReportC/D; full SQL fingerprints in `evidence/phase-1/analysis.json`; frozen source anchors.|15/20/18/2 ordinary statements;40 per two-page logical operation; zero canonical result verification.|GET/grouped counts are source-derived, not timed by this workload.|Retain all authority/ownership fences in Phase2 consolidation.|
|1.2 COMPLETE|Added disposable bounded ContextVar timelines, same-thread CPU intervals, UTC/monotonic driver anchors, queue/hold/transaction/engine/response markers; joined request UUIDs.|Per-run `api.log.gz`, `load.json`, reportC/F; zero dropped events, complete correlations.|Representative1709.6ms page decomposes by interval union; ordering is actual execution.|Pre-ASGI admission, transport-only time and serialization-only CPU not separately measured.|Use bounded backend-correlated slow ring if residual remains.|
|1.3 COMPLETE|Captured literal/bind-stripped SQL fingerprints/counts/rows; six read-only EXPLAIN ANALYZE BUFFERS under real app role/tenant context; no DML replay.|`explain.json`, fingerprint table/reportD, `library-source-notes.json`.|Metadata server execution0.063–0.278ms, buffer hits; loaded round trips much larger. Repeated immutable row reconstruction remains.|Internal function statement counts/server CPU not exhaustively profiled.|Consolidate boundary reads; preserve live auth and verified immutability.|
|1.4 COMPLETE|Wrapped QueuePool queue get and Engine.connect; recorded checkout/checkin and commit boundaries; sampled app sessions/waits; compared pool5/10.|ReportE; per-run traces/observer/resources; aggregate phases for lighter repeats.|Queue suppression alone moves waiting into slower control/engine path; no connection held through engine I/O.|Hold occupancy excludes pre-ping/readiness; interval sampling misses brief backend peaks.|Reduce chatter/lock tenure before permanent pool changes.|
|1.5 NEEDS_FOLLOWUP|Retained old2–3s examples with UUIDs; reproduced repeated current5K/u15 multi-second operations and recorded top10 per run with stages/host context; rejected invalid CPU probe.|`historical-outliers.json`, `historical-stage-outliers.json`, reportF; `cpu-sample/profile-validation.json`.|Current2.8846s operation includes858ms queue and537ms SQL on first page; old transaction-finish stall is a different image.|Exact mechanism of historical clean bursts; detailed concurrent scheduling/commit attribution unproven.|Low-cost trigger >1s with backend PID, wire/commit and scheduler timestamps in a quiet window; no full expensive campaign.|
|1.6 COMPLETE|Executed A1×5,B1×10,C2×(2+3),D2×5 with same image/data/container ceiling, zero overflow; repeated with original aggregate instrumentation and tested1-CPU driver.|Full/light result/load/log files, runtime PID/pool identities; reportG.|Two processes improve with total pool5; larger pool alone is insufficient; every15-user sample fails.|Host pressure changes confound exact effect size; asymmetric pools can imbalance.|Phase3 interleaved repeats after Phase2; no deployment configuration adopted.|
|1.7 COMPLETE|Verified live limits/version; sampled host CPU/PSI/swap/disk and service cgroup CPU/throttle/memory/I/O; sampled engine queue/heap/GC; final service inventory.|`host-inventory.txt`, per-run resources/observer, reportH/J, final verification.|Shared-host runnable pressure and API quota throttling occur; low aggregate PG/OS CPU and low sampled memory/disk stalls.|Thermal counters, per-backend CPU and instantaneous old-burst state unavailable; unrelated host activity not fully attributed.|Quiet-window follow-up and retain per-run resource provenance; no hardware increase prescribed.|
|1.8 COMPLETE|Reviewed complete-operation/release/failure statistics and closed-loop sequencing; append-only driver copy adds lateness/UTC offsets; compare0.5 versus1 CPU driver.|ReportK; driver hash/targets in results; `a-driver1` versus `a-light`.|Correctness failures stay in populations; all tenants exercised; driver cap increase does not remove latency failure.|Original historical scheduling lateness unknown; completed query mix differs by service time.|Keep initial-client lateness separate; future versioned start barrier/quiet-window protocol.|
|1.9 COMPLETE|Ranked code-level consolidation, cursor critical section, safe verified artifact reuse, occupancy reduction, configuration/harness and conditional engine work; specified dependencies, estimates, risks, regressions and proof benchmarks.|ReportN and Context7 notes; final focused checks26pass/1skip/1deselected, lint/format PASS.|Concrete Phase2 plan; no speculative optimization applied.13short completed workloads4591/4591correct; source355path manifest unchanged.|Estimated benefits are not additive or acceptance proof; rejected profile contributes no hotspot claim.|Stop. Phase2 begins only under a subsequent request.|


## P2 — Control-plane and cursor optimization (Phase 2 only)

Status: COMPLETE — 2026-10-19 (engineering and bounded diagnostic measurements; final latency qualification still fails). Starting source `1ce4671`, inherited Phase 1 files preserved in `evidence/phase-2/inherited-manifest.json`. Fixed primary source comparison: one process, pool5, three 5K tenants, five cases, one-second think time. Historical 15/20/18/2 statements, 40 per two-page/release operation, five checkouts. No Phase 3/4/5 campaign.

|Subtask|Status|Scope / invariant / planned validation|Evidence|
|---|---|---|---|
|2.1|COMPLETE|Consolidate reads after authenticated context; retain both live authority boundaries, forced RLS, generation/security/policy fences. Focused security and SQL counts.|Phase 2 report C/D|
|2.2|COMPLETE|Cursor quota/lock/cleanup/session/boundary/replay/budget consolidation; fixed expiry, all credentials, PIT and commit cleanup.|Phase 2 report E|
|2.3|COMPLETE|Prove immutability; retain fresh-content corruption checks; bounded verified interpretation reuse if safe.|Phase 2 report F|
|2.4|COMPLETE|Reduce held CPU without more transactions or admission/error changes; prove no engine overlap.|Phase 2 report G|
|2.5|COMPLETE|Fresh fixed-config before/after 1/5/15-user runs and provenance, resource and tenant/query results.|`evidence/phase-2/`|
|2.6|COMPLETE|Bounded private slow-request diagnostics, enabled/disabled comparison.|Phase 2 report L|


Phase2 implementation checkpoints (completed; full-suite1317PASS/3optional skips, frozen targets unchanged):

|Subtask|Starting benchmark|Files changed|Correctness invariant / focused proof|Before→after SQL / timing|Outcome / evidence|
|---|---|---|---|---|---|
|2.1|15/20/18 statements; baseline-u15 p955754.8ms|`search/indexed.py`, shared binding verifiers in `configuration/compiled_index_construction.py`, `lexical_registry_compilation_store.py`|Separate initial/final auth, RLS, live policy/suppression/generation; POST/GET mid-engine mutations pass|Combined final6/7/8; authority/time-only intermediate9/14/12, p954480.3ms single noisy sample|Live count/fence tests PASS; primary15-user p952108.8/1410.6→809.7/901.5ms; no precise host-independent effect claimed. `focused-final.log`, `control-u15-r2/`|
|2.2|New cursor adds5 exchanges; ordinary continuation18; replay19; release2|`search/indexed.py`, `migrations/versions/0082_indexed_cursor_persistence.py`, `infrastructure/database.py` schema marker|Quota across credentials, concurrent creates, expiry maintenance, owned replay/group/boundary, release/PIT and lost ack; private invoker/VOLATILE migration round-trip|New persistence5→1, replay2→1; complete two-page40→17/five checkouts; release2→2|Focused live/migration18PASS plus inherited focused65PASS (one corrected new test input). Detailed creation mutation-through-ack p50/p9563.7/136.3→28.0/93.3ms; creation p99 and continuation substage regressions retained in reportE.|
|2.3|Fresh artifact/input validation; existing compiler LRU|`configuration/lexical_registry_compilation_store.py`, mapping annotation in `lexical_registry_store.py`|Fresh-content/digest/version keys, mutable-model isolation; corruption, foreign identity, cold/warm, eviction/concurrency/oversize tests|No reads bypassed; combined join removes3 initial exchanges; synthetic median validation CPU2.296→1.184ms|Bounded partial reuse accepted; ID-only cache rejected. `cache-microbench.json`, `unit-tests.log`, `focused-final.log`|
|2.4|Two search checkouts; query construction median~0.3ms in Phase1|Same indexed/cache modules; no extra transaction|Preserve validation-before-admission/error ordering, no engine overlap; rollback/lost ack tests|Two→two search checkouts; five→five complete-operation; held interpretation CPU reduced as2.3|Extra transaction/local compilation move rejected as too little work with semantic risk; Primary15-user held p95228.3/247.2ms versus650.1/466.4ms baseline; waiting-checkout p9564.3/103.1 versus581.3/391.3ms (includes readiness/pre-ping).|
|2.5|Fresh baseline1/5/15users p95648/1683/5755ms|`qualification/kafka/phase2_{campaign,runtime,finish_campaign,analyze,microbench}.py`|Fixed process/pool/resource/query/think-time; actual baked manifests; complete release cost and exact assertions|Repeated15-user baseline p95/p992108.8/2904.3 and1410.6/1779.1ms; optimized809.7/1112.4 and901.5/1188.1ms; five-user p99 worsens393.0→428.0ms|COMPLETE;20 short completed workloads7247/7247 correct,960 traffic seconds, two setup failures preserved; all15-user rows still fail. See reportH/I/J and measurement-tables.md.|
|2.6|Existing aggregate diagnostics/full disposable timeline; no bounded slow ring|`infrastructure/slow_requests.py`, `database.py`, `telemetry.py`, `main.py`, `configuration/settings.py`|32SQL events/request,64records/10minutes; no tenant/query/JWT/PIT; backend PID/pressure/lag; opt-in|Off default; three fixed-config off/on pairs including reverse order; tiny isolated CPU cost, macro tail effect changes direction|COMPLETE; privacy/bounds integration PASS; enabled tail-cost ceiling unproven within run variation. Default-off retained. Six exact results and field audit in reportL/capture-summary.json.|


Phase2 completion evidence: [report A–P](performance/PHASE-2-OPTIMIZATION.md), [all measured runs/resources](evidence/phase-2/measurement-tables.md), [raw derived stages/counts](evidence/phase-2/counts-and-stages.json), [full regression](evidence/phase-2/full-suite-result.json), [final preservation/runtime audit](evidence/phase-2/final-verification.json). Completion static checks: Ruff369 formatted files, strict mypy142modules; final diagnostic/cache/privacy selection14PASS. Live migration two round trips and retained metadata-only upgrade pass. Inherited files/ledger prefixes and all361 frozen optimized source paths preserved. Only retained three healthy services remain; no sessions/leases/open client transactions.

Phase3 handoff only: reference1×5, compare matched combined budgets1×4 vs2×2 and1×6 vs2×3 at unchangedAPI1.5CPU/768MiB, zero overflow and total database budget under64 after workers/control clients. Prioritize complete pagination/release tails, per-case/tenant gates, process scheduling and true queue/hold attribution. No Phase3, mixed Kafka workload or sustained release qualification executed.


## P3 — API concurrency and isolated catalog qualification

Status: IN_PROGRESS. Phase 2 optimized image b1debec, schema 0082; inherited workspace/evidence preserved. Fixed-resource process/pool matrix A=1×4, B=2×2, C=1×6, D=2×3 with reference 1×5, overflow zero. Three catalog sizes and frozen complete-operation/tenant/query gates remain required. Phase 4 excluded. Evidence: `evidence/phase-3/`.

|Task|Status|Evidence / next action|
|---|---|---|
|3.1|COMPLETE|reference-u15: actual image bytes match all361 manifest paths; schema0082, 1process/pool5/overflow0, API1.5CPU/768MiB;293/293 correct, p95/p99858.1/990.0ms FAIL.|
|3.2|IN_PROGRESS|Interleaved120s A/B/C/D matrix running. First A/B/C all correct, none meets frozen tails; do not select from first runs.|
|3.3–3.8|PENDING|Attribution, selection, three-size measurements, bounded sensitivity, regression and final report follow fixed-resource comparison. Phase4 excluded.|

Phase3 checkpoint:3.2 COMPLETE, eight interleaved120s A/B/C/D measurements. Selected D=2processes×pool3, combined6, overflow0, API1.5CPU/768MiB. No row passes frozen full gates; B/D overlap prevents precise pool-size gain claim.3.3–3.7 continue; no Phase4. See evidence/phase-3/matrix-plan.json and selection.json.

3.5 checkpoint: S1/500 coverage PASS, all1/5/15-user120s workloads measured.1user109/109 p95/p99189.1/228.3ms PASS;5users535/535 210.0/312.8ms PASS;15users1423/1423 675.1/900.2ms FAIL. S2/5K fresh coverage PASS; original independent assembly boundary digests unchanged. Two setup-only scale failures preserved, no benchmark traffic in either.

Phase3 S3 preflight FAILED_TESTS: all retained offer/stock/commercial validity windows are2026-10-16T07:14:46Z, expired before this campaign; first50K tenant eligible0/50000. Prior T13 validity preparation failed at49999 inventory associations (missing inv-PRD-NEW) and applied0mutations. No fixture renewal or fabrication in Phase3. Read-only full identity coverage and clearly labeled ineligible metadata-only1/5/15-user diagnostics continue; none can qualify50K. S1/S2 measurements and all independent attribution/sensitivity/regression tasks continue. Raw evidence coverage-n50000.{json,log}; prior T13/validity-s3-prepare-oct18/.

S3 full read-only identity diagnostic complete:150000active products and26tombstones match every engine identity/content/revision; all six catalog/dependency/generation boundary digests per tenant match prior independent assembly and remain unchanged. Eligible-offer count0for all tenants. S3 unchanged metadata-only120s1/5/15-user measurements are explicitly ineligible diagnostics with overallcatalogqualification forcedFAIL while preserving original workload-contract result separately. No catalog mutation.

Phase3 workload checkpoint: S1/S2 validcoverage complete;1/5users pass all original gates,15users fail. S3 full metadata identity coverage150000active+26tombstones PASS, eligible-offer coverage0 FAIL. S3 metadata-only diagnostics1user108/108 p95/p99235.9/244.6ms original gatesPASS;5users519/519 274.8/436.1ms aggregatePASS butpaginationp95421.0msFAIL;15users1357/1357 857.1/1358.2msFAIL. All S3 rows explicitly unqualified for eligiblecatalog. Selected qualification overlay now2workers×pool3, existing1.5CPU/768MiB, featureflag default retained. Attribution/sensitivity/restart/regression remain in progress; noPhase4.


### P3 final disposition — measured campaign finished; qualification FAILED_TESTS

|Subtask|Status|Final evidence / outcome|
|---|---|---|
|3.1|COMPLETE|Native0082/b1debec baseline, actual361-path baked manifest, fixed resource/database/catalog identities; reference293/293 correct, failed tails retained.|
|3.2|COMPLETE|Eight interleaved120s A/B/C/D runs,10788/10788 correct, allfullgatesFAIL. Two workers outperform one at matched budgets; no precise B/D pool-size aggregate gain claimed.|
|3.3|COMPLETE|Bounded first/continuation/control/persistence/PIT/facet/release/queue/signing/dispatch traces; no dropped events/engine overlap. Signing~0.2ms p95; no conventional cursor defect demonstrated.|
|3.4|COMPLETE|D=2×pool3/overflow0, API1.5CPU/768MiB selected. Qualification application/test role images pinned tob1debec; stalec11 localtag preserved. Native entrypoint and all-worker durable-cursor replacement pass.|
|3.5|FAILED_TESTS|All requested1/5/15-user cells measured at500/5K/50K; S1/S2one/fivepass, all15-userrowsfail. S3fullmetadata150000active+26tombstones matches; eligibleoffers0dueexpiredvalidity, PRD-NEWmetadata-only. AllS3rows explicit unqualified diagnostics, originalgatesseparate.|
|3.6|COMPLETE|Separate60s fixed→2CPU→fixed→2CPU sensitivity reduces throttling/tails in adjacent pairs but allfullgatesfail; hostvariation/throughputlimits retained. No CPU increase promoted.|
|3.7|COMPLETE|71selectedpool3testsPASS; unchanged default-specificpool5test initiallyfailedwrongenv thenseparate1PASS. No assertionweakened. Native smoke329/329; idle replacement119/119; all-worker cursor/replay/facet/release probePASS. Ruff/374format/mypy142/ComposePASS. Inherited1317PASS/3skip whole-suite source unchanged; no fresh full-suiteclaim.|
|3.8|COMPLETE|PHASE-3-CONCURRENCY.md A–S, raw/derived evidence, allcohortgates, exacthandoff andpreservationaudit. OnlyhealthyretainedPG/OpenSearch/Kafkarunning; sessions/leases/openclienttransactions0. NoPhase4/5.|

Final evidence: [Phase3report](performance/PHASE-3-CONCURRENCY.md), [campaignresult](evidence/phase-3/campaign-result.json), [allworkloads](evidence/phase-3/measurement-tables.md), [allcohort/resourcegates](evidence/phase-3/cohort-and-resource-tables.md), [effectivepinneddeployment](evidence/phase-3/effective-deployment.json), [finalaudit](evidence/phase-3/final-verification.json).24timedworkloads19447/19447correct,2280scheduledseconds, plus119post-idlereplacementoperations anduntimedall-workercursorprobe. No releasequalification. Next: resolve S3expectedeligible set/validity through supported paths; correlate remaining pagination critical paths without relaxing400/800ms,success99%,tenant/query/securitygates. Stop beforePhase4.


## P3.5 — Search and pagination stabilization

Scope: laptop-first SMB deployment, existing three valid 5K catalogs; two workers × pool3, overflow0, API1.5CPU/768MiB. No Phase4A data repair, five-tenant campaign, new services or authority relaxation. Engineering completion and original400/800ms qualification are separate.

|Task|Status|Objective / dependencies|Source / invariants / validation|Evidence / result / next action|
|---|---|---|---|---|
|3.5.1|COMPLETE|Freeze actual inherited workspace and optimized image before traffic.|Preserve historical files/catalogs; verify0082, image, limits and live eligibility.|Original image/schema, live eligibility and limits verified; frozen manifests and effective-deployment.json.|
|3.5.2|COMPLETE|Correlated pagination cost map; depends3.5.1.|Reuse complete Phase3 traces; no additive stage percentiles.|exclusive-pagination-cost-map.json ranks correlated exclusive intervals; no summed stage percentiles.|
|3.5.3|COMPLETE|Snapshot-bound exact facet reuse; depends3.5.2.|Owner/RLS, query/config/security/generation/PIT/fixed-expiry and byte bounds; replay/restart tests.|indexed.py + migration0083; bounded exact durable facets, replay/restart and authority preservation PASS.|
|3.5.4|COMPLETE|Evaluate redundant OpenSearch exchanges; depends3.5.2.|Exact totals, complete shards, bounded enumeration and cleanup.|Measured bounded-facet pagination8→6adapter requests; continuation aggregation2→0; first-page exact work retained.|
|3.5.5|COMPLETE|Measured application overhead; depends3.5.2.|Keep API serialization/auth contracts.|Oversize extra traced allocation9160444→322bytes; metadata CPU measured; broad refactors rejected.|
|3.5.6|COMPLETE|Residual cursor/control cost; depends3.5.2.|Both live boundaries, no engine-time connections, admission/release unchanged.|17SQL/five transactions preserved; direct WalSync tail evidence; storage/VM cause needs bounded follow-up.|
|3.5.7|FAILED_TESTS|Controlled repeated fixed-resource candidate measurements; depends3.5.3–6.|Same cases/think time/releases/tenant-query gates; repeated120s/u15.|31timed workloads24437/24437correct; repeated final120s/u15 original aggregate/cohort gates FAIL; all raw samples retained.|
|3.5.8|COMPLETE|500-product1/5/15-user checks; depends3.5.7.|No catalog modifications; complete gates.|500/u1/u5/u15 and u1 repeat measured; u5 passes full gates, u1/u15 fail; fixtures unchanged.|
|3.5.9|COMPLETE|Security/correctness, migration, Ruff/strict mypy/full suite; depends implementation.|No weakened assertions; record exact commands/counts.|88focusedPASS; full1337PASS/3SKIP; migration/Ruff/format/strictmypyPASS. Exact commands/results retained.|
|3.5.10|COMPLETE|Final report and reproducible Phase4A handoff; depends all above.|Preservation audit; qualification separate.|performance/PHASE-3.5-STABILIZATION.md A–Q and final-verification.json PASS; stop before Phase4A.|

P3.5 checkpoint: 3.5.1 verified original b1debec image/schema0082, retained service limits and complete current500/5K eligibility/content scans. 3.5.2 complete baseline-detail-r2 correlated timeline; stage distributions in pagination-attribution.json (nested, not additive). First/continuation HTTP medians116.6/110.0ms, facet envelopes26.1/20.1ms; required live control envelopes remain material. Initial baseline attempt stopped before traffic while read-only coverage probe was active. Snapshot implementation/migration0083 underway; migration round-trip2PASS/10warnings, pure16PASS/1live deselected. Initial migration setup lacked worker bootstrap env and initial pure budget test used an invalid Settings value; both failures retained and corrected.

P3.5 checkpoint: focused-tests80PASS/2upstream warnings (270.78s). Authority/SQL counts, lost-ACK cleanup, exact/grouped facets, expiry/replay/ownership, corruption and no engine-time connection ownership preserved. 3.5.5/6 COMPLETE investigation: existing signing/query CPU and metadata encode/restore diagnostics do not justify broader Python/control refactors; no extra SQL or authority caching retained. Final snapshot follow-up, interleaved controls/candidates,500 checks and full-suite run proceed sequentially in phase35_finish.

P3.5 checkpoint:3.5.3 COMPLETE implementation/correctness; final candidate snapshot13PASS (48.23s), including durable response/replay/final/release, foreign owner/query, legacy fallback and mid-continuation revocation/rotation/suppression. Final source imagee4ba519; no process cache dependency. Controlled resource/performance acceptance remains3.5.7. Detailed candidate and fixed-resource interleaved campaign underway; full suite queued strictly after benchmarks.

P3.5 checkpoint:3.5.4 COMPLETE; exact correlated pagination adapter requests8→6 (first4unchanged, continuation3→1, release1unchanged), continuation aggregation executions2→0. Repeated120s fixed-resource primary pair p95/p99 control705.1/1011.4→candidate596.4/876.3ms; reversed paircontrol589.5/971.9→candidate541.5/930.9ms. Every operation correct; original engineering gates remain FAILED_TESTS. Throughput11.47→11.79 and11.80→11.79ops/s does not uniformly improve. Candidate retained for deterministic request/resource reduction and repeated latency direction; no exact host-independent speedup claimed.500 and5K/u1/u5 measurements now running.

P3.5 residual-cost finding: first5K/u1 run100/100correct butp992255.9ms andmax6280.8ms; retained asFAIL. Matched observer captures24activeCOMMIT/WalSync states (no blockers) inside theworst operation; first/continuation/release commit envelopes~1363/4026/712ms dominate, while continuationengine12.7ms. This proves WAL durability synchronization waiting in this event, not a specific host/device root cause. Preserve fsync/live boundaries. One same-config120s/u1 repeat added afterscale, beforefull suite, to distinguish recurring versus transient tail; originalfailure retained. Evidence commit-tail-investigation.json and raw observer/resources.

P3.5 final-review correction: preliminarye4ba encoder built an oversized cache copy before rejecting it. Added conservative JSON/UTF-8 size preflight before model_dump/serialization, preserving exact recomputation. Direct prepared-public-response experiment reduces peak extra traced allocation9,160,444→322bytes for4×1000oversized buckets; both return no stored snapshot. Four new preallocation/escaping/Unicode tests; pure12PASS/5live deselected. Earlier full-suite intentionally interrupted after95PASS, exit2 (not a full PASS), cleanup inventory unchanged. Earlier images/raw runs retained. Final image31379c6; fresh pool3focused regressions, fixed-resource final comparisons/scale/restart, then full suite queued. No architecture/durability change.

Final bounded candidate checkpoint: pool3 focused88PASS/2upstream warnings in305.93s. Source image31379c6, migration0083unchanged. Newguard rejectsoversizebeforeallocation; exact fallback/escaping/Unicode tests pass.3.5.3 COMPLETE implementation/correctness; final3.5.7/8 measurements and3.5.9 full regression remain pending. Every preliminaryfailure/measurement remains retained.

Final measurement work complete:31timed runs24,437/24,437correct (all preliminaryandfinalsource outcomes retained). Final31379c6 aggregate-light pairs:control604.4/987.8→candidate644.2/932.5ms; reversedcontrol882.9/2007.8→candidate644.0/903.0ms. Finalnative/default-off pairs:control633.8/954.6→candidate486.2/818.9ms; reversedcontrol540.0/882.0→candidate532.7/827.6ms. BothmodesFAILoriginal400/800ms pluscohortgates; aggregate-lightp95regression explicitlyretained. Nativeworker replacement/replay/facets/releasePASS.500/u1anditsoneboundedrepeatbothFAILfullcohortgatesdespiteimprovedrepeataggregate187/280ms;500/u5PASS222.6/334.7ms,500/u15FAIL543.2/812.9ms.3.5.8COMPLETEvalidation;3.5.7FAILED_TESTSqualification. FinalRuff/format/strictmypy142PASS. Freshfullsuiteongoing; nofullsuitePASSorengineering-completionclaimyet.

Regression checkpoint: first final-image full suite finished1FAILED/1336PASS/3SKIP/16warnings in4573.45s; unchanged projection worker test exceeded20-second join deadline. Established2CPU/1536MiB runner isolatedcase alsoFAILED in24.55s, rejecting resource-limit-only explanation. Diagnostic childstacks at12s show imports/compilation/Pydantic construction before databasework. Sameimage/code/assertions/deadline with explicit temporary bytecodeprecompilation:1PASS/2warnings in15.10s. Freshcomplete suite nowuses establishedrunner plus documented bytecodepreparation; allfailed attempts preserved, no engineering-complete claim yet. APIbenchmark ceilings remain1.5CPU/768MiB.

P3.5 implementation and evidence index (objectives, dependencies, status and invariants are in the task table above):

|Task|Source changes|Tests / benchmark evidence under evidence/phase-3.5|Result|Remaining problem|Next action|
|---|---|---|---|---|---|
|3.5.1|Read-only phase35_coverage/campaign helpers|inherited-manifest.json; final manifests; coverage scans; effective-deployment.json|Original optimized bytes and fixed limits verified; current500/5K eligibility verified|50K expired fixture remains outside scope|Use frozen manifests and new labels for future comparisons|
|3.5.2|phase35_cost_map/attribution helpers|exclusive-pagination-cost-map.json; pagination-attribution.json; baseline-detail-r2|Complete correlated first/continuation/release path partitioned without adding percentiles|Residual scheduling/transport cannot all be labeled CPU|Use trigger-correlated traces for further bounded investigations|
|3.5.3|search/indexed.py; database schema marker; migration0083; test_phase35_facets/migration|final-focused-tests.log; migration tests; encoder-memory-comparison.json; final native restart probe|Exact owned bounded snapshot reuse; large/legacy fallback; restart/replay preserved|Large snapshots intentionally recompute|Keep size, ownership, authority and fixed expiry contracts|
|3.5.4|Same snapshot reuse; phase35_exchanges helper|opensearch-exchanges.json; final-candidate-detail|Measured ordinary pagination8→6adapter requests, continuation aggregation2→0|First-page exact enumeration and necessary empty-tail calls remain|Separately evaluate compatible hit/facet request fusion with unchanged bounds|
|3.5.5|Conservative preallocation guard; shared strict metadata adapters|final-facet-metadata-cpu.json; encoder-memory-comparison.json|Oversize extra traced allocation9160444→322bytes; broad refactors rejected|Other response/scheduling costs persist|Profile only a newly identified bounded opportunity|
|3.5.6|No authority/transaction reduction retained|final-focused-tests.log; commit-tail-investigation.json|17application SQL statements/five transactions preserved; no engine-time checkout/canonical verification|Observed COMMIT/WalSync tail; physical cause unresolved|Correlate WAL/VM/block synchronization without reducing durability|
|3.5.7|phase35 campaign/runtime/run/analysis helpers|analysis.json; cohort-and-resource-tables.md; all31raw runs|24437/24437correct; repeated final120s/u15; original qualification FAIL in light and native modes|Required aggregate/tenant/query tail gates fail|Carry exact failed baseline forward; do not expand into Phase4A|
|3.5.8|Same frozen candidate and existing500fixtures|final-candidate-n500-u1/u5/u15 and u1-r2; historical comparisons retained|Full small-catalog matrix measured; u5PASS, u1/u15FAIL required gates|Low-count tail variability; passing aggregate repeat still fails cohorts|Retain every failure; no statistical speedup claim|
|3.5.9|New snapshot/migration tests; historical Phase2 test explicitly targets0082|final-focused-tests.log; completion-static-results.json; isolated-full-suite-result.json; failed attempts and regression-harness-decision.md|Focused88PASS; Ruff/format/strictmypy142PASS; fresh full suite: 1337 passed, 3 skipped, 16 warnings in 2933.81s (0:48:53)|None; both retained-probe failures preserved|Completed bytecode-prepared full suite and cleanup audit; no weakened assertions|
|3.5.10|PHASE-3.5-STABILIZATION.md; TASKS/PROGRESS; DECISIONS D05/D06|Report A–Q; final-verification.json PASS|Report A–Q and preservation audit COMPLETE; engineering COMPLETE, performance FAILED_TESTS|Required latency/cohort gates remain failed|Stop before Phase4A; retain exact reproducible failed baseline|

Regression checkpoint: retained-probe bytecode-prepared full run finished1FAILED/1336PASS/3SKIP/16warnings/2cleanup errors in4463.24s. Earlierworker case nowPASS; existing snapshotapply requestreturned503/DURABILITY_UNAVAILABLE and a pending committedrow causedfixturecleanupFK errors. Its5.79-second request-to-cleanup timing isconsistentwith5.5-second clientdeadline/lostACK, but actual handledSQLAlchemyexceptionwasnotlogged, so causenotproved. Only recorded testtenant UUIDs77ce51be-78a9-46a9-aa6b-2ed94ab78317 and8768bdb4-b768-4071-a27d-44084b700760 werecleaned; protectedinitialtenantsetexcluded and retained-before-upgrade inventoryrestoredexactly. Correcting full-suiteharness fromfocusedprobe toexistingisolated tests/test-postgres/test-opensearch/test-migrate roles; sameimmutable31379c6 source and unchangedassertions/deadlines. Fullregression/engineeringcompletion remainpending. No productionlimits/durability/benchmark outcomeschanged.

P3.5 final checkpoint: ENGINEERING COMPLETE; original PERFORMANCE QUALIFICATION FAILED_TESTS. Fresh immutable31379c6 full regression: 1337 passed, 3 skipped, 16 warnings in 2933.81s (0:48:53); exact command/result in evidence/phase-3.5/isolated-full-suite-result.json. Existing isolated full-suite test roles with test-runner2CPU/1536MiB and temporary bytecode preparation; APIbenchmarks stay2workers×pool3, overflow0,1.5CPU/768MiB. Earlier full runs each1FAILED/1336PASS/3SKIP remain preserved; the second also had2cleanup errors, then only its two recorded test UUIDs were removed and original retained inventory restored exactly. No assertions/deadlines weakened. Focused88PASS, migration round-trip2PASS, Ruff/format/strictmypy142PASS. All31timed workloads24437/24437correct. Ordinary bounded-facet pagination8→6OpenSearch requests; continuation aggregation2→0; oversized extra traced allocation9160444→322bytes. Finalnative120s candidate p95/p99486.2/818.9 and532.7/827.6ms; original400/800/cohortgatesFAIL. Aggregate-lightp95 and nativepaginationp99 regressions are explicit. Remaining WALsync/host-quota/first-page costs require bounded subsequent investigation, not weakened durability. Final report performance/PHASE-3.5-STABILIZATION.md and final-verification.json complete; inherited unrelatedbytes, catalog/head/work inventories, forcedRLS/privileges preserved; zeroowned sessions/leases/openclienttransactions, only originalhealthy3servicesrunning. Phase4A notstarted; stop.


## Phase 3.6 — baseline checkpoint and bounded WAL diagnosis

Starting state: main at 1ce46714f4adfae4e709f2accf3020359f1a3a9c; accumulated Phase1–3.5 source, schema0083 and failed original latency qualification. Final report: performance/PHASE-3.6-WAL-DIAGNOSIS.md. Evidence: evidence/phase-3.6/. No production behavior, settings or catalogs changed.

| Task | Status | Objective / actions / evidence | Findings / uncertainty / tests / next action |
|---|---|---|---|
|3.6.1|COMPLETE|Categorized1,234 inherited paths; private-value/JWT/key screening; starting-inventory.json.|All364 tested source hashes match; private runtime excluded. No unrelated tracked changes identified.|
|3.6.2|COMPLETE|Explicit reviewed paths checkpointed at6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67; checkpoint-paths.json.|Rebuild from committed source PASS; preserve historical whitespace warnings. Final evidence/report commit follows; no push.|
|3.6.3|COMPLETE|Historical incident, livePG17.9 WAL/IO/bgwriter/checkpointer/database counters; before/after/final snapshots.|Timing already enabled; historical24WalSync samples confirmed; original per-transaction WAL/checkpoint deltas unavailable. Physical cause remains unknown.|
|3.6.4|COMPLETE|Read-only Docker/VM/named-volume/filesystem/device/PSI inspection; storage-topology.json.|Data/WAL shareguestext4 volume; hostSSD/VM path verified. No physical-layer root cause proved; monitor recurrence.|
|3.6.5|COMPLETE|Two30s/u1/5K runs, unchanged selected image/two workers/pool3/limits; diagnosis-analysis.json.|53/53correct,104/104HTTP correlations,41releases204, no dropped events. Two briefWalSync samples; multi-second stall not reproduced. Overlapping eligibility query/offline build disclosed; no capacity claim.|
|3.6.6|COMPLETE|Prioritized decision table in reportJ; no speculative fix.|Retain durability and architecture; prepare bounded monitoring. Physical cause and future slow-event PID joining NEEDS_FOLLOWUP.|
|3.6.7|COMPLETE|Committed/rebuilt364-path manifest checks, schema0083, RLS10tables, unchanged inventories and zero sessions/leases/opentransactions.|New Ruff/format/strictmypy142/head checksPASS; historical1337PASS/3SKIP reused, not rerun. Phase4A conditional on synthetic renewal/monitoring; not started.|

Phase3.6 engineering COMPLETE; historical original latency qualification remains FAILED_TESTS. Root-cause identification and larger-fixture preparation remain NEEDS_FOLLOWUP as described in the report. Final report/evidence commit is the closing commit in Git history; exact paths and starting state are preserved. No branch change or push.


## 2026-10-20 — Phase 3.7 started

Baseline audit and bounded first-page request-fusion investigation IN_PROGRESS. Starting HEAD `7e67e9665092c2a74fa2f1b23cb7a82df23a2bbb`, clean worktree on main. Tasks 3.7.1–3.7.11 tracked in the Phase 3.7 report; original performance gates remain frozen. No Phase 4 implementation or remote push.


### Phase 3.7 task ledger

Shared source scope: no production, migration, dependency or shared-test changes retained. New helpers are `qualification/kafka/phase37_*.py`; sanitized records are `evidence/phase-3.7/`. Final findings/tests/commands and risks are detailed by section in `performance/PHASE-3.7-FINAL-QUALIFICATION.md`. Historical phases and failures above remain unchanged.

|ID|Objective|Dependencies|Current status|Source changes|Tests / benchmark evidence|Findings / remaining risks|Decision|
|---|---|---|---|---|---|---|---|
|3.7.1|Verify and freeze baseline|Phase3.6|COMPLETE|Baseline/coverage helpers only|starting-baseline.json; coverage-n500/5000.json|HEAD7e67e96;364paths match both images;schema0083;all6 catalogs eligible. Validity expires.|Use tested31379c6 control; rebuild not independently qualified.|
|3.7.2|Investigate first-page fusion|3.7.1|COMPLETE|Bounded fusion diagnostic only|fusion-probe.json and command/log|PIT + hits/exact total + initial + terminal facets. Representative fusion matches; shared-byte guard differs.|Reject unconditional fusion.|
|3.7.3|Retain only safe optimization|3.7.2|COMPLETE|None in production|Synthetic real-adapter boundary rejection; live9replays|Independent1.26MB bodies fit;2.52MB fused fails2MiB guard. Conditional fallback/deadline safety unproved.|Keep existing implementation; no new campaign.|
|3.7.4|Focused correctness|3.7.3|IN_PROGRESS|No shared tests changed|Fresh focused run pending; unchanged historical coverage retained|Exact facets/replay/owner/revocation/SQL17/no engine-SQL overlap need fresh focused gate.|Run established focused selection after traffic.|
|3.7.5|Bounded WAL observability|3.7.1|IN_PROGRESS|Reuse existing diagnostics|Per-run before/after PG; separate30s detail pending|No durability change; historical physical cause unknown; backend correlation limited.|Preserve bounded diagnostics; no root-cause campaign.|
|3.7.6|Matched comparison if candidate retained|3.7.3,3.7.4|IN_PROGRESS|Campaign wrapper only|Final native5K/u15 completed1368/1368;842.2/1312.7ms|All original latency gates fail. No retained candidate; paired campaign condition not met.|Skip redundant candidate pairs; finish selected-source analysis.|
|3.7.7|500-product regression|3.7.1,3.7.3|IN_PROGRESS|None in production|Native1/5/15users60s planned|Eligible fixture; historical comparisons unpaired; small-cohort tails uncertain.|Retain every sample and cohort gate.|
|3.7.8|Final correctness/security/static gate|3.7.4,3.7.5,3.7.7|PENDING|None in production|Focused/static pending; historicalfull1337/3skip/16warnings|Exact364path identity justifies full-suite reuse; no new whole-suite claim.|No test weakening; source/schema/security unchanged.|
|3.7.9|Final qualification decision|3.7.6–3.7.8|PENDING|Report only|Fresh native original gates FAIL|Engineering completion and release qualification separate; WAL risk persists.|No performance PASS or product-readiness claim.|
|3.7.10|Freeze and local checkpoint|3.7.8,3.7.9|IN_PROGRESS|Manifest/evidence/docs only|starting manifest complete; finalaudit pending|Private/runtime/credentials excluded; imageIDs local-only.|Explicit reviewed staging; local commit; no push.|
|3.7.11|Database-per-tenant handoff|3.7.1,3.7.2|COMPLETE|Planning document only|DATABASE-PER-TENANT-HANDOFF.md source map|Current auth/canonical/outbox/generation/cursor transactions cross naive split; shared WAL/CPU/IO persist.|ADR/authority/atomic-unit decisions before routing; noPhase4code.|


### Phase 3.7 closing status — authoritative final ledger

The initial task table above records the in-progress checkpoint. The following closing statuses supersede it. Engineering **COMPLETE — PERFORMANCE FAIL**; original release qualification **FAILED_TESTS**. No production/shared-test/schema changes were retained and no Phase 4 implementation began.

|ID|Final status|Final evidence / decision / remaining risk|
|---|---|---|
|3.7.1|COMPLETE|Starting HEAD7e67e96;364paths verified in host/commit/both images;schema0083;500/5K full scans pass all6 tenants. Expiry must be rechecked before replay.|
|3.7.2|COMPLETE|Live9 fusion replays preserve hits/totals/initial buckets; four first-page roles traced to source/captured requests. Terminal enumeration remains.|
|3.7.3|COMPLETE|Unconditional fusion rejected on the shared streamed-response limit. No production change; conditional safety/performance not established.|
|3.7.4|COMPLETE|Fresh focused88PASS/2upstream warnings/318.26s/exit0. Existing exact facets, replay/owner/fencing, failure cleanup and17SQL/no-engine-overlap assertions unchanged.|
|3.7.5|COMPLETE|Separate30s diagnostic26/26correct;51HTTP correlated;commitmax21.50ms;0sampled WAL waits/threshold records; historical multi-second stall not reproduced, physical cause still unknown.|
|3.7.6|COMPLETE|No candidate retained, so matched pairs omitted after targeted rejection. Final native5K/u15/120s1368/1368correct,p95/p99842.2/1312.7ms FAIL. No causal comparison claim.|
|3.7.7|COMPLETE|Native500/u1,u5,u15/60s:53/53,255/255,647/647correct; full original gates PASS/FAIL/FAIL. All cohorts retained; historical comparisons unpaired.|
|3.7.8|COMPLETE|Fresh focused88PASS; Ruff/373-file format/strictmypy142/head0083 PASS. Exact unchanged source/image justifies historical full1337PASS/3SKIP/16warnings reuse, not a newly executed full suite.|
|3.7.9|COMPLETE|Explicit ENGINEERING COMPLETE — PERFORMANCE FAIL. Original400/800ms,99%,cohort/exactness/security gates unchanged; commercial performance NOT QUALIFIED; WAL/host/quota risks retained.|
|3.7.10|COMPLETE|Final manifests/raw evidence/preservation/privacy audit pass; reviewed explicit paths checkpointed locally. Commit IDs in closing-checkpoint.json and Git history; private/runtime state excluded. No push.|
|3.7.11|COMPLETE|DATABASE-PER-TENANT-HANDOFF.md maps transactions/FKs/authority/pools/workers/migrations/recovery and implementation dependencies. Shared-instance CPU/WAL/IO bottlenecks persist. Planning only.|

Final source scope: diagnostic/reproducibility helpers, report, handoff, appended ledgers and sanitized evidence only. Tests and benchmark commands, exact outcomes and limitations: `performance/PHASE-3.7-FINAL-QUALIFICATION.md` A–Q and `evidence/phase-3.7/COMMANDS.md`. All previous phase reports/failures and original ledger prefixes are preserved. Stop before Phase 4 implementation.
