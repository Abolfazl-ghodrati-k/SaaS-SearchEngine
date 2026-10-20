# Progress ledger

## 2026-10-16 — Planning milestone

- Current task: T00 IN_PROGRESS. Complete T00–T16 dependency plan created before implementation.
- Completed tasks: none.
- Latest changes: created migration documentation and qualification ledger.
- Tests executed: none; repository audit starting.
- Known problems: historical 50K coverage and v48 latency failures reported by request; current runtime not yet inspected.
- Fixes attempted: none.
- Next: source/migration/runtime audit, then T01.
- Decisions: approved Kafka transport and indexed-snapshot eventual catalog consistency; delivery integration selection pending audit.
- Preservation: initial git status was clean. Historical docs and evidence retained.

## 2026-10-16 — T00 audit complete; environment failure retained

- T00 COMPLETE: source/migration audit and reuse decisions recorded in ARCHITECTURE.md and DECISIONS.md. No application code changed before this audit.
- T01 IN_PROGRESS: pinned KRaft broker/topic configuration and smoke qualification preparation.
- Audit found durable SQL leases, external projection versions and retained tombstone documents to reuse; found canonical verification/aggregation/snapshot reconstruction and pooled-connection occupancy to remove from experimental serving.
- Found T10 gaps: dependency-only drift and reverse index extra-document discovery.
- Runtime: Docker 29.8.1, 8 CPUs, 25,196,257,280 bytes RAM; no app services/images currently running; historical volumes retained.
- Attempted app build: FAILED, registry CDN returned HTTP 403 while resolving pinned Python base image. Full output `/tmp/kafka-migration-build.log`. No baseline test count exists for this run. Investigating local Python environment and broker pull independently; no qualification inferred.
- Next: T01 runtime/config tests, then transactional transport evidence (T02). No additional architectural approval required.

## 2026-10-17 — T01 broker qualification; implementation milestone

- T01 broker smoke PASS: pinned Kafka 4.1.2 started with retained volume; topics initialized twice; acknowledged message consumed; stopped broker unavailable; same message consumed after restart. Evidence `/tmp/kafka-migration-kafka-smoke-final.log` (original failed pulls/health-probe timing retained separately).
- Focused infrastructure tests: `.venv/bin/pytest -q tests/test_kafka_infrastructure.py` → 4 passed in 0.22s. Standalone and merged Compose validation, shell syntax passed.
- Local Python dependencies recovered from exact-version cache plus configured package mirror. confluent-kafka 2.12.2 / librdkafka 2.12.1 installed and locked. Strict mypy currently passes 137 source files; full-tree Ruff passes 332 files.
- T02/T03/T04 in progress: migration 0072 atomically captures existing projection/fanout/index intents; publisher acknowledges only after broker callback; consumer invokes original fenced handlers with exact intent claims. Runtime and failure qualification pending.
- Independent staged T06/T07 preparation drafted behind SEARCH_INDEXED_ENABLED=false: indexed PIT pages, exact bounded composite facets and private cursor control metadata; grouping explicitly unsupported in experimental mode. No cutover. Required security/lifecycle/API qualification remains pending.
- Original Python/uv image pull recovered with unchanged pins; image build now installing dependencies. PostgreSQL/OpenSearch pull retry progressing. User authorized existing V2Ray use for network recovery; existing local Xray listener identified, no global settings changed.
- Ordinary build defect fixed: `.dockerignore` now includes Kafka infrastructure scripts required by tests.

## 2026-10-17 — first real integration run

- Command: isolated Compose tests, new infrastructure/transport/indexed/integration modules. Exact result: **2 failed, 32 passed**, 34.02s; `/tmp/kafka-migration-focused-live1.log`.
- Passing live evidence includes atomic commit/duplicate/rollback capture, rich root fanout capture, complete PIT pagination after a committed but unindexed canonical mutation, zero forbidden SQL on continuation, zero checked-out API database connections during engine calls, foreign cursor rejection and immediate source revocation.
- Two failures found PostgreSQL NULL parameter inference in delivery/handling acknowledgement SQL. Fixed with explicit integer/text casts; targeted rerun plus existing indexing/reconciliation/source-context regressions running. Failures remain retained.
- Recovery subtask added: capture reopens of completed/cancelled/quarantined SQL intents as transport replay of the same stable event. This closes repair-stranding in Kafka mode.
- Background reconciliation now compares freshly assembled catalog dependency content, covering changes that preserve product head revision. Reverse engine scan remains outstanding.
- Added visibility timestamp capture from existing visibility_progress; full freshness percentile/health qualification still pending.

## 2026-10-17 — repaired regressions pass

- Repaired transport acknowledgement SQL and related indexing/reconciliation/source-context regressions: **58 passed**, 57.07s, exit 0. Exact command/artifact: `evidence/T02-T08/kafka-migration-focused-live2.log`.
- Fresh-development migration roundtrip attempt 2 failed because downgrade referenced the visibility trigger added after the earlier developmental schema had been applied. The existing database transaction rolled back and was preserved; added IF EXISTS to the new migration's downgrade. This is retained in `evidence/T02-T08/kafka-migration-schema-roundtrip2.log`; latest fresh roundtrip is being rerun before further tests.
- Kafka broker joined only the isolated qualification network to test real acknowledged transport. Added exact nested facet/offer comparison, SQL repair reopening, and real broker delivery cases.
- Source-wide indexed cursor quotas now count all current/old credentials through a narrowly scoped authenticated count function without exposing PIT ownership data.
- T01 now also verified compatible with healthy isolated PostgreSQL/OpenSearch. Original pins preserved; V2Ray SOCKS test reached registry's normal HTTP 401 authentication challenge, confirming connectivity. Registry retries ultimately recovered image downloads without global proxy changes.

## 2026-10-17 — real Kafka and nested search milestone

- Latest schema 0071→0073 roundtrip PASS, exit 0: `/tmp/kafka-migration-schema-roundtrip3.log`.
- Live focused integration with `KAFKA_TEST_ENABLED=1`, real broker on isolated network: **9 passed**, 38.98s, exit 0: `/tmp/kafka-migration-focused-live3.log`.
- Includes broker-acknowledged outbox delivery followed by actual Kafka consumption and durable projection handling; same event reopens on SQL repair; live OpenSearch exact nested facets/offer sort match the retained verified path; PIT/canonical divergence and revocation tests pass.
- Added degraded-backlog health and immediate suppression regression cases; latest focused run pending, then broad full regression gate. No benchmark is running concurrently with regressions.
- T03/T04 remain open for full failure/rebalance/outage/DLQ/lifecycle qualification. T06/T07 remain experimental; grouped pagination, broad performance and comprehensive lifecycle/security gates still required before cutover.

## 2026-10-17 — broad regression gate started

- Latest degraded-backlog and immediate-suppression live tests: **2 passed**, 19.20s; evidence/T02-T08/kafka-migration-focused-health.log.
- Collection: **1,193 tests**. Full suite rebuilding exact current image then running `COMPOSE_PROJECT_NAME=search-kafka-migration docker compose --env-file .env.example --profile test run --rm tests`; `/tmp/kafka-migration-full-suite1.log`. No concurrent benchmark workload.
- One old migration test assertion updated to current SCHEMA_REVISION instead of hardcoded 0071: its failed-downgrade invariant is unchanged, while the head now includes 0072/0073. Added tests cover the approved eventual snapshot contract; no old behavioral assertion weakened.
- Current docs/status/roadmap now link the approved migration rather than the superseded testing pause.
- The full-suite gate is an early regression milestone, not completion of T16 or release qualification; propagation/performance and remaining failure/lifecycle work remain open.

## 2026-10-17 — first full suite completed; follow-up qualification

- Complete standard suite on the 0073 implementation snapshot: **1 failed, 1,191 passed, 1 skipped**, 2,692.84s (44m52s). Original failure retained in evidence/T16/kafka-migration-full-suite1.log. The skip is the new optional real-broker case, which passed separately with KAFKA_TEST_ENABLED=1.
- Failure: the populated downgrade fixture for 0044 inserted a deliberately orphaned brand fanout. Atomic transport capture correctly rejected missing canonical ownership. Fixture now creates its canonical brand first; its original history-loss/refused-downgrade assertion is preserved. Targeted verification pending.
- New staged changes: 0074 exact grouped PIT continuation; 0075 bounded reverse scans/durable drift requests; 0076 guarded retention and persistent operational counters; 0077 bounded expired-session cleanup through worker-only scope-checked function. Schema head is now 0077.
- New local grouped/operational run initially found 2 failures (48 passing): a mutable exclusion-list reference in mocked request evidence and an incorrect test error accessor. Fixed immutable request-list capture and test accessor; repaired run **50 passed, 8 deselected**, 2.53s.
- Reverse/expiry pure tests: initial test accidentally matched the diagnostic word 'foreign' instead of sensitive input; corrected sentinel check. Latest **9 passed, 2 deselected**, 1.98s. No production assertion relaxed.
- Strict mypy PASS: 140 source files; Ruff PASS. Latest isolated focused regression now building/running against actual 0077 migrations. No benchmark concurrent with tests.
- Bounded reverse scans are integrated into the existing reconciler. Known stale products enqueue existing repair work; orphan/foreign/future-version findings require a managed replacement generation and are never directly overwritten/deleted. Automatic replacement-lifecycle completion remains an explicit open T10 item.

