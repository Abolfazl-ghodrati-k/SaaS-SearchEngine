# Qualification evidence

Current release gate: NOT QUALIFIED.

Software regression and focused broker/security tests have run; exact results follow. Dataset-scale correctness, workload performance, and the remaining failure matrix are not yet qualified. Failures remain visible after repair.

Required final suite: `docker compose --env-file .env.example --profile test run --rm tests`. Full suite must not compete with benchmarks on the qualification host.

## Gates

- Atomic mutation/outbox evidence: pending.
- Durable Kafka delivery/recovery: pending.
- Versioning/deletion/replay: pending.
- Search snapshot contract: pending.
- Immediate authorization/isolation: pending.
- Generation lifecycle/reconciliation: pending.
- Three 50K eligible catalog comparisons: pending.
- Frozen workload performance: pending.
- Failure injection: pending.
- Full regressions/static/migrations: pending.

## 2026-10-17 — focused development checks

- Kafka infrastructure: 4 tests passed in 0.22s; real broker durability smoke PASS (topic initialization twice, acknowledged publish/consume, stop detection, restart persistence). Exact logs retained in evidence/ and /tmp/kafka-migration-kafka-smoke-final.log.
- Initial new local unit run: 1 failed, 26 passed. Failure was test construction using unvalidated `model_copy` to replace SecretStr with str; fixed fixture to use SecretStr. No production assertion relaxed.
- Repaired local units: 27 passed in 1.27s (before adding retry-exhaustion case); subsequent transport/indexed run: 24 passed, 6 integration skipped because real TEST_ADMIN_URL was not set. Those skips are not integration evidence.
- Strict mypy: PASS, 138 source files. Ruff formatting/lint passed before latest test additions; final rerun pending.
- Fresh schema command on isolated project search-kafka-migration: test-migrate exit 0, Alembic head 0073. Actual mutation/trigger tests pending OpenSearch image readiness.
- Original pinned app image build PASS after `.dockerignore` correction. Registry retries recovered Python/uv/PostgreSQL pins without replacement; OpenSearch image still downloading. Existing V2Ray listener tested separately; no global proxy configuration changed.

## 0077 focused qualification

`docker compose --project-name search-kafka-migration --env-file .env.example --profile test run --rm -e KAFKA_TEST_ENABLED=1 -e KAFKA_BOOTSTRAP_SERVERS=kafka:9092 tests pytest -q -p no:cacheprovider tests/test_kafka_infrastructure.py tests/test_kafka_transport.py tests/test_kafka_integration.py tests/test_indexed_search.py tests/test_indexed_grouping.py tests/test_indexed_expiry.py tests/test_kafka_operations.py tests/test_reverse_reconciliation.py tests/test_rich_migration_history.py tests/test_reconciliation_failure_migration.py`

Result: **96 passed**, 111.97s, exit 0. Fresh schema upgrade to 0077 completed. Includes exact grouped representative/replay behavior and actual nested aggregations; reverse scan detects a deliberately injected orphan and persists a managed replacement requirement; forced tenant isolation and expired-lease restart are checked. Expiry cleanup preserves live sessions and returns its database connection before engine closure. The original populated-downgrade assertion now passes with valid canonical fanout ownership.

This run does not establish the full dataset/workload/failure matrix. The complete standard suite's earlier **1 failed / 1,191 passed / 1 skipped** result remains retained; the failure has targeted repair evidence and awaits the next complete run. Current source additionally contains retention-gap recovery and a declared metrics window, which require their focused rerun.

## Real broker outage / recovery

`qualification/kafka/outage_probe.py`, controlled by an isolated host supervisor,
stopped only `search-kafka-smoke` Kafka. Canonical create and publication both
returned202 during the outage and retained undelivered SQL evidence. On broker
restart the same durable work propagated through consumer/projection/index and
search-path visibility. Final backlogs and dead letters were zero; the persistent
delivery-failure counter remained1. Result: PASS for this one-product fault case.

Observed intent-to-visible sample:51.05366s, including restart. A single sample
cannot establish healthy-workload p95/p99 objectives or dataset-scale throughput.
See `evidence/T15/broker-outage-result.json` and `broker-outage.log` for exact
scope and values. Original temporary mount failure was recovered by using the
Docker-shared workspace; no user/global Docker setting was changed.

## Complete software regression at schema0077

- Final two-topic broker smoke PASS with persistent restart, repeated initialization, acknowledged publish/consume and stopped-broker failure detection. `evidence/T01/final-two-topic-smoke.log`. Retained unused draft retry topic was not deleted; final provisioner creates only changes and DLQ.
- Full standard command with isolated `COMPOSE_PROJECT_NAME=search-kafka-migration`: **1242 passed, 3 skipped**, 2622.48s, exit0. Format, lint and strict mypy run inside the established command also pass. Exact log: `evidence/T16/full-suite2.log`. All three skips are explicit real-broker opt-ins; those cases pass separately in the **103 passed**,156.01s focused run (`evidence/T03/focused-freeze1.log`).
- Host scoped Ruff format/lint:349 files; strict mypy:140 source files; diff whitespace check PASS. An overbroad host lint command also scanned historical supervisor evidence and reported496 pre-existing style errors; those immutable historical files were not modified. The established source/test/migration checks pass.
- Release remains NOT QUALIFIED pending independent three-customer engine coverage, frozen performance workloads and remaining failure/security/reconciliation gates.

## 0079 complete regression and0080 lifecycle gate

