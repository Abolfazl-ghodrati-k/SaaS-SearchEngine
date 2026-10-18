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