## 2026-10-17 — transport retention recovery edge closed

- Added scoped retention-gap recovery: if a broker low watermark has advanced past an unfinished delivered event, the bounded publisher reschedules that same retained SQL event identity. This covers byte-based retention during a long backlog, without requiring a new canonical mutation or prematurely acknowledging work. Recovery probes are rate-limited per tenant and keep bounded metadata.
- Added a live regression for low-watermark recovery; queued for the next focused run.
- Operational percentiles now explicitly cover the trailing 24 hours of intent creation; old completed backfill samples are counted separately. Old unfinished work remains in the oldest-age/backlog calculation across all history, so historical gaps cannot be hidden by the measurement window. Frozen freshness targets are unchanged; qualification remains false pending measured declared workloads.
- New reverse scan and expiry code passes strict mypy (140 source files) and focused pure tests. Latest 0077 live run is executing repaired migration-history cases after all earlier selected cases passed.

## 2026-10-17 — qualification harness and deployment gates

- Added append-only Kafka paired-load harness derived from the retained focused-v48 workload; original harness/evidence unchanged. Added S3 and 10/30/50 users while preserving frozen gates and public release cost. No timed benchmark has run yet.
- Added a separately declared fixed-resource single-host overlay totaling 7.5 steady-state CPU ceilings on the 8-CPU host. No production/HA claim.
- Base API now exposes SEARCH_INDEXED_ENABLED through Compose with default false in .env.example. Experimental enabling is explicit; normal cutover remains gated.
- Added Kafka handler regression across active/building generations, persistent tombstones and stale old-incarnation replay; queued with retention-gap test for latest focused run. No cross-tenant data or historical volume mutation was performed for harness preparation.

## 2026-10-17 — latest focused pass and fault probe

- Latest focused run with retention-gap recovery, active/building generation handlers, delete/recreate and late old-incarnation writes: **58 passed**, 57.02s, `/tmp/kafka-migration-focused77b.log`.
- The initial host-controlled outage probe could not start because Docker Desktop does not share host `/tmp`. Broker was not stopped. Moved disposable runtime evidence under the shared workspace and reran without changing Docker settings.
- Removed the unused reserved retry topic from provisioning: durable SQL retries/source-partition replay need no separate retry service. Final minimal topics are shared changes and DLQ; six partitions each. Infrastructure tests rerun: **4 passed**, 0.13s. Initial three-topic draft evidence is preserved, not rewritten.
- Strengthened initial-page SQL instrumentation assertion in addition to continuation evidence. Full regression count is currently 1,240 before any further added tests.

## 2026-10-17 — real broker outage recovered

- Host-controlled broker stop/restart probe PASS: canonical create and publication both returned202 while Kafka was stopped; both durable SQL intents remained undelivered; after restart three messages (projection/publication/index) were handled and the product became search-visible.
- Final delivery/processing/visibility backlog0, dead letters0, persistent delivery-failure count1. The single indexed visibility sample was51.05366s from precommit intent creation, including outage/restart. This is one fault sample, **not** a qualified healthy-workload p95/p99 claim. `freshness_qualified=false` remains explicit.
- Exact result/log: evidence/T15/broker-outage-result.json and broker-outage.log. Synthetic fixture tenant/index resources cleaned; broker restored healthy; original application/history volumes untouched.
- Added literal publisher-process crash after broker acknowledgement/before SQL acknowledgement. The test will prove lease recovery replays the same event and duplicate delivery leaves one projection revision. Focused real-broker qualification pending before the next full suite.

## 2026-10-17 — software freeze for the next full gate

- Added strict required schema-version validation (reject boolean/unknown/missing versions) and proper malformed-intent validation. Transport/operations pure tests: **44 passed**, 0.88s; current strict mypy140 files and Ruff pass.
- Actual broker-offset probing now treats only never-used, truly empty partitions as zero-lag without inventing committed offsets. Unknown/out-of-range nonempty partitions still degrade health; retention excludes empty partitions without commit proof.
- Added bounded container-log rotation for broker, Kafka workers and qualification services. Declared resource/performance gates unchanged.
- Frozen image focused run now includes literal lost-ack publisher process crash, actual committed-group lag probe, all indexed contracts and repaired migration-history tests. Then final two-topic broker smoke and complete standard suite will run. No performance workloads overlap these checks.

## 2026-10-17 — acknowledged-delivery crash gate passed

- Frozen focused image: **103 passed**, 156.01s, including literal publisher process exit after broker acknowledgement but before SQL acknowledgement, retained-event lease recovery, duplicate delivery with one materialization revision, and actual committed-group offset probing. Evidence: `evidence/T03/focused-freeze1.log`. T03 now COMPLETE.
- Current standard suite collection: **1,245 tests**. Final two-topic smoke/restart check followed by complete suite2 has started; no concurrent benchmark or ingestion.
- Read-only inventory of retained schema0071 database confirms exactly **50,000 active canonical products per customer**, with 2/2/22 retained tombstones. All three retained original outbox populations are completed (302,603/302,305/302,004 respectively). These counts do not prove engine coverage or dependency correctness.
- Created a private 272MiB custom-format PostgreSQL backup before any schema change. `pg_restore --list` succeeds; SHA256 and manifest retained in ignored `qualification/kafka/.runtime/retained-pilot-before77/`. No schema upgrade performed. Pilot PostgreSQL will be stopped before full regression to avoid competing workload.
- Open gates remain replacement handoff/completion, fully bounded SQL-history retention, three-tenant independent engine convergence, full failure/security matrix, and the frozen performance matrix.

## 2026-10-17 — full software regression passes

- Final two-topic broker smoke/restart PASS. Complete standard suite2: **1242 passed, 3 optional real-broker cases skipped**,2622.48s,exit0. All three optional cases pass in the separate103-test real-broker run. Original full-suite failure remains retained. T16-A COMPLETE; release gate stays open.
- Established Ruff format/lint349 files and strict mypy140 files PASS; `git diff --check` PASS. An overbroad repository-root lint attempt scanned immutable historical evidence and found496 pre-existing style errors; no historical evidence rewritten.
- Backup verification correction: earlier checksum/272MiB size were recorded while the detached dump was still writing. Final dump is641057466 bytes. Initial checksum mismatch is preserved; full isolated restore (not just archive-list inspection) is now running before any retained schema upgrade. The earlier premature backup verification claim is superseded by this entry.
- Next: verify restored schema0071/catalog counts, upgrade the owned retained database to0077, start Kafka shadow workers, audit current engine coverage and repair supported paths. No normal serving cutover or timed benchmark has run.

## 2026-10-17 — independent convergence oracle checked

- Added read-only `qualification/kafka/convergence.py`: fresh canonical catalog assembly, full unfiltered owned-index snapshot, exact identity/version/content comparison, bounded disk ledger and before/after canonical/dependency/generation fences. The older materialization-based oracle is retained for paired workloads but is not sufficient alone.
- Real isolated probe PASS twice: fresh content converges; equally stale materialization/index content fails against fresh canonical title; injected extra engine document fails. No source/API behavior changed since the passing full suite. Evidence: `evidence/T13/convergence-oracle-probe.log`.
- Full backup restore continues through retained history tables; no retained schema upgrade has run. Original retained PostgreSQL/OpenSearch are started for read-only inspection; all application writers remain stopped.

## 2026-10-17 — scoped retained-backfill correction

- Added T03-C before first retained schema upgrade: migration0072 retains completed historical source work as already handled, but delivery claims currently ignore that proof and would replay hundreds of thousands of no-op events. Existing visibility progress is also not initially imported, making old completed index work appear newly stale.
- Implementing a narrow follow-up migration and claim/health correction: skip proven terminal handling in delivery, retain all source/transport history, import only exact generation/incarnation/revision visibility evidence, and expose excluded historical counts explicitly. Unfinished work remains deliverable; no synthetic broker offsets or completion timestamps will be invented. Earlier full-suite2 remains the prior-source software gate; new source requires focused/full qualification.

## 2026-10-17 — full backup restore verified

- Restored the entire641057466-byte custom-format backup into a new isolated scratch database with `pg_restore --exit-on-error`; exit0. Restored schema0071 and all three50K active counts plus2/2/22 tombstones match the source inventory. Final archive SHA256 verification PASS. Scratch restored database was removed after verification; original retained volume and private archive remain preserved. Evidence: `evidence/T13/backup-restore-verified.json`.
- Complete independent pre-upgrade convergence audit is running with writers stopped and a0.75CPU/768MiB driver ceiling. Each product is assembled from fresh canonical dependencies; this audit is correctness evidence, not a timed serving benchmark.

## 2026-10-17 — retained timing and live-backlog bookkeeping