- Complete frozen0079 suite3: **1245 passed,3 optional real-broker skips**,3091.98s, exit0; established format/lint/mypy checks PASS (`evidence/T16/full-suite3.log`). The three broker cases separately pass in the106-test0079 focused run.
- Applied0080 focused suite: **152 passed**,462.58s, exit0, with real-broker opt-ins, rollback/activation and catalog assembly modules (`evidence/T09/retry1/focused80.log`). Scoped format/lint and strict mypy141 PASS; retained migration head0080 confirmed. Final complete regression must cover the subsequent poison recovery and remaining engineering changes.
- Release remains NOT QUALIFIED. Initial timing was pending at that gate; subsequent failed S1 measurements are recorded below. Normal indexed cutover has not run.

## 2026-10-18 current qualification boundary

- Fresh independent baseline comparisons **PASS** for all three tenants at each dataset size:500,5000 and50,000 active products. Full canonical/dependency content, identity/version, active/tombstone totals and unchanged boundaries match complete engine scans. See `evidence/T13/convergence-s1-oct18.json`, `convergence-s2-oct18.json` and `convergence-s3-oct18-restart1.json`. These are pre-renewal data baselines, not Kafka freshness or workload acceptance.
- Latest control/facet focused run **56 passed,3 optional broker skips**,185.29s; real runtime oracle/shadow/validity probes and resource cleanup inventory pass (`evidence/T06/control3/`). Latest image is `sha256:a935cefd49cf5e7f3b538da20ce2d71f72901b9b6d69536e04022b4261e367c0`, retained schema0080. Subsequent unqualified changes must be tested separately.
- Actual frozen S1/u1 paired read-path run **FAILS** latency gates with100% correctness/success: verified operation p95=1082.63ms,p99=1243.39ms; indexed p95=644.84ms,p99=2117.37ms (`evidence/T14/s1-pair2/`). API median improves to119.16ms indexed versus661.59ms verified, but median improvement does not qualify tail latency. Pipeline writers were stopped, so this does not establish mixed-load throughput or ordinary mutation freshness.
- Earlier instrumented requests expose intermittent transaction-completion waits; their cause is unresolved. The new database-driver commit/rollback/wait timers are prepared for the next controlled diagnostic. No durability or authorization setting was weakened.
- Retention0081 is being tested only in disposable scratch databases. It has not been applied to the retained pilot. Final complete regression, healthy mutation freshness, the remaining fault/security/resource matrix and frozen scale/concurrency workloads remain required. Normal indexed serving remains disabled.

## Current unqualified candidates and live-run blocker

- Retention0081 candidate run4: **13 passed,1 failed**,41.09s. Failure is immediate visibility assertion after an unrefreshed write; explicit fixture refresh added but not rerun. Current timezone, downgrade and candidate non-starvation changes also await live qualification. Candidate remains outside the application migration chain; no retained schema/data migration occurred.
- S3 renewal preparation **FAILED before submission**:49,999 associated inventories versus the helper's50,000 assumption. Offline payload comparison identifies only `inv-PRD-NEW` as absent for the first customer, consistent with historical product-only creation. Live association diagnosis is still required; no acceptance count or query target was changed and no renewal mutation was applied. Evidence: `evidence/T13/validity-s3-prepare-oct18/`.
- Additional local unit run:49 passed,1 database-only skip,3.83s across indexed-search, poison and operations modules. Source formatting/lint and strict mypy141 pass before candidate packaging; final checks are recorded after packaging. These do not replace real dependencies.
- Automatic approval review hit an account usage limit while reviewing a read-only Docker progress check. It did not execute that check and did not classify it unsafe. New live operations are blocked until review service availability is restored; no workaround bypass was used.

- Final local checks after candidate packaging: Ruff formatting383 files PASS, Ruff lint PASS, strict mypy141 source files PASS, diff whitespace PASS;17 candidate tests successfully collected. Current candidate source hashes and exact unqualified boundary: `evidence/T03/retention-candidate-prepared.json`. Collection and static checks do not establish live database behavior.

## 0081 source and Docker qualification; retained upgrade awaits approval

- Frozen broad scratch run:146 passed,3 optional broker skips,274.67s (`evidence/T03/retention5/`). Corrected isolated-broker follow-up:21 passed,0 skips,57.46s (`retention7/`). Preserved `retention6/` stopped before tests on a host-port collision; fixture broker now uses only its private network.
- Actual rebuilt0081 image:55 passed,3 broker opt-in skips,192.46s; the three opt-ins passed separately. Image `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`. Format/lint386 files and strict mypy141 PASS. All17 new retention cases pass; no test-resource leaks. Exact image gate and source manifest: `evidence/T03/image81/`.
- Final retained PostgreSQL/OpenSearch/Kafka are healthy. Test services and fixture broker stopped. Retained schema remains0080;3×50,000 active canonical products, original tombstones and source/transport counts recorded by read-only inspection. Schema0081 exists in the tested source/image and isolated test database only.
- Automatic approval review rejected applying the retained schema upgrade before completed broker proof and explicit authorization. The rejected command did not execute. Safer source/image/test preparation was approved and completed; retained writes remain blocked pending explicit approval. Concrete qualified-image upgrade and post-upgrade inventory plan: `evidence/T03/image81/upgrade-plan.json`.
- Release remains NOT QUALIFIED: latest full regression, automatic retention capacity/fairness, retained renewal/shadow workflow, full failure/security/workload matrix and frozen latency/freshness objectives remain open. No normal indexed cutover.
