# Phase 3.6 — baseline checkpoint, WAL diagnosis and Phase 4A readiness

Date: 20 October 2026. All evidence timestamps use UTC. Evidence: [phase-3.6](../evidence/phase-3.6/).

## A. Executive result

**Bounded engineering investigation COMPLETE. Original performance qualification remains FAILED_TESTS. Physical root cause NEEDS_FOLLOWUP.** The accumulated Phase 1–3.5 implementation and historical evidence are checkpointed on `main` at **6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67**. The final documentation/evidence commit is identified by `git log` for this report and the final response; a commit cannot embed its own SHA.

Two 30-second, one-user diagnostics completed **53/53** operations correctly, including required authenticated releases. The multi-second stall did **not** reproduce. Two brief active `COMMIT/WalSync` samples did reproduce ordinary WAL synchronization, with no sampled blockers. No production behavior, migration, resource limit, durability setting or catalog was changed. Phase 4A implementation was not started.

Phase 4A has a reproducible source baseline and a verified local rebuild. It remains conditional on workload preparation and monitoring; this is not evidence that the laptop supports the proposed five-tenant capacity.

## B. Starting repository state

Branch `main`; HEAD `1ce46714f4adfae4e709f2accf3020359f1a3a9c`; index empty. The inherited workspace contained **1,234** changed/untracked project paths totaling **227,230,056 bytes**. Categorization: nine production files, two migrations, seven tests, 46 qualification helpers, one Compose overlay, eight documentation files and 1,161 evidence files. Exact paths, sizes and SHA-256 values: [starting-inventory.json](../evidence/phase-3.6/starting-inventory.json).

All **364** paths in `phase-3.5/final-facet-snapshot-source-manifest.json` matched the inherited bytes and now match committed source. Thus Git HEAD alone did not describe the inherited implementation. Selected tested image: `sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e`. Live PostgreSQL is **17.9**, schema **0083**.

Required Phase 1, 2, 3 and 3.5 reports and ledgers were reviewed with their manifests, pagination attribution, incident, resource, regression and preservation evidence. Historical failures were retained.

## C. Git checkpoint

Checkpoint **6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67** includes the exact reviewed paths in [checkpoint-paths.json](../evidence/phase-3.6/checkpoint-paths.json). Production, migrations and tests were kept together to avoid an invalid intermediate source state. Diagnostic helpers and sanitized historical raw measurements preserve reproducibility. Largest inherited file is approximately 8.6 MB; the total evidence size is disclosed above. These are historical qualification records, not disposable catalog dumps.

Excluded: all ignored private environments, qualification `.runtime/` state, token-bearing fixture state, large ignored catalog inputs, local caches/bytecode and runtime files. The complete ignored-path inventory is retained; no unrelated tracked modification was identified. No blind `git add -A`, branch switch, stash, reset, cleanup, global configuration change or remote push occurred.

The initial sandbox prevented index writes; the authorized checkpoint succeeded with elevated repository access. `git diff --cached --check` reported inherited whitespace in raw logs and some generated report/helper text. The complete warning output is retained in `inherited-whitespace-check.txt`; historical bytes were preserved rather than normalized. This is distinct from passing Ruff/format checks.

## D. PostgreSQL durability architecture

Ordinary two-page pagination plus release still uses **17 application SQL statements and five authenticated transactions/checkouts**. Initial authority/admission and final live authority/cursor persistence/release boundaries remain separate. Database connections are returned before OpenSearch calls. Explicit owned cursor release remains durable and closes the PIT. Application acknowledgement must follow required commit acknowledgement; lost acknowledgement and cleanup contracts are unchanged.

Fresh captures confirm `fsync=on`, `synchronous_commit=on`, `full_page_writes=on`, `wal_sync_method=fdatasync`, `max_connections=64`. `track_wal_io_timing` and `track_io_timing` were already **on**, sourced from configuration files. Nothing was enabled, disabled, reloaded or reset for this investigation.

## E. Original WAL incident

The original operation began **2026-10-19 09:46:39.511823 UTC** and took **6,280.786 ms**. Request IDs:

| Request | ID | Approximate commit envelope |
|---|---|---:|
| First page | ec36e2d9-7604-4176-bac1-68ff96e6fc55 | 1,363 ms |
| Continuation | 3437305b-fd7f-46ae-907e-cec28f783fa5 | 4,026 ms |
| Release | 4af9a839-a7f4-4bce-9ed3-37e02e480afc | 712 ms |