- Added0078: partial live-delivery index and claims exclude proven handled/failed work without deleting historical evidence; import exact retained visibility proof with incarnation fences; completed superseded/old-incarnation outcomes are counted separately from current visibility obligations.
- Added0079: imported historical timing is explicitly excluded from new latency samples, and this scope propagates through fanout/projection/index children. Unlinked lifecycle seed/rebuild work cannot claim a new ordinary mutation time. New mutations retain causal precommit intent timing. Schema adapter now expects0079.
- Intermediate0078 focused run: **1 failed,49 passed,3 optional broker skips**,141.60s. Failure was a database-client commit deadline followed by retry statement timeout while restore cleanup/audit disk activity overlapped; exact failed log retained in `evidence/T03/focused78-failed.log`. No timeout or production correctness assertion relaxed.
- Paused the existing pre-upgrade correctness audit container (snapshot/driver retained) to isolate the new software tests. Current0079 focused run includes all real-broker cases and the new terminal-history/visibility/timing-causality regressions. Full latest regression required afterward; earlier0077 full pass is not relabeled as latest-source qualification.

## 2026-10-17 — follow-up software gate and fixture freshness

- Latest0079 focused run: **106 passed**,132.34s, including real Kafka lost-ack process crash, actual committed-group lag, terminal pretransport history, exact visibility import and incarnation rejection, causal timing inheritance and lifecycle-rebuild exclusion. Ruff353 files and strict mypy140 files PASS. T03-C COMPLETE. Full standard suite3 is now running in isolation; audit remains paused.
- Actual retained inventory:50,000 offers and50,000 inventory records per original customer; every offer-validity/commercial-verification and stock-verification window has expired. Evidence: `evidence/T13/offer-validity-before.txt`. Added T13-B to renew synthetic fixture timing through supported authenticated bulk CAS, preserving original history and query/cohort cardinality, before price/stock qualification. No data refreshed yet.

## 2026-10-17 — bounded next-stage workflow prepared

- Added one-shot dependent workflow `advance_after_regression.py`: verifies exact latest regression identity, frozen source/image, owned retained project and restored backup checksum; only then upgrades schema0079, resumes the paused read-only audit and starts the pilot broker/topics. It does not start application writers or change serving. Current status: waiting for suite3.
- Prepared `fixture_validity.py` for future supported bulk renewal: read-only frozen CAS preparation; immutable/checksummed event payloads and operation IDs; at most5000 mutations/operation and100/chunk; authoritative source credentials retained; rejects/conflicts stop. Help/lint/format pass. No retained fixture mutation has run.

## 2026-10-17 — generation-switch transport edge identified

- Source-grounded T09-C found that late pending index events for a newly retained generation cannot be claimed outside an exact rollback, but are not terminal and do not consume retry attempts. A Kafka partition could repeatedly seek that event. Existing SQL rows must remain available to rollback; simply cancelling or acknowledging without a durable wakeup is unsafe.
- Recorded the bounded deferred-outcome/wakeup correction and required race/recovery tests in `DEFERRED-GENERATION-WORK.md`. No source change to frozen0079 yet. Application writers remain off under the dependent bootstrap workflow, so this gap is not exposed to retained data while the current complete suite and offline audit progress. T09-C is an explicit engineering gate before worker/generation fault qualification.

## 2026-10-17 — deferred-generation fix prepared separately

- Prepared `evidence/T09/deferred-generation.patch`, not applied to current0079 source/image. Includes explicit transport outcomes, bounded same-identity wakeup on exact rollback eligibility, preservation of original source rows, producer-ack race/expired-lease fencing, and three integration scenarios using the supported managed rollback API.
- Isolated shadow-source strict mypy PASS141 files; Python syntax and patch applicability PASS. Runtime tests/migration for the patch remain pending. Current full suite3 and guarded retained-schema/audit bootstrap still use unchanged0079; application writers stay off.

- Prepared follow-up T05-B: original historical fanout has no creation timestamp/root receipt link, so its imported capture time cannot prove original mutation age. The pending0080 patch degrades unknown-origin unfinished work immediately and exposes that scope; it does not invent an old timestamp or use fresh repair latency as historical freshness proof. Fourth integration case prepared; not applied/run.

## 2026-10-17 — lifecycle qualification queued and retention gate clarified

- Latest prepared0080 shadow source passes strict mypy141 files. Four runtime cases and migration are still pending. One-shot `qualify_deferred_after_bootstrap.py` waits for the frozen0079 bootstrap, verifies patch/source hashes, temporarily pauses the read-only audit, reuses only the isolated smoke broker for synthetic SQL-fixture events, applies/tests the patch, and upgrades retained metadata only on a focused PASS. It restores the pilot broker and resumes unaffected read-only audit work even after candidate failure. Application writers remain off.
- T03 overall corrected to IN_PROGRESS: its delivery/crash/outage subgates pass, but bounded complete SQL transport-history retention is still a requirement. Added explicit T03-D linked to T11-B. Current conservative pruning deliberately cannot remove most retained source-linked history; no complete bounded-SQL-retention qualification is claimed.

## 2026-10-17 — exact-profile shadow workflow prepared

- Source audit confirmed the existing public lifecycle accepts a new activation intent/plan for the same published revision and compilation. This avoids the registry's intentional NO_SEMANTIC_CHANGE rejection and preserves weights/filter/facet/sort contracts.
- Added resumable `shadow_generation.py` build/ready/activate phases, exact source/compilation fences, public managed operations, private state preservation and recovery after an acknowledged activation whose local checkpoint was lost. Activation requires complete fresh convergence for the three exact target UUIDs. No retained shadow construction or activation has run.
- Extended future convergence runs with explicit owned shadow UUID maps and loaded-helper source hashes. Archived the exact earlier source/hash and Docker image for the already-running pre-upgrade audit before editing its mounted helper; the running process still uses that earlier loaded code. Help/lint/format pass; new shadow helper runtime probe remains due after isolated software qualification.

## 2026-10-18 — regression passed; bootstrap timeout recovery

- Frozen0079 full suite3 PASS: **1245 passed,3 skipped**,3091.98s. Three optional real-broker cases were separately included in the106-test focused PASS. Full-suite evidence is retained in T16/full-suite3.log.
- Overnight bootstrap command exceeded its1200s client deadline; dependent0080 qualification correctly stopped before applying source. Current authoritative database inspection confirms committed schema0079 and no blocked migration session. The pre-upgrade audit remains paused with its read-only transaction retained. Exact timeout cause is unproven; no data-loss or schema-failure claim. Retry evidence is separate, preserving original failure reports.

## 2026-10-18 — focused recovery gates executing

- Separate bootstrap retry succeeded against already-committed0079: exact source/image, restored backup, retained counts and final two-topic initialization verified (`evidence/T12/retry1/after-suite3.json`). Original timeout report preserved.
- Prepared0080 patch is now applied; isolated focused regression is running. The audit is paused during these tests; no application writers or serving cutover.
- Added executable isolated probes for exact-profile managed shadow construction/fresh explicit-generation comparison and literal consumer process exit after durable SQL handling but before offset commit. Runtime results remain pending; preparation is not qualification.
- Added T04-C: malformed/oversize/key-corrupt/authority-mismatched broker records must quarantine bounded broker-location evidence after acknowledged DLQ, without invoking foreign work or stopping a partition indefinitely. Authoritative unfinished SQL intent must receive bounded same-ID redelivery after a stalled/corrupt transport record. Database/engine operational errors must still leave offsets uncommitted. No source fix or PASS claimed yet.

## 2026-10-18 — dormant generation recovery qualified

- 0080 focused regression PASS: **152 passed**,462.58s, including all real-broker opt-ins, generation rollback/activation, catalog assembly and four new deferral/unknown-age scenarios. Ruff formatting/lint and strict mypy141 source files PASS. Retained metadata migration confirms0080; original owned canonical counts remain as recorded after0079. Evidence: `evidence/T09/retry1/`. T09-C and T05-B COMPLETE; overall lifecycle/freshness workload gates remain open.
- Prepared poison recovery shadow source: **17 passed,1 database-only skipped**,4.02s. An initial local import setup selected the original package instead of the isolated candidate; collection failed before tests and is retained. Corrected pytest source-root override, without changing assertions. New source is now applied for isolated SQL/broker qualification; no PASS for that layer yet.
- Three500-product validity preparation COMPLETE with **zero required mutations**. Canonical source/offer/inventory windows already exceed the required horizon; no receipts or fixture data changed. Full fresh S1 comparison and5K preparation are read-only and running.

## 2026-10-18 — complete fresh500-product comparison PASS

- Full independent comparison for all three500-product customers PASS: fresh canonical dependencies, materialization metadata/hash, unfiltered engine identities/versions/content, no extras/missing/duplicates, unchanged before/after canonical/control boundaries. Exact artifact: `evidence/T13/convergence-s1-oct18.json`. This establishes S1 data correctness, not timed performance or the50K gate.
- S1 and S2 validity preparations complete: **zero mutations required** across all three500-product and all three5000-product customers. Synthetic offer/inventory windows remain valid; no canonical data was changed (`evidence/T13/validity-{s1,s2}-summary.json`). Only original S3 renewal remains pending.
- Read-only plan evidence found stale planner statistics:500-row tenant estimate4; explicit bucket experiment chose a poor nested loop741.745ms. Refreshed statistics on six existing canonical/catalog relations, with no catalog content edits. Same diagnostic became24.96ms (tenant-only) /8.178ms (tenant+bucket). Individual fresh assembly reads0.084..0.926ms. These are diagnostics under concurrent correctness work, not benchmark p95/p99 or a product SLO PASS. No oracle source or correctness assertion changed.

## 2026-10-18 — poison recovery pass and shadow-oracle correction

- Applied poison/stalled transport recovery focused gate PASS: **84 passed**,93.69s, including real broker opt-ins, SQL same-ID recovery/expired-lease fencing, deferral and operational-error offset guards (`evidence/T04/recovery1/focused.log`). Scoped format/lint and strict mypy PASS. Final full regression remains due.
- Subsequent isolated shadow workflow successfully constructed/rebuilt/caught up/validated an exact-profile replacement through the public lifecycle, but its independent comparison failed for a **compiled title-only** fixture. The oracle incorrectly treated every compilation as a catalog schema; production conversion correctly admits catalog fields only for `catalog-index-*`. Fixed the oracle's schema selection to match the declared index contract, without weakening identity/version/content assertions. S1/S2 catalog-v2 proof logic is unchanged. Archived the prior helper source; running pre-existing audits retain their original loaded source provenance.
- Probe teardown also exposed a fixture dependency-order problem when a second managed baseline references the first generation. Added isolated candidate cleanup in reverse provenance order, before normal fixture teardown. No retained production history is deleted. Original failed evidence is preserved; managed shadow and consumer crash/poison broker probes will rerun.

## 2026-10-18 — runtime recovery and5K data gates PASS

- Repaired isolated shadow probe PASS: public same-profile baseline/plan/construction/rebuild/catch-up/validation/activation; explicit target fresh canonical/engine comparison passes and old source remains selected until managed activation. Original failed fixture rows were removed in exact dependency order from **search_test only**. Evidence: `evidence/T04/runtime2/shadow_probe.log`.
- Real consumer process exits23 after durable handling and before offset commit. Replacement member receives the uncommitted record after actual group reassignment; replay produces one projection and commits broker progress. Real poisoned authority-mismatched copy is DLQ-acknowledged without changing original SQL completion; bounded stalled recovery republishes the same identity and progresses on the same partition. PASS: `evidence/T04/runtime2/consumer_crash_probe.log`. T04-C COMPLETE; full OpenSearch/PostgreSQL outage/partial-failure matrix remains T04-B.
- Complete fresh5K data comparison PASS for all three customers: **5000 active canonical and5000 streamed engine documents each**, exact content/revisions/dependencies, no missing/extra/duplicate documents and unchanged boundaries. `evidence/T13/convergence-s2-oct18.json`.
- Shadow probe cleanup removed target SQL rows before the standard collector could see its physical index. Added explicit exact candidate index deletion to cleanup; one known isolated test index remains for cleanup and a final resource-inventory rerun after the timing diagnostic. This does not affect the separate retained pilot engine. No complete test-resource hygiene claim yet.
- Initial scoped S1 paired diagnostic is queued after runtime/data gates, with all correctness drivers paused during timing, frozen five cohorts/60s/1s think time/400ms/800ms/99% gates and fixed primary service ceilings. Pipeline workers remain stopped: this initial read-path diagnostic does not qualify ingestion/freshness or the full pilot matrix.

## 2026-10-18 — measured serving failure drives scoped control work

- Initial fixed S1/u1 paired diagnostic completes with100% correctness/success on both paths but **latency gates FAIL**. Verified p50/p95/p99 714.55/1221.33/1232.24ms; indexed171.81/721.89/9197.61ms. Raw samples, exact image/harness/target identity and resource observations preserved in `evidence/T14/s1-pair1/`. Workers stopped: this is a clean read-path diagnostic, not full pilot/mixed-load/freshness acceptance.
- Instrumented same-workload indexed repeat also FAILS:154.70/521.63/5244.64ms. Slow search connection occupancy3032.24ms versus SQL45.24ms / engine76.56ms / transaction body52.98ms, no pool waiting, canonical hot-path forbidden counters0. Separate stock-driver scratch200-commit probe p99 6.47ms; therefore completion-wait cause is not established by assuming slow disk or changing durability.
- T06-C source now combines admission acquisition/release with the existing initial/final authoritative transactions (four→two on successful normal searches). Initial/final credential, admission, generation and suppression checks remain; failed commits retain separately authenticated fallback cleanup. GET empty-result requests still consume/release admission. Added six focused live tests, including rollback after a release whose transaction fails to commit; no engine-time SQL connection permitted. Added payload-free transaction-finish timing. Scoped lint/format and strict mypy141 PASS; runtime qualification running in `evidence/T06/control1/`, not yet qualified.

## 2026-10-18 — audit scroll expiry isolated; next source gate

- Late-acquisition safety review moves the global admission-policy lock after all initial plan/artifact/cursor reads, immediately before transaction commit and engine I/O. This avoids serializing unrelated tenants behind compilation/continuation work; added a live ordering assertion. Source/static checks pass; new runtime gate remains due.
- Batched up to four independent composite facets per request; each keeps its own continuation,41-page/10K-bucket and aggregate-byte limits, reverse-nested counts and invalid-response checks. No short-page completion assumption. Local indexed units **8 passed**,0.73s; real-engine qualification pending.
- The original long-running S3 audit reached50,000 assembled products for its first customer, then its60s engine scroll expired while the audit process was paused for isolated work. HTTP404 terminated the incomplete audit; no full S3 result or qualification exists. The next control runner's attempt to pause that already-removed container failed before tests (`evidence/T06/control2/`). This is an orchestration/oracle recovery issue, not a canonical mutation or app failure. Original private ledger and logs are preserved.
- New control runner recognizes a missing completed/failed audit and records that condition explicitly. Upcoming audit work must use bounded canonical pages before materialization joins, avoid inherited per-row server cursors, and recover expired engine scans with a fresh complete pass; never infer convergence from the partial original ledger.

## 2026-10-18 — complete fresh S3 baseline comparison

- All three original 50,000-active-product tenants pass full fresh canonical/dependency assembly against their complete unfiltered active-generation engine snapshots. Exact document content, identities, revisions, tombstones, counts and before/after boundaries match; each engine scan completed on its first attempt. Evidence: `evidence/T13/convergence-s3-oct18-restart1.json` and `s3-restart1-supervisor.json` (20m16s, all writers stopped).
- This closes the pre-renewal baseline consistency comparison, alongside existing S1/S2 comparisons. Original S3 offer/inventory validity renewal, Kafka propagation, latency, failure and load gates remain open. No serving cutover was performed.

## 2026-10-18 — retention candidate and S3 renewal diagnostics

- T06-C/T07-C focused source gates COMPLETE: control3 reports56 passed/3 optional broker skips,185.29s, plus oracle/shadow/validity probes and before/after resource inventory. Actual pair2 still fails frozen latency gates (indexed119.16/644.84/2117.37ms p50/p95/p99,100% correctness). Added opt-in payload-free DBAPI commit/rollback/wait timers; static checks pass, new runtime measurement remains due.
-0081 retention remains a separately reviewable candidate, not an applied migration. Frozen scratch runs preserve all failed evidence. Last run4:13 passed,1 fixture failure after checking visibility immediately following an unrefreshed index write. Added explicit fixture refresh; original causal scope after parent collection still needs a successful rerun. Runtime-role seed forgery denial, existing visibility protection, batch/lock guards, stable projection/fanout/index replay, dormant/unresolved retention and empty round-trip cases passed in that frozen candidate.
- Current candidate additionally stabilizes seed timestamps across SQL session time zones, permits safe downgrade of redundant seeds only while identical original transport provenance survives, and prevents unproved visibility obligations from consuming every cleanup candidate slot. These changes and added regression cases are not runtime qualified. Candidate and repeatable scratch runner are now preserved under `qualification/kafka/candidates/transport_retention/` and `qualify_retention.py`; main/retained schema remains0080.
- S3 read-only validity preparation stopped at49,999 matching inventories, before a complete manifest or any mutation. Offline comparison proves the only missing identifier from the unchanged first-tenant expected set is `inv-PRD-NEW`. Historical `qualification/pilot/correctness.py` creates/publishes PRD-NEW without an offer/inventory. This suggests a fixture association assumption, but current live relationships still require confirmation. New bounded read-only `association_probe.py` is prepared. Partial payloads and original failure remain preserved; apply must not run from this incomplete preparation.
- A read-only Docker database-progress check was rejected because automatic approval review reached the account usage limit. The tool explicitly reported a review failure rather than an unsafe-action determination. No rejected operation was executed or bypassed. Already-started retention and preparation workflows completed, restored test dependencies and left retained data unchanged. New live reruns await approval-service availability; local source/static checks continue.

## 2026-10-18 — Docker checks resumed