Continuation engine work was approximately **12.7 ms**. The existing [incident](../evidence/phase-3.5/commit-tail-investigation.json) contains **24 sampled active COMMIT/WalSync states**, without identified blockers. Its bounding 9.777-second resource window contains **5.264 seconds PostgreSQL full I/O pressure**, approximately **0.092 CPU cores**, **0.004568 seconds throttling**, and **48.83 ms host read/write await**. These support I/O durability waiting rather than PostgreSQL CPU-quota exhaustion in that window. Client commit envelopes are not continuous server-side sync measurements.

## F. PostgreSQL statistics and limitations

PostgreSQL 17 defines `WalSync` as waiting for a WAL file to become durable. Its WAL view separates generated bytes/records, writes and synchronizations; timing depends on instrumentation and sync method. `pg_stat_io` covers relation I/O, while checkpoint counters live in `pg_stat_checkpointer` in version 17. Cumulative counters may lag and are not transaction attribution. These semantics follow the [PostgreSQL 17 statistics documentation](https://www.postgresql.org/docs/17/monitoring-stats.html). Timing calls have potential platform overhead; see [runtime statistics settings](https://www.postgresql.org/docs/17/runtime-config-statistics.html). No timing-overhead comparison was attempted.

Raw snapshots preserve `pg_stat_wal`, `pg_stat_io`, `pg_stat_bgwriter`, `pg_stat_checkpointer`, `pg_stat_database`, sanitized activity and settings. Reset identity stayed `2026-10-14T05:46:02.572010Z` for WAL/checkpoint statistics. The following **bounding** deltas include startup, health checks, observers and background activity:

| Window | WAL records / bytes | Writes / syncs | Write time / sync time | Checkpoint delta |
|---|---:|---:|---:|---|
| Before → after r1 | 721 / 206,255 | 98 / 98 | 5.046 / 340.748 ms | 0 |
| After r1 → after r2 | 642 / 92,269 | 91 / 91 | 4.269 / 255.960 ms | 1 timed; 20 buffers; 2,046 ms write, 8 ms sync |

Ninety-one one-second autocommit samples span the repeat observation window; maximum interval aggregate WAL sync time was **16.75 ms**. Counts and times cannot be assigned to one request or summed with application spans. No WAL-buffer-full increment was observed. Lifetime totals are not evidence about the historical request's WAL size.

**Missing retrospectively:** transaction WAL byte volume, incident-local WAL/checkpoint deltas, continuous wait duration, device flush latency and scheduling traces. Retained filtered PostgreSQL logs returned no checkpoint line for 09:46:20–09:47:00 UTC; this does not prove absence of a checkpoint. Historical unusual WAL volume and checkpoint involvement remain unknown. Current low WAL volume does not explain a past incident.

## G. Host and Docker storage

Fresh [topology](../evidence/phase-3.6/storage-topology.json) verifies Docker **29.8.1**, **Docker Desktop**, LinuxKit **7.0.14**, eight visible CPUs and 25,196,257,280 bytes VM memory. Docker uses **overlay2/extfs** for image layers. PostgreSQL data uses the **local named volume** `search-pilot-20261009-pilot_postgres-data`, mounted directly at `/var/lib/postgresql/data` on guest **/dev/vda1 ext4 rw,relatime,discard**. `pg_wal` resolves inside that same data directory. PostgreSQL writes are therefore not shown to traverse its writable overlay layer or a host-shared data bind mount.

The existing host VM disk is `/home/babi/.docker/desktop/vms/0/data/Docker.raw`, on host **/dev/sda2 ext4**, with physical device inventory reporting **Lexar SSD NS100 1TB**. Observed apparent VM disk size was 1,005,867,499,520 bytes versus approximately 42.3 GB allocated blocks; apparent size is not occupied capacity. No disk image or volume was moved/recreated, and no filesystem benchmark was run.

The guest block device/cgroup counter `254:0`, host `sda`, VM disk file and PostgreSQL waits are different observation layers. Host diskstats and PSI cannot identify which host process issued a particular flush. No SSD-failure, Docker-bug or exact VM scheduler diagnosis is established.

## H. Bounded reproduction

Existing Phase 3.5 diagnostic logic was reused unchanged, redirecting only evidence/private-runtime output paths with [reproduce.py](../evidence/phase-3.6/reproduce.py). Exact invocation from repository root:

```sh
PYTHONPATH=. .venv/bin/python docs/architecture/kafka-search-migration/evidence/phase-3.6/reproduce.py \
  --label wal-u1-r1 \
  --image sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e \
  --source-manifest docs/architecture/kafka-search-migration/evidence/phase-3.5/final-facet-snapshot-source-manifest.json \
  --schema 0083 --pools 3,3 --users 1 --seconds 30 --count 5000 --slow
```

Repeat with label `wal-u1-r2`. Both runs verified actual API-image bytes and used two workers/pool three, overflow zero, original quotas, five original cases and one-second think time. Slow capture threshold was 400 ms and bounded. No HTTP request crossed it, so no threshold capture was emitted. Detailed diagnostic request timelines and the 250 ms activity observer remain available.

| Run | Correct | Operation p95 / p99 | Individual commit p50 / p95 / max | WalSync samples | PostgreSQL full I/O PSI |
|---|---:|---:|---:|---:|---:|
| r1 | 27/27 | 227.0 / 257.0 ms | 3.63 / 8.14 / 32.68 ms | 0 | 0.106 s |
| r2 | 26/26 | 246.0 / 334.1 ms | 3.43 / 6.22 / 9.51 ms | 2 | 0.054 s |

All **104/104** HTTP requests join server request IDs; zero dropped timeline events. All **41 required releases** returned 204. `diagnosis-analysis.json` preserves every operation identity (tenant/user/sequence), request ID, API PID, commit intervals, exclusive timing partition and engine timing. Repeat WalSync samples at 05:56:09.889 and 05:56:20.008 UTC belong to backend **618776**, with no blockers. Fast detailed traces do not contain backend PID, so these samples cannot uniquely join each commit. The threshold mechanism would retain backend IDs for a qualifying slow request; exact future cross-layer joining still needs validation. No per-request WAL-byte assertion is made.

Routine observed commits are millisecond-scale and contribute latency, but do not dominate these operations as the historical envelopes did. Host await was **0.918/0.787 ms**, disk busy **2.68/3.23%**; swap-in deltas **5/71 pages**, swap-out zero. These are sampled windows, not stable capacity estimates.

Limitations retained explicitly: the brief current eligibility count overlapped r1; an offline build attempt overlapped r2 observation. They are diagnostic observations, not matched performance controls. No comparative performance conclusion is drawn from their difference. Two short runs are sufficient for this bounded investigation; non-reproduction does not show the stall was fixed. The original failed qualification is unchanged.

## I. Root-cause assessment

| Classification | Assessment |
|---|---|
| Confirmed | Historical backend waits for WAL durability; correlated PostgreSQL I/O pressure and host latency; no sampled blockers; current ordinary WalSync is observable. |
| Supported hypothesis | Intermittent latency somewhere in the shared host/VM/filesystem/storage synchronization path. Confidence moderate for the broad path, low for any individual layer. |
| Unproven | Checkpoint interaction, host background contention, VM scheduling/flush behavior, device latency, or unusually large request WAL volume as the initiating cause. |
| Unknown | Exact physical cause, recurrence frequency and whether future five-tenant mixed traffic amplifies it. |

## J. Recommended remediation

| Priority / problem | Evidence / confidence | Action | Risk / expected benefit | Validation | Before Phase 4A? |
|---|---|---|---|---|---|
| 1: rare durability tail | Historical24samples; high confidence in wait mechanism | Keep bounded slow capture and timestamped WAL/checkpointer/PSI sampling available | Low diagnostic overhead; improves attribution, not latency | Validate request↔backend joining when slow capture fires; measure capture overhead separately | Prepare observation procedure before timed campaign |
| 2: storage layer uncertain | Verified VM volume plus host latency; moderate broad-path confidence | On recurrence correlate host process I/O, guest disk and VM scheduling | Read-only collection; may isolate contention | Concurrent timestamps/device counters; no destructive benchmark | Monitor during Phase 4A; no speculative move |
| 3: required durable control writes | Five transactions persist; high confidence | Leave behavior unchanged; separately assess batching only with explicit correctness proof | Batching could break revocation/admission/ACK semantics; potential round-trip reduction unmeasured | Focused failure/replay/revocation tests and matched before/after | No implementation required now |
| 4: larger fixtures expired | Historical 50K eligibility failure; high confidence | Decide supported synthetic renewal via authenticated canonical mutation/Kafka | Correctness risk if bypassed; restores trustworthy catalog workload | Full eligibility/content/propagation checks | Required before eligible 50K+ qualification |
| 5: local-only image references | Immutable selected image present; source rebuild passes | Override QUALIFICATION_APP_IMAGE with verified rebuilt image on another host | Low; avoids stale tag dependency | Manifest/schema/runtime checks before load | Required for deployment on another host |

Reject disabling fsync/synchronous_commit/full_page_writes, removing live final transactions, weakening admission, asynchronous cursor persistence without a new contract, acknowledging before durable commit, or process-local authority state. No Redis, replica, second database or other infrastructure is justified by this incident. No speculative fix was applied.

## K. Security and durability preservation

Before/after settings match; ten audited control tables retain forced RLS. Search remains indexed-first under the explicit qualification opt-in; normal feature-flag defaults did not change. Kafka eventing/background indexing source and generation-bound physical index identities remain intact. No fixture validity, offer, inventory, tenant, canonical row or OpenSearch document was repaired. Durable owned cursors, fixed expiry, PIT/generation binding, replay, immediate revocation and required commit acknowledgements retain the tested implementation.

## L. Regression evidence

Historical Phase 3.5 full suite is reused: **1337 passed, 3 skipped, 16 warnings, exit 0**, 2,933.81 seconds. This is not a newly executed suite. All 364 manifest paths, including source, migrations, tests and dependency inputs, are identical. Historical focused88/migration2/static passes and earlier failed attempts remain preserved.

New checks: Ruff source/tests/migrations PASS; Ruff format check PASS; strict mypy **142 source files PASS**; Alembic head **0083**; explicit committed-source/image manifest comparisons PASS; diagnostic correctness53/53 and cleanup PASS. No new production/shared-test change required a new full suite. `git diff --check` historical whitespace warnings are documented in C.

Fresh Docker build from an archive of **committed** Dockerfile, lockfile, source, migrations, infrastructure and tests succeeded. Rebuilt local image: **sha256:c5960194e50019423178c20cf6afe68f514ae607b741126cac9c5180604f347e**. All364 paths match the selected tested image. SQLAlchemy2.0.52/Psycopg3.3.5/Pydantic2.13.5/HTTPX0.28.1/Uvicorn0.52.4 verified. The initial no-network attempt failed downloading an uncached locked Pydantic wheel; the normal-network retry succeeded without source/lock changes. See both build logs. The rebuild was not substituted into historical measurements or newly full-suite-qualified as a different binary image.

## M. Phase 4A readiness

Source checkpoint6d0ed082; schema0083; selected tested31379c6 image and independently rebuiltc596019 image as above. Image IDs are **local-only artifacts**, not portable registry references. Build from committed files, then set `QUALIFICATION_APP_IMAGE` to the verified new image; never rely solely on an old development tag. Required private environments and synthetic fixture credentials must be supplied separately; they are intentionally absent from Git.

Preserve budgets: API **2 workers × pool3 / overflow0, 1.5CPU / 768MiB**; PostgreSQL **1.25CPU / 1GiB /64connections**; OpenSearch **2CPU /3GiB /1GiBheap**; Kafka **1CPU /1.5GiB**; driver **0.5CPU /512MiB**. Diagnostics observer remains0.25CPU/256MiB. No quota changes occurred.

Proposed next workloads remain three startups **10K/25K/50K** and two medium businesses **100K/250K**, progressively provisioned on shared infrastructure. These sizes are proposals, not validated capacity. Phase 4A must plan tenant fairness and concurrent Kafka indexing/search with observed resource headroom. The retained50K catalogs remain expired/ineligible and their missing commercial associations were not invented. All three5K catalogs currently show5000/5000eligible items; current500-product counts also pass. Larger eligible-catalog qualification requires authenticated synthetic renewal and propagation verification first.

Original complete-operation **p95<400ms, p99<800ms, success≥99%**, required tenant/query gates, exact supported facets/results and zero isolation violations remain frozen. Exploratory500ms p95 is separate. No Phase 4A tenants or workload campaign were created.

## N. Worktree preservation

[Final verification](../evidence/phase-3.6/final-verification.json) proves committed and rebuilt source hashes, unchanged retained catalog counts/head sums, outbox/fanout/index-work/transport/configuration counts and generation identities. These are boundary inventories, not a claim of a fresh full independent canonical-assembly audit. Inherited bytes are unchanged except appended ledgers. Final schema0083, sessions0, leases0, open client transactions0; only the original healthy PostgreSQL/OpenSearch/Kafka services remain running.

Five known private secret literals were scanned in inherited and new evidence, including gzip contents; no matches. JWT/private-key pattern screening also found none. No private env, credential state or customer catalog was staged. This is a scoped screening result, not proof against every possible unknown secret. Local runtime outputs remain ignored. Final checkpoint/path/status evidence is recorded with the closing commit; no remote push.

## O. Final status

- **COMPLETE:** worktree audit, local baseline checkpoint, bounded PostgreSQL/storage investigation, reproduction attempt, preservation/static/rebuild verification and Phase4A source handoff.
- **NEEDS_FOLLOWUP:** exact physical WAL-stall cause and recurrence risk; slow-event backend correlation on a future occurrence; larger-fixture renewal decision before eligible load.
- **FAILED_TESTS (historical performance):** original Phase3.5 latency qualification. No new success claim replaces it.
- **Phase4A:** not started. Stop here.