- Automatic approval review is available again. Verified Docker daemon29.8.1 access using the normal approved tool path; sudo was not needed. Started frozen retention5 broad checks in a disposable database; retained pilot schema/data remain unchanged. A dependent retention6 run is prepared for the same source's real-broker checks and outbox identity round-trip, using only the isolated fixture broker.
- Bounded live read-only association diagnosis COMPLETE for PRD-NEW in all three S3 tenants: each retains50,000 active products, while PRD-NEW has zero offers and zero inventories. This confirms the historical product-only fixture; no catalog relationship was fabricated and no synthetic renewal was applied. Evidence: `evidence/T13/association-probe-oct18/result.json`. Renewal preparation must account for this declared absence while retaining exact product counts and the frozen price/stock query expectations.

## 2026-10-18 — retention Docker gates pass; rebuilt image under test

- Frozen retention5 broad scratch gate PASS:146 passed,3 optional broker skips,274.67s. Includes all17 retention cases, source/role/tenant guards, current visibility protection, exact replay after parent collection, timezone stability, safe/blocked downgrade, non-starvation, lifecycle and original migration-history regressions. Cleanup inventory passes and scratch database is removed.
- Retention6 stopped before tests because its fixture broker tried to bind the retained broker's occupied host port. Preserved failure evidence. Added `qualification/kafka/compose.fixture-broker.yaml` with no host binding; fixture clients use only their isolated network. Retained broker stayed running.
- Corrected retention7 real-broker follow-up PASS:21 passed,0 skips,57.46s, including all three former opt-ins (actual delivery, literal publisher crash after broker ACK, committed group lag), all17 retention cases and original outbox identity round-trip. Broker and test dependencies stop in cleanup; no fixture event was sent to the retained topic.
- Qualified migration/test source copied into the normal application chain as0081; readiness expects0081, and retention inspection labels its broader completed-transport scope correctly. Built image `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`; its own selected regression gate is running under `evidence/T03/image81/`. Retained database remains0080.
- Automatic approval review rejected the attempted retained-upgrade workflow, citing missing completed broker proof at that time and lack of explicit retained-schema authorization. That command was not executed. A safer workflow was approved to prepare/rebuild/test the source and collect read-only retained inventory, with no retained migration. Explicit approval for the retained upgrade will be requested only after the exact image finishes validation.

## 2026-10-18 — rebuilt0081 Docker checks complete

- Actual rebuilt image `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7` selected regression PASS:55 passed,3 broker opt-in skips,192.46s. Those three real-broker cases passed in the separate21-test gate. New image contains normal migration0081, the17 retention cases and DBAPI timing changes. Ruff386 files, lint and strict mypy141 PASS. Full latest-source regression remains open.
- Final inspection confirms only retained PostgreSQL/OpenSearch/Kafka running, all healthy. Test services and isolated broker are stopped; scratch databases/resources cleaned. Exact image ID matches the tested artifact (`evidence/T03/image81/environment-final.txt`).
- Read-only retained inventory confirms schema0080, all three50,000-active-product catalogs, tombstones2/2/22 and unchanged recorded head sums. Retained totals:1,174,302 outbox;1,174,557 fanout;233,770 index work;2,582,629 transport rows. No retained migration, cleanup, synthetic renewal or serving cutover was executed.
- Concrete pending action is recorded in `evidence/T03/image81/upgrade-plan.json`: apply the qualified0081 metadata migration, then verify schema/count/head-sum inventory; do not invoke collection or start writers. Automatic approval review requires explicit authorization for that retained schema change. All permitted preparation and Docker checks are complete before asking.

## 2026-10-18 — consolidated performance assessment

- Delivered PERFORMANCE-REPORT-2026-10-18.md from raw pair/cohort/phase/resource/freshness evidence. Latest clean indexed median119.16ms is5.55× faster than paired verified661.59ms; p95 improves40.4%, but p99 worsens70.3% and both frozen tail gates fail. Small samples and deliberate one-second think time prevent capacity/tail-stability claims.
- Diagnostic evidence localizes a3056ms request largely to2872ms transaction completion/pool return; SQL55ms, engine92ms, no pool waiter. Actual commit versus wider completion cause remains unproven. New image timers have not yet been exercised in a benchmark.
- Corrected stale main T14 header from PENDING/no workload executed to FAILED_TESTS with actual evidence. No source/runtime/data mutation was performed for this reporting request; retained upgrade remains awaiting explicit authorization.

## 2026-10-18 — explicit pilot upgrade and latest-image timing

- User explicitly approved the retained schema0080-to-0081 upgrade. Qualified image migration PASS with unchanged canonical counts/revision sums and outbox/fanout/index-work/transport counts (`evidence/T03/retained81/`). No collection, product mutation or normal serving cutover ran.
- Exact image c11c3d5 latest diagnostic: three500-product tenants, one concurrent user total,120s,107/107 correct operations; median109.11ms,p95226.91ms,p99302.20ms, all tenant/cohort gates pass in this sample. Additional payload-free PostgreSQL observer and diagnostics are declared; this is not the clean capacity result.
-128 timed search HTTP requests: median SQL24.81ms,OpenSearch23.10ms,commit6.48ms,rollback0.20ms; transaction completion p9913.78ms,max21.72ms,zero pool waiter. Prior multi-second completion stalls did not recur. This does not prove their cause was fixed. Latest clean1/5/15-user matrix across500/5000/50,000 products per tenant is running separately with diagnostics/observer off.

## 2026-10-18 — latest-image matrix and measured configuration trial complete

- Exact c11c3d5 image/source manifest, retained schema0081: nine clean120s runs at1/5/15 users total across three tenants,500/5,000/50,000 products per tenant. All5,740 operations pass exact response assertions;4/9 full-gate passes. All15-user rows fail, p95779/837/783ms and p991056/1181/1095ms. S2/u1 andS3/u5 fail per-case/tenant p99 despite acceptable pooled percentiles; server-correlated2–3s stalls preserved. Evidence `T14/latest81-matrix/`.
- Separate S2/u15 diagnostic:1,201 correct operations,1,400 fully correlated search HTTP phases; median/p95 SQL137/340ms,checkout17/231ms,OpenSearch46/131ms,commit15/42ms. Pool5 reaches9 waiting requests. Server samples frequently wait for client between statements; API resource samples approach its quota. SQL wall timers are not server CPU/plan timings. Multi-second commit cause remains unproven. Evidence `T14/latest81-diagnostic-n5000-u15/` and adjacent analysis JSON.
- Temporary two-API-process trial, same image and1.5CPU/768MiB ceiling, total per-process pools5→10:1,454/1,454 correct S2/u15 operations; median138.49ms,p95514.73ms,p99802.40ms,12.00ops/s. Improves observed latency over one-process baseline but still FAIL, especially broad/facets/pagination and tenant gates. No default configuration change or cutover adopted. Permission review timed out once before this trial; one allowed retry succeeded.
- Updated the full performance report around the requested dataset/users, timings and solution. Previous report preserved as `PERFORMANCE-REPORT-2026-10-18-before-latest-benchmark.md`. Proposed source work is fewer control-plane round trips and verified immutable-artifact caching, with live authorization/security/generation fences retained; no speculative source fix claimed. Users10/30/50, mixed/noisy/freshness, full traversal and full-source regression remain due.
- All benchmark APIs, observers and drivers stopped. Final live inventory confirms only retained PostgreSQL/OpenSearch/Kafka, all healthy. No retention collection, synthetic renewal or normal serving cutover ran.

## 2026-10-18 — Phase 1 latency investigation started

- User scope: diagnose only; preserve architecture, security fences, public behavior, historical evidence and frozen 400/800ms targets. No Phase 2 changes or final qualification campaign.
- Starting source `1ce46714f4adfae4e709f2accf3020359f1a3a9c`, clean worktree. Retained only PostgreSQL/OpenSearch/Kafka running. Source manifest matches c11c3d5 before diagnostic startup.
- Added disposable qualification-only runtime timeline, closed-loop driver scheduling fields, read-only observer and per-run resource sampler. Production `src/` unchanged.
- First 1-user setup stopped before traffic when 0.125-CPU observer imports exceeded 45s; failure retained under `evidence/phase-1/a-u1`, services cleaned. Retry allows longer observer startup.
- Initial mixed local focused selection: 22 passed, 7 skipped, 1 environment-setup error (live grouping fixture requires unset local Settings). No application regression conclusion from missing configuration; exact log retained. Diagnostic-only tests pass in this selection; clean selected rerun pending.

## 2026-10-18 — Phase 1 latency diagnosis complete; stop before Phase 2

- **P1 COMPLETE (bounded diagnosis)**; task1.5 NEEDS_FOLLOWUP only for the precise historical clean-burst mechanism. Dedicated report: `performance/PHASE-1-DIAGNOSIS.md` sectionsA–R, with specific Phase2 tasks, estimated effects, dependencies, security risks, required regressions and proving benchmarks. Existing release/latency/freshness gates are unchanged.
- Verified source `1ce46714f4adfae4e709f2accf3020359f1a3a9c`, exact c11c3d5 image, schema0081 and actual server resource ceilings. All355 frozen source/migration/test/configuration manifest paths still match. Production source, migration history, dependency lock and Compose defaults unchanged.
- Measured ordinary SQL statement counts15/20 first page,18 continuation,2 release; two-page logical operation40 statements/five transactions. Fingerprints, counts/rows and p50/p95/p99 retained. Warm invoker-role tenant-scoped metadata EXPLAIN execution0.063–0.278ms; zero canonical result verification and zero connection/engine-I/O overlap in serving traces.
- Full timelines reproduce2–3s operations: representative2,884.6ms pagination, first page1,709.6ms with858.3ms pure queue and537.0ms SQL round trips; engine search took20ms. Detailed and original aggregate phase joins are complete, no event overflow. Historical clean2,988ms and2.1–2.6s bursts are preserved and not assigned a universal cause. Earlier2.87s transaction-finish example is a different image.
- Controlled5K/u15 A/B/C/D at1.5CPU/768MiB: pools1×5,1×10,2+3 across2processes,2×5. Full and lighter regimes both show independent process effects; more connections alone suppress queueing without reliably fixing end-to-end latency. Light p95A/B/C/D=2,271/2,022/832/1,146ms; all fail frozen gates. Host pressure differs, so exact effect sizes are uncertain. No deployment choice adopted.
- Measured host CPU runnable pressure/API quota throttling; aggregate PostgreSQL/OpenSearch CPU below quotas, low sampled memory/SSD pressure. Driver0.5→1CPU does not remove backend failure (light A p952,271→2,379ms); initial client lateness is separately retained. No unsupported thermal or hardware-upgrade claim.
- **Diagnostic failure preserved:** first concurrent CPU profile produced negative accounting with a thread-local timer and cross-thread activity; all8profiles rejected. Corrected monotonic process-clock single-user run yields6profiles passing sanity guards. Process-inclusive truncated hotspot samples are not a concurrent per-request CPU proof. Added guard and documented uncertainty; no invalid hotspot/capacity conclusion.
-13completed short workloads,660total scheduled traffic seconds,4,591/4,591correct operations; includes two separately labeled profiling runs, one rejected for CPU accounting. Failed initial observer startup occurred before traffic and is retained. Full50K/mixed/30-minute/final qualification campaign was not repeated.
- Final focused regressions **26 passed,1 skipped,1 deselected**, exit0; Ruff lint and seven-file format check PASS. Initial local live-fixture setup error remains retained. Extra regression verifies acquisition/hold and nested-span interval accounting; raw historical evidence preserved.
- Final read-only inventory: three5K tenants retain5,000active products and head-revision sum10,000each; indexed sessions0, request leases0, other open client transactions0; checked RLS flags true. Only healthy retained PostgreSQL/OpenSearch/Kafka remain active. APIs/observers/drivers stopped; no product mutation, schema change, retention collection, normal cutover, production optimization, commit or push in Phase1.
- **Next:** stop at requested boundary. Phase2 begins only on a subsequent request; Phase3 config recommendations remain conditional. Raw evidence/commands/final identity and preservation checks: `evidence/phase-1/`.


## 2026-10-18 — Phase 2 implementation started

- Explicit Phase 2 authorization; inherited Phase 1 artifacts preserved. Current HEAD is historical Phase 1 starting revision; only inherited reports/diagnostics are dirty. Live retained PostgreSQL/OpenSearch/Kafka are healthy. No writers or benchmark APIs running.
- Primary comparisons fix one API process/pool5 and original 1.5CPU/768MiB API ceiling; source/image manifest verified per run. Live authentication precedes consolidated RLS reads at both temporal boundaries.

## 2026-10-18 — Phase 2 implementation and initial diagnostics

- Consolidated initial/final RLS control reads; initial artifact/plan/input reads share the authenticated snapshot. Added invoker/VOLATILE migration0082 for lock/cleanup/all-credential quota/session/group/boundary persistence. Admission release/commit acknowledgement remains explicit and unchanged.
- Fresh-content interpretation caches retain database reads/tamper detection, return copied models, bound entry/input sizes and reuse existing pure compiler LRU. Synthetic400-pair microbenchmark median CPU2.296→1.184ms; maximum-key two-cache traced retention9.91MB. No ID-only cache adopted.
- Fixed one-process/pool5 baseline1/5/15 users:24/95/249 correct operations, p95648/1683/5755ms. Authority/time-only intermediate261/261 correct, p954480ms. Host variability limits percentage attribution. Historical evidence remains unchanged; no target relaxation.
- Corrected pure tests25PASS/1live deselected; initial test-message assertion failure preserved. Whole-package mypy142modules and focused Ruff pass. Isolated live regression environment started without changing retained catalogs; test/migration results pending.
- Added opt-in bounded slow-search capture with template hashes/backend PIDs, phase metrics, threshold-only pressure and one-second loop-lag context. Enabled/disabled comparison pending. No Phase3 deployment tuning adopted.


## 2026-10-18 — Phase 2 regression and migration gate passed

- Full stabilized-source suite ran once:1317PASS/3optional real-broker skips/11warnings in2987.48s, exit0. Same test container continued while host output controllers were reattached; complete raw output and exact result preserved. No test assertions removed.
- Qualified local retained migration0081→0082 using exact optimized b1debec image. All12 tenant catalog counts/head sums and outbox/fanout/index-work/transport/configuration counts unchanged. Only source-private invoker/VOLATILE helper added; no table/RLS/grant changes. Own isolated test services/volumes removed.
- Fixed1process/pool5 quiet-window source and capture-on/off diagnostic matrix started. Primary source pairs keep aggregate diagnostics identical; capture pairs disable aggregate diagnostics in both modes to include total activation overhead. No Phase3 tuning or mixed Kafka traffic.


## 2026-10-19 — Phase 2 primary source comparisons complete

- Fixed one-process/pool5 primary interleaved fifteen-user pairs: baseline460/460 and531/531 correct, p952108.8/1410.6ms and p992904.3/1779.1ms; optimized629/629 and624/624 correct, p95809.7/901.5ms and p991112.4/1188.1ms. Direction improves in both pairs, but host variation prevents a precise causal percentage claim; both optimized runs still fail frozen400/800ms targets.
- One/five-user source pairs complete. Five-user optimized p95 improves309.2→246.4ms while p99 worsens393.0→428.0ms; no uniform tail improvement claim. Raw tenant/query results and slow samples retained.
- Remaining work: two default-off/capture-on overhead pairs, separate detailed final-transaction attribution, generated comparison/resource tables and final read-only preservation audit. Phase3 configuration trials remain excluded.


## 2026-10-19 — Phase 2 complete; stop before Phase 3

- P2 tasks2.1–2.6 COMPLETE. Ordinary first-page SQL15/20→6/7; continuation18→8; two pages plus release40→17, still five checkouts/transactions. No connection spans engine I/O; live initial/final auth/generation/security/policy fences and zero-canonical-read behavior remain qualified. Release stays two authenticated/owned statements.
-20 completed bounded workloads,7,247/7,247 correct logical operations,960 scheduled traffic seconds. Two setup-only manifest failures preserved. Primary fixed1process/pool5 fifteen-user repetitions: optimized p95809.7/901.5ms,p991112.4/1188.1ms,10.33/10.20ops/s; baseline p952108.8/1410.6,p992904.3/1779.1ms,7.50/8.67ops/s. Host pressure/swap differs; no precise causal percentage or final qualification claim. Five-user p99 worsens393.0→428.0ms despite p95 improvement.
- Detailed final transaction through commit ACK p50/p95100.5/213.5→54.9/164.4ms. Creation mutation-through-ACK median/p95 improves, but p99 and continuation substage regressions remain visible. No pure advisory-lock-hold claim. All detailed HTTP traces correlate, no event overflow, zero engine/connection overlap.
- Bounded slow capture stays default-off. Three off/on pairs include a reversed-order check: first two on runs slower, reversed on faster; macro tail cost is inconclusive relative to off-mode variation. Isolated ten-SQL-event capture CPU adds~0.05ms and threshold-only pressure read median0.213ms. Privacy/bounds/threshold audit passes; enabled-mode tail-cost ceiling is not established.
- Full stabilized-source repository regression ran once:1317PASS/3optional skips/11warnings, exit0. Final diagnostic/cache/privacy14PASS; Ruff369-file format/lint and strict mypy142modules PASS. No source assertions relaxed. Exact frozen image b1debec and361-path source manifest verified; new analysis/audit helpers finalized only after timed workloads stopped.
- Final read-only audit PASS: all inherited hashes/ledger prefixes preserved; retained catalogs/head sums/work/config counts unchanged; schema0082, PostgreSQL17.9,10audited forced-RLS tables, invoker/VOLATILE helper. Indexed sessions0, leases0, other open client transactions0. Only original healthy PostgreSQL/OpenSearch/Kafka with unchanged resource/image identities remain. No commit, push, production cutover, catalog mutation or writer traffic.
- Deliverable: `performance/PHASE-2-OPTIMIZATION.md` A–P and `evidence/phase-2/` complete tables/raw logs/manifests/audits. Phase3 plan recommends reference1×5 and matched-total1×4/2×2,1×6/2×3, same1.5CPU/768MiB ceiling, within database64session budget. These trials, Phase4 mixed traffic and Phase5 sustained qualification were not started.


## P3 — API concurrency and isolated catalog qualification

Status: IN_PROGRESS. Phase 2 optimized image b1debec, schema 0082; inherited workspace/evidence preserved. Fixed-resource process/pool matrix A=1×4, B=2×2, C=1×6, D=2×3 with reference 1×5, overflow zero. Three catalog sizes and frozen complete-operation/tenant/query gates remain required. Phase 4 excluded. Evidence: `evidence/phase-3/`.

Phase3 matrix checkpoint: A-r1 p95/p99891.0/1216.6ms, B-r1593.9/1055.9ms, C-r1942.0/1289.1ms, D-r1554.0/844.0ms and D-r2520.9/753.4ms; all operations correct, every row still fails original full gates. Reversed C/B/A repeats remain. No premature PASS/selection or Phase4 workload.

Phase3 checkpoint:3.2 COMPLETE, eight interleaved120s A/B/C/D measurements. Selected D=2processes×pool3, combined6, overflow0, API1.5CPU/768MiB. No row passes frozen full gates; B/D overlap prevents precise pool-size gain claim.3.3–3.7 continue; no Phase4. See evidence/phase-3/matrix-plan.json and selection.json.

Phase3 S3 preflight FAILED_TESTS: all retained offer/stock/commercial validity windows are2026-10-16T07:14:46Z, expired before this campaign; first50K tenant eligible0/50000. Prior T13 validity preparation failed at49999 inventory associations (missing inv-PRD-NEW) and applied0mutations. No fixture renewal or fabrication in Phase3. Read-only full identity coverage and clearly labeled ineligible metadata-only1/5/15-user diagnostics continue; none can qualify50K. S1/S2 measurements and all independent attribution/sensitivity/regression tasks continue. Raw evidence coverage-n50000.{json,log}; prior T13/validity-s3-prepare-oct18/.

Phase3 workload checkpoint: S1/S2 validcoverage complete;1/5users pass all original gates,15users fail. S3 full metadata identity coverage150000active+26tombstones PASS, eligible-offer coverage0 FAIL. S3 metadata-only diagnostics1user108/108 p95/p99235.9/244.6ms original gatesPASS;5users519/519 274.8/436.1ms aggregatePASS butpaginationp95421.0msFAIL;15users1357/1357 857.1/1358.2msFAIL. All S3 rows explicitly unqualified for eligiblecatalog. Selected qualification overlay now2workers×pool3, existing1.5CPU/768MiB, featureflag default retained. Attribution/sensitivity/restart/regression remain in progress; noPhase4.


## 2026-10-19 — Phase 3 measured campaign finished; qualification failed

- Selected2Uvicornworkers×pool3, total6/overflow0, sameAPI1.5CPU/768MiB. Eight interleaved120s matrixruns10788/10788correct; Dp95/p99554.0/844.0and520.9/753.4ms, bothFAILincludingpagination. B/Daggregate ranges overlap; Dhaslowerobservedworsttails/waiting, not aprovenprecisepool-size speedup.
-24completedtimedworkloads19447/19447correct,2280scheduledseconds. S1/500andS2/5Kone/fiveuseroriginalgatesPASS; every15userprimaryFAIL. S3metadata150000active+26tombstonesexactlymatchesfullengine/unchangedindependentassemblyboundaries; eligibleoffers0(expiredOctober16), PRD-NEWmetadata-only. S3rowsareexplicitunqualifiedmetadata diagnostics:1useroriginalgatesPASS,5userpaginationp95421msFAILdespiteaggregate275/436msPASS,15user857/1358msFAIL. No catalogwrites/repair/fabrication.
- Detailedpagination/control/queue/PIT/facets/release/signing tracescorrelatefully,zeroeventdrops/engine-SQLoverlap; signing~0.2ms p95isnotamaterialtailcause. CPU2.0sensitivityreducesburstthrottlingandadjacenttails,butallgatesstillfailandthroughputnotconsistentlybetter; fixed1.5CPUretained.
- Nativeproductionentrypoint329/329correct withdiagnosticsoff; activecursorcontinues/replays/releasescorrectlyafterbothworkerskilledandreplaced. Separateidle-workerreplacement119/119correct. 71selectedpool3focusedtestsPASS; oneunchangeddefault5telemetrytestinitiallyfailedwrongenvthen1PASSwithrequireddefaultscope. No assertionchanges. Ruff/374format/strictmypy142/ComposePASS; inheritedfull1317PASS/3optional skipsretainedand361frozenpathsmatch,nofreshwhole-suiteclaim.
- Fixeddeploymentprovenancefootgun: localdevelopmenttagstillc11; qualificationoverlaynowpinsallapplication/testroles tooptimizedb1debec throughQUALIFICATION_APP_IMAGE, with2workers/pool3. Historicaltagandevidencepreserved. Featureflag defaultremainsopt-in; no normalcutover.
- FinalauditPASS: inheritedhashes/ledgerprefixesandretainedcatalog/work/configinventoriesunchanged; schema0082/PG17.9, forcedRLS/invokerhelperintact; cursorsessions0/requestleases0/openclienttransactions0; onlythreeoriginalhealthyservicesrunning.
- Deliverable: performance/PHASE-3-CONCURRENCY.md A–S and evidence/phase-3/campaign-result.json, measurement/cohort/resource tables, traceattribution, effectiveimage-pinnedconfig and finalaudit. P3task3.5remainsFAILED_TESTS; engineeringmeasurements/otherindependenttasksfinished. NoPhase4or5started, no commit/push. NextnarrowactionsandconditionalPhase4baselineareexplicitinreportP/Q.


## 2026-10-19 — Phase3.5 baseline and durable exact-facet candidate

Verified inherited b1debec image and0082; preserved working-tree hashes/status and historical evidence. Read-only500/5K scans pass all three tenants each, including current offer eligibility. Short full-correlated baseline retained; full-query/fixed-PIT facets repeat on continuation (~20ms median facet envelope). Added nullable bounded facet response to existing owner/RLS/expiry-bound session via tested reversible0083; both live authority boundaries, admission and17-statement complete-operation contract unchanged. Pure16PASS; migration round-trip2PASS. Candidate focused regressions and controlled fixed-resource comparisons pending. No Phase4A or catalog repairs.

Phase3.5 primary checkpoint:80focused +13final snapshot tests pass; migration round-trip2pass. Actual two-page/release engine calls8→6, continuation exact aggregation2→0. Four interleaved120s fixed1.5CPU/two-worker/pool3 runs all correct: controls p95/p99705.1/1011.4and589.5/971.9ms; candidates596.4/876.3and541.5/930.9ms. Both candidate pairs improve latency direction but all original gates stillFAIL; throughput gain inconsistent. Candidate retained;500/5K small-user checks, native restart and full regression still pending.

Phase3.5 final review: tightened encoder to reject oversized metadata before copying/serializing. Prepared4MB public facets no longer cause9.16MB cache-copy peak (322bytes measured withtracemalloc). Exact fallback remains. Preliminary full suite deliberately interrupted at95PASS; no fresh whole-suite PASS claimed. Final31379c6 image receives fresh selected-pool3 checks and repeated qualification/scale/restart before fresh full regression. All earlier timed failures and images preserved.

Final31379c6 Phase3.5 measurement checkpoint: source changessealed,31timedworkloads24,437/24,437correct. Twoaggregate-lightandtwonative/default-off120scontrol/candidatepairscomplete; every15userrowstillFAILSoriginalqualification. Nativecandidatep95/p99486.2/818.9and532.7/827.6ms versuscontrols633.8/954.6and540.0/882.0ms. Aggregate-lightp95mixed(604→644regression,883→644improvement), retainedwithoutselection. Bounded500u1repeatstillfailsfacets/tenantp99cohortdespiteaggregate187/280ms.500u5PASS,500u15FAIL543/813ms. Bothworker replacement/exactfacetreplay/releasePASS;Ruff/format/strictmypy142PASS. Fullfreshregressionrunning; finalreport/auditpending. Phase4Anotstarted.

Regression checkpoint: first final-image full suite finished1FAILED/1336PASS/3SKIP/16warnings in4573.45s; unchanged projection worker test exceeded20-second join deadline. Established2CPU/1536MiB runner isolatedcase alsoFAILED in24.55s, rejecting resource-limit-only explanation. Diagnostic childstacks at12s show imports/compilation/Pydantic construction before databasework. Sameimage/code/assertions/deadline with explicit temporary bytecodeprecompilation:1PASS/2warnings in15.10s. Freshcomplete suite nowuses establishedrunner plus documented bytecodepreparation; allfailed attempts preserved, no engineering-complete claim yet. APIbenchmark ceilings remain1.5CPU/768MiB.

Regression checkpoint: retained-probe bytecode-prepared full run finished1FAILED/1336PASS/3SKIP/16warnings/2cleanup errors in4463.24s. Earlierworker case nowPASS; existing snapshotapply requestreturned503/DURABILITY_UNAVAILABLE and a pending committedrow causedfixturecleanupFK errors. Its5.79-second request-to-cleanup timing isconsistentwith5.5-second clientdeadline/lostACK, but actual handledSQLAlchemyexceptionwasnotlogged, so causenotproved. Only recorded testtenant UUIDs77ce51be-78a9-46a9-aa6b-2ed94ab78317 and8768bdb4-b768-4071-a27d-44084b700760 werecleaned; protectedinitialtenantsetexcluded and retained-before-upgrade inventoryrestoredexactly. Correcting full-suiteharness fromfocusedprobe toexistingisolated tests/test-postgres/test-opensearch/test-migrate roles; sameimmutable31379c6 source and unchangedassertions/deadlines. Fullregression/engineeringcompletion remainpending. No productionlimits/durability/benchmark outcomeschanged.

P3.5 final checkpoint: ENGINEERING COMPLETE; original PERFORMANCE QUALIFICATION FAILED_TESTS. Fresh immutable31379c6 full regression: 1337 passed, 3 skipped, 16 warnings in 2933.81s (0:48:53); exact command/result in evidence/phase-3.5/isolated-full-suite-result.json. Existing isolated full-suite test roles with test-runner2CPU/1536MiB and temporary bytecode preparation; APIbenchmarks stay2workers×pool3, overflow0,1.5CPU/768MiB. Earlier full runs each1FAILED/1336PASS/3SKIP remain preserved; the second also had2cleanup errors, then only its two recorded test UUIDs were removed and original retained inventory restored exactly. No assertions/deadlines weakened. Focused88PASS, migration round-trip2PASS, Ruff/format/strictmypy142PASS. All31timed workloads24437/24437correct. Ordinary bounded-facet pagination8→6OpenSearch requests; continuation aggregation2→0; oversized extra traced allocation9160444→322bytes. Finalnative120s candidate p95/p99486.2/818.9 and532.7/827.6ms; original400/800/cohortgatesFAIL. Aggregate-lightp95 and nativepaginationp99 regressions are explicit. Remaining WALsync/host-quota/first-page costs require bounded subsequent investigation, not weakened durability. Final report performance/PHASE-3.5-STABILIZATION.md and final-verification.json complete; inherited unrelatedbytes, catalog/head/work inventories, forcedRLS/privileges preserved; zeroowned sessions/leases/openclienttransactions, only originalhealthy3servicesrunning. Phase4A notstarted; stop.


## 2026-10-20 — Phase 3.6 audit

Audit complete: inherited branch main/1ce46714, no staged changes; 1,234 project paths (227,230,056 bytes) identified. All 364 final selected-image source-manifest paths match exactly. Five private environment secret literals checked in plain/compressed inherited files; no matches, JWT patterns or private-key headers found. Runtime/fixture/environment/cache files remain excluded. No production source or historical evidence changed. Original performance qualification remains FAILED_TESTS. Checkpoint and read-only PostgreSQL/storage diagnosis in progress.


## 2026-10-20 — Phase 3.6 bounded diagnosis complete

Safe local checkpoint6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67 preserves reviewedPhase1–3.5 implementation/migrations/tests/tooling and historical evidence. All364 final31379c6 source-manifest paths match committed source. Rebuild from committed files succeeded as localc5960194e50019423178c20cf6afe68f514ae607b741126cac9c5180604f347e after an offline attempt failed on an uncached dependency; no lock/source change. Exact path/privacy inventories retained; ignored private/runtime/fixture state excluded.

Read-onlyPG17.9 shows track_wal_io_timing/track_io_timing alreadyon and protected durability unchanged. Docker29.8.1/Desktop/LinuxKit verified; local named data/WAL volume onguestvda1ext4, Docker.raw onhostext4/LexarSSD. Historical24activeCOMMIT/WalSync states and5.264sPostgreSQLIOPSI confirm the immediate wait; exact physical cause remains unknown. Incident-local WAL/checkpoint deltas cannot be reconstructed.

Two30s/u1/eligible5K diagnostics53/53correct; operationp95/p99227.0/257.0and246.0/334.1ms. Individualcommitmax32.68/9.51ms; repeat captured2briefWalSync samples/no blockers. Multi-secondstall didnotreproduce; no fix claim.104/104HTTP requests correlate,41requiredreleases204,0droppedtraceevents. Fast traces cannot uniquely join backendPIDs; bounded threshold capture didnotfire. r1eligibility-query andr2offline-build overlap explicitly disclosed; no comparative capacityclaim.

New Ruff/format/strictmypy142/Alembichead0083/source-rebuild/preservationchecksPASS. Historical1337PASS/3SKIP/16warnings/exit0 reused through exact source identity, not newlyrun. Retainedcatalog/head/work/config/generation inventories unchanged; forcedRLS10tables, sessions0/leases0/openclienttransactions0; onlyoriginal3healthyservicesrunning. Originalperformancequalification remainsFAILED_TESTS. No durability/security/resourcechanges, fixture repairs, new tenants, remote push orPhase4Awork. Reportperformance/PHASE-3.6-WAL-DIAGNOSIS.md A–O complete. EngineeringCOMPLETE; physicalcause andrenewal/monitoringprerequisites NEEDS_FOLLOWUP. StopbeforePhase4A.


## 2026-10-20 — Phase 3.7 started

Baseline audit and bounded first-page request-fusion investigation IN_PROGRESS. Starting HEAD `7e67e9665092c2a74fa2f1b23cb7a82df23a2bbb`, clean worktree on main. Tasks 3.7.1–3.7.11 tracked in the Phase 3.7 report; original performance gates remain frozen. No Phase 4 implementation or remote push.


## 2026-10-20 — Phase 3.7 complete; performance qualification failed

**ENGINEERING COMPLETE — PERFORMANCE FAIL.** Clean starting main/7e67e9665092c2a74fa2f1b23cb7a82df23a2bbb is the final Phase3.6 documentation checkpoint. All364 source/test/migration paths match committed/host bytes and both selected31379c6/rebuiltc596019 local images; rebuilt image is not independently performance-qualified. Live schema0083. Fresh full500/5K coverage passes all six retained tenants without catalog/validity repair.

Bounded first-page fusion investigation: PIT + hits/exact total + initial/terminal facet enumeration. Nine live same-PIT/frozen-query replays preserve hits/totals/initial aggregations. Actual adapter boundary probe accepts separate~1.26MB responses but rejects their~2.52MB fusion at the unchanged2MiB cap. Unconditional fusion rejected; no production source, shared test, schema, dependency or resource change retained. Conditional eligibility/fallback/deadline safety and concurrent benefit remain unproved; no redundant candidate campaign. Existing durable facet snapshot retained.

Final native selected-source runs:5K/u15/120s1368/1368correct,p95/p99842.2/1312.7ms FAIL;500/u1/60s53/53correct233.4/338.7ms PASS;500/u5/60s255/255correct306.2/471.0ms aggregatePASS but cohortFAIL;500/u15/60s647/647correct769.1/1036.1ms FAIL. All2,323native operations correct including required release; every sample/query/tenant/cohort and resource observation retained. These are unpaired status measurements, not causal source comparisons. API quota throttling/host pressure observed; no limit raised or target relaxed.

Separate30s WAL diagnostic26/26correct,51HTTP correlated,0dropped events; commitp50/p95/max3.83/10.57/21.50ms;0sampled WalSync/WalWrite and0threshold records. Five traced pagination operations retain17SQL/five transactions and6OpenSearch calls,0connection overlap. Historical multi-second stall did not reproduce; physical cause/recurrence risk unresolved. Protected durability settings unchanged; bounding WAL/checkpointer/PSI counters retained without per-request attribution claims.

Fresh focused regression88PASS/2upstream warnings/318.26s/exit0. Ruff/373-file format/strictmypy142/Alembichead0083 PASS. Historical full1337PASS/3SKIP/16warnings is reused through exact source/selected-image identity; no fresh whole-suite claim. Final audit PASS: canonical/head/work/config/generation inventories and original ledger prefixes unchanged;10forced-RLS tables; sessions0/leases0/otheropenclienttransactions0; only original three healthy services remain. Known-private-literal/JWT/private-key scan clean; private environments/fixture/runtime/cache state excluded. Reviewed evidence/helpers/docs committed locally; closing-checkpoint.json/Git history record SHA(s), no remote push.

Report: `performance/PHASE-3.7-FINAL-QUALIFICATION.md` A–Q. Planning handoff: `DATABASE-PER-TENANT-HANDOFF.md`, including atomic canonical/outbox boundary, authority/cursor/generation split dependencies, trusted placement, bounded pools/migrations/provisioning and restore/cutover concerns. Separate databases in one instance do not isolate CPU/WAL/memory/disk. Original qualification remains FAILED_TESTS and commercial performance NOT QUALIFIED. No Phase4 implementation, tenant database, extra infrastructure or larger workload began. Stop here.
