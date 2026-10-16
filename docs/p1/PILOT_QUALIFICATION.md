# Synthetic customer pilot qualification — 2026-10-09

> Historical report. The project is reviewing its architecture and testing is paused as of 2026-10-16. The pilot containers described here were removed; original results and evidence are retained. See [current project status](../STATUS.md).

### A. Overall Status

**BLOCKED. Customer journey: PASS. Multi-tenant security/correctness: PASS within executed coverage. Small-deployment performance: FAIL.** All requested phases have been executed; the frozen capacity requirement remains unmet. The exact full suite passed 865 tests, and final live regression passed four tests. All 13 valid final load profiles failed performance acceptance, with zero semantic violations across 17,407 measured operations and 313 confirmed foreign-resource denials. Run `20261009-pilot`, UTC 2026-10-09, isolated synthetic data. P1 remains **23/24**: real customers and managed regional infrastructure remain unqualified.

Evidence: [machine summary](pilot-evidence/20261009-pilot/qualification-summary.json), [HTTP transcript](pilot-evidence/20261009-pilot/http.jsonl), [acceptance frozen before testing](pilot-evidence/20261009-pilot/targets.json). Failed attempts are retained with distinct filenames. No staging, commit, inherited-work reset or historical-migration edits were performed by this agent. An external commit `3aa592a` appeared during execution and includes the earliest pilot files; final work remains in the shared worktree.

### B. Architecture Inspection

FastAPI/Python 3.12, SQLAlchemy Core/Psycopg, PostgreSQL forced RLS, JWT source principals, immutable lexical registries/compiler artifacts, durable projection/fanout/index/lifecycle/reconciliation workers, OpenSearch generation indexes and fenced activation/rollback were present. The inspected migration head was 0061. The initial run contained 862 test items: 857 passed and five failed; a separate teardown error was an additional outcome on a test item. The historical 862 count was consistent. Three added regressions bring the final suite to 865 tests.

The campaign adds an authenticated cursor-release endpoint, narrow owner/token-fenced deletion policy in migration 0062, configurable bounded projection batches (default one; pilot eight), a runnable-fanout partial index in migration 0063, smaller rich-hit identity envelopes, and explicit read-committed cursor persistence after repeatable-read search verification. Canonical identity/content verification remains mandatory. Final schema head is 0063. Recorded qualification image `ed3d0d311f46` and final running image `87c46bb75d3f` have identical source/tests/migrations verified file by file; the final up operation rebuilt the image tag. The final container image IDs are retained separately from the earlier provenance snapshot. No public signup, password-login, billing or self-service tenant/source-provisioning API was invented. [Supported API inventory and runbook](API_FIRST_PILOT.md); captured OpenAPI has 65 paths.

### C. Final Docker Architecture

Docker Desktop 4.93.0, Engine 29.8.1, Compose 5.5.1; measured VM 8 CPUs, 25,196,257,280 bytes usable memory (about 23.47 GiB), configured swap 4 GiB. The closed historic Desktop leak investigation was not reopened.

| Service | CPU cap | Memory cap | Runtime process / DB pool |
|---|---:|---:|---|
| PostgreSQL | 1.5 | 1 GiB | one server, max 64 connections |
| OpenSearch | 2 | 3 GiB | one node, fixed 1 GiB JVM heap |
| API | 2 | 768 MiB | one Uvicorn process, pool 5, overflow 0 |
| Projection | 1 | 256 MiB | one process, pool 2, bounded batch 8 |
| Index/lifecycle | 2 × 0.5 | 2 × 256 MiB | two replicas, each pool 2 |
| Reconciler | 0.25 | 256 MiB | one process, pool 1 |
| Snapshot applier | 0.25 | 256 MiB | one process, pool 1 |
| Steady total | **8** | **6 GiB** | pool sum 13 |

Transient driver: 1 CPU/512 MiB; migrations/init exit before load. CPU caps are ceilings; the driver makes total configured ceilings 9 on an 8-CPU VM. Actual generator saturation is measured separately. Runtime reservations total 2.19 GiB, not preallocated memory. PostgreSQL shared buffers 128 MiB, work memory 8 MiB **per operation**, maintenance memory 64 MiB. Pool checkout, connect and statement limits remain unchanged. Indexer polling is one second; projection 0.1 seconds; reconciler/snapshot one second. All long-running workers remain active throughout load.

The disposable project has separate volumes and a private internal network; API alone also joins an edge bridge, publishing only `127.0.0.1:18009`. PostgreSQL/OpenSearch ports are unpublished. Runtime capabilities are dropped, privilege escalation denied, logs rotate 10 MiB ×3, restart policy is unless-stopped. This is one database/node with no HA. [Sizing assumptions and rationale](PILOT_DOCKER_SIZING.md).

### D. Customer Provisioning and Authentication

Existing authorized `local_provision.provision` registers tenant/source/principal and credential version; `issue_token` issues HS256 JWTs with issuer, audience, tenant, source, principal and a 900-second expiry. API authorization rechecks the database registration. Serving admission was set through the existing operator-only policy table under administrator privileges. Operator provisioning is the supported assisted onboarding path; every catalog/configuration/search/mutation/publication action thereafter used actual authenticated HTTP.

Six negative credential cases per tenant passed: expired, wrong audience, wrong issuer, future validity, wrong principal and revoked version. Anonymous, tampered-cursor, foreign-source/principal and valid-signature/mismatched-tenant tests additionally enforce ownership. Random secrets live outside the repository in a private 0600 environment file; reports retain claims and identities, never bearer tokens.

### E. Three Customer Profiles

| Customer | Tenant | Source | Catalog |
|---|---|---|---|
| Pars Digital | `pilot-20261009-pilot-pars` | `catalog` | electronics |
| Aria Fashion | `pilot-20261009-pilot-aria` | `catalog` | clothing/shoes/accessories |
| Khaneh Market | `pilot-20261009-pilot-khaneh` | `catalog` | home/appliances |

Three independent principals and credential registrations. Each originally has 500 products, seven brands, five categories, one taxonomy, 500 offers and 500 inventories. Shared external IDs `PRD-0001..0500`, shared brand names and the exact shared title `گوشی سامسونگ A55` deliberately challenge isolation; incarnations and generation provenance differ.

### F. Persian Catalog Generation

Seed 20261009; three retained JSON catalogs contain 1,500 original products. Titles, descriptions, brand/category references, text attributes, identifiers, IRR prices and stock map to existing typed contracts. Arabic ي/ك, Persian ی/ک, ZWNJ versus spaces, repeated whitespace, Persian/Western digits, English model IDs, near duplicates, exact collisions, absent queries and tenant-specific sentinels are included.

Original offers omitted the compiler's required commercial freshness field. Earlier empty offer-filter results were therefore **not qualified**. After ranking comparisons, 1,497 live original offers were repaired through public typed CAS mutations, and seven title-only replacement examples were repaired to preserve rich catalog metadata. Future fixtures now supply freshness initially and preserve fields on replacement. Exact stock/price cursor membership subsequently passed: Pars 455, Aria 451, Khaneh 456.

### G. Catalog Ingestion

| Tenant | Original submitted | Accepted | Rejected | Published | Indexed | Searchable |
|---|---:|---:|---:|---:|---:|---:|
| Pars | 500 | 500 | 0 | 500 | 500 | 500 |
| Aria | 500 | 500 | 0 | 500 | 500 | 500 |
| Khaneh | 500 | 500 | 0 | 500 | 500 | 500 |

Typed dependencies, original item mutations and publications used public APIs; database access did not fabricate ingestion. Counts were proved by complete cursor traversal, exact membership/title comparisons and validated generation requirements. Idempotent replay preserved immutable receipt identities. Later intentional add/delete/update/recovery operations are separate from these original totals. Accepted requests and eventually searchable data are distinct: two 120-second mutation-readiness attempts and one 1,200-second offer-repair readiness attempt failed and remain in evidence. A resumed completion time is not the original indexing latency.

### H. Search Configuration V1

All three immutable V1 registries: title→`title` weight 10; brand→`brand_name` weight 3; description→`description` weight 1; searchable keyword identifier→`item_id` weight 1. Identifier/source/category/stock/price are filterable, facetable and sortable, mapping respectively to `item_id`, `source_id`, `category_ids`, `offers.stock_state`, `offers.price_amount`. Price filters specify currency IRR and amount scale 0. Page default 20, max 100; one shard, zero replicas. Compiler 1.1 produces the actual rich `catalog-index-v2` artifact even though public base-generation schema metadata retains the historical `title-index-v1` label.

### I. Initial Search Results

Real POST search for `آزمونرتبه`: every V1 returns `PRD-0005, PRD-0002, PRD-0003, PRD-0004`. Complete original catalog traversal returns exactly 500 authorized unique items per tenant. Tenant sentinels return only `PRD-0006` and that source's facet. [Actual ranking responses](pilot-evidence/20261009-pilot/ranking-comparison.json). Persian normalization is also exercised in live regressions.

### J. Search Configuration V2

| Tenant | Title | Brand | Description | Identifier |
|---|---:|---:|---:|---:|
| Pars | 2 | 10 | 5 | 1 |
| Aria | 1 | 10 | 3 | 1 |
| Khaneh | 2 | 9 | 6 | 1 |

All six original V1/V2 lifecycles completed real registry publication, compilation, compatibility analysis, planning, construction, compiled-index preparation, rebuild, catch-up, validation and fenced activation. Pars changes first while the other tenants retain V1; Aria/Khaneh V2 then build concurrently. Configuration is immutable and generation-bound, not a mutable API boost applied to old indexes.

### K. Before/After Ranking Comparison

| Tenant | V1 result order | V2 result order |
|---|---|---|
| Pars | 5, 2, 3, 4 | 5, 3, 4, 2 |
| Aria | 5, 2, 3, 4 | 3, 5, 4, 2 |
| Khaneh | 5, 2, 3, 4 | 5, 3, 4, 2 |

Numbers abbreviate `PRD-000n`. Product 2 matches title only, 3 brand only, 4 description only, 5 title plus description. Brand/description promotion demotes product 2 from second to fourth; Aria's strongest brand weighting moves product 3 to first. These are observed BM25/boost results on unchanged catalog text during the comparison. The public response does not expose numeric scores; no invented linear score is reported.

### L. Tenant Isolation

21 recorded adversarial API cases plus authentication/schema/foreign cursor checks: foreign receipts/generation operations/rollback return 404, body tenant/source authority mismatches 403, foreign incarnation 409, forged tenant/principal association 401, foreign search cursor 400 `INVALID_SEARCH_CURSOR`, foreign release 404, owner release 204. A requested foreign source filter yields an empty authorized result. Same-ID canonical ownership has three distinct incarnations.

All 70 inspected platform root tables enforce and force RLS. Under the actual non-superuser/non-BYPASSRLS app role, all 60 readable tables were checked for foreign rows. Pool size one deliberately reused a connection across 12 tenant transactions, six rollbacks and cleared context; three worker-scoped transactions also proved context cleanup and foreign canonical denial. [Isolation evidence](pilot-evidence/20261009-pilot/correctness.json). Repeated foreign probes continue through load; 429/503 are availability outcomes, not counted as confirmed authorization denials.

### M. Concurrent Tenant Operations

Three tenants concurrently create, replay, update, delete and race canonical CAS mutations. Duplicate receipts remain stable; stale CAS returns 409; each two-writer race accepts one revision and rejects the other; deleted product 8 becomes tombstoned and disappears from search.

Continuous V1/V2 watch recorded 856 Pars, 908 Aria and 908 Khaneh observations without forbidden ranks/provenance. A further real Pars V3 build/activation/rollback ran alongside 227 Pars searches, 227 Khaneh sentinel searches and seven Aria writes spanning activation. Aria's last write and Khaneh's configuration were preserved. Mixed load adds actual CAS writes while other tenants search. [Concurrent transition](pilot-evidence/20261009-pilot/concurrent-transition.json).

### N. Load-Test Scenarios

Frozen p95 <400 ms, p99 <800 ms; expected success ≥99%, zero critical semantic failures/OOM/unexplained crashes. Target: 15 users across three tenants. Eight closed-loop stages: 1 tenant/1 user; 1/5; 2/10; 3/15; 3/30; 3/50; mixed 3/15 with one-second writer think time; noisy 3/30 with 85/10/5 tenant selection. Each lasts 60 seconds plus drain, one-second think time, seeded initial jitter and five-second cooldown.

Queries rotate through five tenant categories, model M12, ranking probes and misses. Every tenth sequence is an exact sentinel/source-facet probe; every seventh applicable sequence adds stock/price filters. Independent lexical, broad filtered, faceted, identifier sort and pagination profiles each offer 50 page operations/second for 60 seconds (3,000 arrivals), with no think time and a bounded 128-operation generator. Pagination uses 12 streams/tenant and checks complete four-item traversal with no duplicates. Front-end cleanup uses the authenticated release API; no cursor quota or dependency timeout is raised.

Every 200 validates membership/title, active generation, compiled digest and sentinel/source semantics. Observed HTTP response latency and compound page-plus-cleanup latency are retained. Supplemental HTTP timers in these runs included generator queue wait; derived endpoint timing subtracts that independently recorded wait. The acceptance gate conservatively uses compound operation latency, including client queue and cleanup. These are distinct measurements; queued pagination time is not backend HTTP time. Open-loop gates also require zero errors and ≥47.5 actual operations/second. Increasing offered users does not establish supported capacity. Partial campaigns interrupted for root-cause fixes are retained and not counted as final qualification.

### O. Performance Metrics

All rows below failed frozen acceptance. Latencies are compound operation milliseconds; RPS uses actual elapsed time including drain. Success includes required cleanup, so a 200 search with failed cleanup is an operation failure.

| Profile | Operations | Actual RPS | p50 ms | p95 ms | p99 ms | Success | Failures |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline 1 VU | 42 | 0.69 | 331.1 | 790.6 | 1063.1 | 100.00% | 0 |
| Light 5 VU | 197 | 3.23 | 384.1 | 1436.1 | 1686.2 | 100.00% | 0 |
| Moderate 10 VU | 308 | 4.98 | 864.4 | 1915.2 | 2480.7 | 100.00% | 0 |
| Target 15 VU | 348 | 5.60 | 1613.3 | 3038.2 | 3344.5 | 100.00% | 0 |
| Elevated 30 VU | 379 | 5.92 | 3791.9 | 6794.7 | 8082.3 | 99.74% | 1 |
| Stress 50 VU | 424 | 6.64 | 5554.2 | 9941.6 | 10831.1 | 87.26% | 54 |
| Mixed 15 VU | 316 | 5.04 | 1948.8 | 3462.9 | 3781.8 | 100.00% | 0 |
| Noisy 30 VU | 393 | 6.06 | 3773.2 | 6270.5 | 7925.6 | 99.49% | 2 |
| 50/s lexical | 3000 | 44.79 | 984.0 | 9274.6 | 13131.1 | 5.43% | 2837 |
| 50/s filtered | 3000 | 41.22 | 273.5 | 9773.2 | 13458.4 | 0.50% | 2985 |
| 50/s facets | 3000 | 40.33 | 1562.7 | 10308.1 | 13475.3 | 4.70% | 2859 |
| 50/s sort | 3000 | 43.13 | 560.9 | 9003.6 | 12136.2 | 4.40% | 2868 |
| 50/s pagination (corrected) | 3000 | 15.87 | 65855.1 | 123057.8 | 128443.7 | 99.97% | 1 |

The 15-user target had **348/348 successful operations**, but p95 3,038.2 ms versus <400 ms and p99 3,344.5 ms versus <800 ms. Derived target HTTP-response p95 was 2,450.4 ms, so cleanup accounting does not explain away the failure. No tested full mix, including the one-user baseline, qualified. Mixed load achieved 24 actual CAS mutations over about 63 seconds (about 0.38/s); its configured one-second writer think time did not deliver one write per second.

Corrected pagination had 2,999 HTTP 200 and one 503, 732 complete traversals, zero duplicate/provenance/title violations and 756/756 successful 204 cleanup requests. Offered 50 page operations/s became 15.87/s including 189.095-second drain. Compound p95 123,057.8 ms includes stream queues; **derived HTTP-response p95 was 2,699.4 ms**, not 123 seconds. Arrival scheduling p95 lateness was 14.38 ms. It independently fails latency, zero-error and throughput gates, and its actual runner exit was **2**. This isolated rerun followed natural cursor/admission expiry and 20 intentional recovery additions (final catalog 520/500/500); the four-item ranking-query membership remained unchanged.

Lexical/faceted/sorted open-loop generator scheduling fell seconds behind; errors include API concurrency 503, durability/dependency failures, session-quota 429, timeouts and cleanup errors. Back-to-back cohorts can retain TTL-bounded admission/cursor state after failures. They establish failed workload acceptance, not a clean 50-RPS backend capacity estimate. [Exact profile selection](pilot-evidence/20261009-pilot/final-campaign.json), [derived network timings](pilot-evidence/20261009-pilot/network-latency-derived.json).


Generation timing uses compiled-index request to activation from actual operation timestamps; harness resume counters are supplemental only. In particular Pars V1's 19.77-second resumed counter is not a full build duration. First indexing diagnostics observed six OpenSearch calls/document and roughly 49 completed items/minute; a subsequent two-consumer minute reached roughly 70–72/minute under a different host/work mix. This is not a controlled promise of steady rich-catalog throughput or the historical tiny-fixture bulk SLA. Full generation and final recovery convergence timings are reported separately.

| Tenant / registry | Compiled request → activation (s) |
|---|---:|
| pars / V1 | 703.29 |
| pars / V2 | 422.85 |
| pars / V3 | 252.12 |
| aria / V1 | 438.72 |
| aria / V2 | 643.62 |
| khaneh / V1 | 398.98 |
| khaneh / V2 | 644.34 |

Offer repairs required **1,593 s (Pars), 1,806 s (Aria), 1,805 s (Khaneh)** from first accepted patch to the first complete filtered traversal in the transcript. These timings include durable historical backlog; the first 1,200-second readiness attempt failed. The later roughly 54-second resumed verification is not a propagation SLA. [Timestamp derivation](pilot-evidence/20261009-pilot/freshness-propagation-timing.json).

### P. Docker Resource Analysis

Final 17.4-minute load-window sampling found PostgreSQL mean Docker CPU **122%**, with **5,688/10,421 periods throttled (54.6%)** and 1,248 s accumulated throttled time. API mean CPU was 82%, OpenSearch 39%, and workers remained active. This supports a database/verification-path bottleneck; CPU percentages use 100% for one CPU. Peaks alone do not prove causality. Raw short Docker samples can exceed period-averaged quotas; cgroup usage/throttle deltas are retained alongside them.

| Service | Peak memory in final load window | Mean sampled Docker CPU |
|---|---:|---:|
| PostgreSQL | 170 MiB | 122.2% |
| OpenSearch | 1.56 GiB | 38.6% |
| API | 297 MiB | 82.1% |
| Projection | 71 MiB | 28.8% |
| Indexer 1 / 2 | 71 / 70 MiB | 16.1 / 16.8% |
| Reconciler | 70 MiB | 21.8% |
| Snapshot | 65 MiB | 8.5% |
| Driver | 75 MiB | 27.7% |

The independent peak-memory sum is below 3 GiB; these are not simultaneous maxima. Across final profiles: PostgreSQL at most 11 connections against 64, zero reported deadlocks/temp spill bytes; database about 119 MiB. OpenSearch stayed green; heap at most 71%; search/write queues and rejections and circuit-breaker trips remained zero. VM `/proc/swaps` samples showed zero used, but OpenSearch node statistics briefly reported up to 552,960 swap bytes (0.53 MiB); do not equate the sampling methods or claim uniformly zero swap. No OOM kill or automatic restart was observed. The final process snapshot shows each API/worker container has one application process plus its init process; PostgreSQL has 16 processes including server/backends/background tasks, and OpenSearch one Java process. All eight runtime containers are healthy. The driver hit a sampled 118.5% CPU and lexical/faceted/sorted open-loop scheduling lateness reached seconds, so those profiles also failed generator validity. [Resource window](pilot-evidence/20261009-pilot/final-load-resources.json).

Pool checkout wait and host disk latency/IOPS/utilization were not instrumented; SQL slow statements, active/waiting database sessions, locks, bytes, queues, Docker I/O counters, JVM GC and filesystem statistics are available. A sampled memory/CPU peak or zero OOM is not a long-soak leak/headroom proof. PostgreSQL work memory is per operation; fixed memory limits alone do not prove a mathematical worst-case bound.

### Q. Bottlenecks and Tuning

| Finding | Controlled change | Observed evidence / limit |
|---|---|---|
| Full-module worker health import took 28.59 s under cap | standard-library heartbeat probe | same 5 s probe timeout and 15/60 s heartbeat freshness; no authority relaxed |
| Private-only API bridge was not reachable through loopback publishing | API-only edge bridge | actual host HTTP works; database/search remain private |
| One index consumer, six engine calls/document | two consumers under same combined 1 CPU/512 MiB | throughput minutes retained; lease fences unchanged |
| Fanout producer outran one projection per tenant turn | bounded batch eight, default one elsewhere | normal leased claims, transactions and per-tenant turns preserved |
| PostgreSQL cap throttled durable queue processing | 1→1.5 CPU, memory/pools unchanged | before/after cgroups and completion-minute evidence; nonidentical queue mix |
| Projection work remained behind fanout | 0.5→1 CPU, pool/memory unchanged | before/after queue/cgroup measurements retained |
| Entire rich hit copied recursively | shallow strict identity envelope | canonical rich verification preserved; profiling found 0.254 s deepcopy cost in an instrumented broad query |
| Idle fanout claim scanned 8,029 completed rows / 7,930 buffer hits | migration 0063 partial runnable index | actual worker-role identical lookup 49.909→0.176 ms; 5 buffer hits after |
| Aggressive index lifecycle polling loaded PostgreSQL during search | restore existing 1 s interval | sampled database CPU 145%→38%; final whole-stage results remain decisive |
| Cursor cleanup inherited repeatable read on a held pooled slot | explicit read committed persistence phase | two actual 40001 concurrent-delete errors traced; real concurrent regression added, repeatable-read result verification retained |

Remaining broad-match cost includes complete canonical candidate reconstruction and verification; do not remove these security/integrity checks to meet latency. Initial invalid filters, empty offer results, readiness failures and failing latency runs are retained. Acceptance thresholds and existing HTTP/dependency/search timeouts were unchanged. Lifecycle polling was extended from 480 to 1,200 seconds after measured builds exceeded eight minutes; this observation budget does not convert slow builds or failed mutation-readiness deadlines into passes.

### R. Security Findings

No confirmed cross-tenant disclosure or authorization bypass in executed coverage. Two pagination cohorts were invalidated for harness defects, not selected for acceptance: inconsistent facets across pages caused cursor mismatch; a later cleanup-failure bookkeeping defect falsely compared new first-page IDs against the completed previous traversal. The retained audit proves all 82 duplicate flags were first-page requests without a cursor. These failed raw logs remain available. After correcting both defects, the final 3,000-operation pagination profile had zero semantic violations. [Invalid cohort audit](pilot-evidence/20261009-pilot/pagination-invalid-cohort-audit.json). Cursor release closes an availability/lifecycle gap, with exact token/source/principal/version fencing and no broader early-delete grant. Narrow migration policy and regression tests protect anonymous/foreign/tampered access and unreleased cursor replay. Exhausting 16 sessions, releasing one and admitting exactly one replacement is tested.

Local OpenSearch uses its bundled TLS/security with certificate verification disabled privately and an operator credential; this is a production hardening limitation, not a claim of managed certificate or least-privilege engine rollout. Tenant source principals retain existing control-plane permissions; a separate end-user/tenant-admin role model is not demonstrated. Cross-tenant negative results bound the evidence; they cannot prove every possible attack impossible.

### S. Data Integrity and Contamination

Original catalog membership/title checks, RLS visibility, generation/configuration provenance, source facets, unique incarnations, idempotency, CAS races, deletion tombstones and rollback prove independent consistency within executed coverage. Intentional load mutations are tracked separately. Restoring omitted rich fields was a fixture correction through public CAS, not unexplained corruption. Search failure responses never count as successful correctness checks. Mixed-write freshness was verified at convergence; the campaign did not continuously sample single-item linearizability during each write. Before/after fault inventories hash canonical/configuration rows; ephemeral work/admission/cursor state is intentionally separate.

Before/after API/engine/database interruptions preserved every hashed canonical/configuration table. Mixed load accepted 24 additional CAS mutations; the final title converged before the fault baseline. Original 500 live products per tenant became 500 after each one-add/one-delete correctness exercise; subsequent recovery deliberately adds 20 Pars products, leaving 520/500/500 live roots. This intentional change is separate from the original 1,500-item comparison and load run. The final complete HTTP cursor traversal verified exactly 520/500/500 live items, all expected titles, active generations and compiled digests, with no duplicates. Read-only canonical counts independently matched and retained one intentional tombstone per tenant. [Final catalog snapshot](pilot-evidence/20261009-pilot/final-catalog-snapshot.json). The four final live regressions passed; no unexplained corruption was observed.

### T. Failure and Recovery

API restart, OpenSearch stop/start and PostgreSQL pause/unpause completed on the owned stack. Engine-down search returned 503 `SEARCH_UNAVAILABLE` in **0.125 s**; frozen-database access returned 503 `DURABILITY_UNAVAILABLE` in **10.572 s** (multiple bounded database waits can contribute to request latency). After restoration, all three sentinels/canonical identities passed, and all 13 canonical/configuration table inventories were **identical**.

With both indexers stopped, 20 real canonical items/publication were accepted. Projection was restarted while that backlog existed, indexers restarted, and all 20 exact item IDs became searchable in **24.477 s**. This verifies durable recovery for this actual backlog. It does not claim an abrupt power loss or lease-expiry fault was injected in the pilot; the full suite separately exercises worker process loss after engine acknowledgment. Telemetry during a paused database is unavailable and is marked accordingly. [Fault responses and inventories](pilot-evidence/20261009-pilot/recovery-verify.json).

All faults affect only the explicitly owned disposable project. A successful stop/start does not establish HA, failover RTO or regional outage qualification. The database client's existing 5.5-second wait bound protects against a frozen server unable to run its own statement timeout; it was not raised by this campaign.

### U. Rollback

Pars V2→retained V1 completed, restoring actual rank order `5,2,3,4` with Aria/Khaneh unchanged. The later concurrent V3→V1 rollback also completed after the observed activation/writes. The protected canonical catalog was not reverted. Final serving registry labels are Pars V1, Aria V2, Khaneh V2; serving generation versions are separate fenced counters and advanced through rollback.

### V. Test Results

Initial exact full gate: **857 passed, 5 failed, 1 error, 2 warnings**, 3,866.94 s, exit 1 (862 test items; the error occurred at teardown on an already counted test). Failures included OpenSearch read timeouts/availability while the pilot concurrently built rich indexes on the same VM. The failures included two test-owned index leftovers from timed-out fixture teardown. Isolated replay did not reproduce the six failed/error cases. Shared-host contention is plausible, but a later pass alone does not prove the historical root cause; no failure is hidden.

A new concurrent-cursor regression's first fixture-expiry setup violated the existing creation/expiry check: **1 failed, 2 passed, 4 warnings**, 29.08 s. A focused replay before the corrected fixture image was available repeated that setup failure: **1 failed, 8 passed, 2 warnings**, 42.55 s. The fixture now uses a consistent past creation/expiry pair. Existing six failed/error nodes were included explicitly, not skipped.

**Final isolated focused replay: 9 passed, 2 warnings**, 42.39 s, exit 0. This includes all six earlier failed/error nodes and the three new cursor regressions. **Exact complete gate: 865 passed, 0 failures, 0 errors, 2 warnings**, 1,754.48 s pytest runtime (29 min 14 s), 1,799.48 s total command wall time, exit 0. The owned pilot was stopped throughout; normal settings, timeouts and test selection were unchanged. The warnings are the existing Starlette/httpx and AnyIO deprecations. [Full log](pilot-evidence/20261009-pilot/full-suite-final.log), [exit and timestamps](pilot-evidence/20261009-pilot/full-suite-final-exit.json).

The two indexes proven added by the failed initial test run were removed after the full gate, only after exact index UUID verification and confirming no generation row in the test database. No pilot/customer index was affected. [Owned orphan cleanup](pilot-evidence/20261009-pilot/test-owned-orphan-cleanup.json). Live three-tenant regressions originally passed **4/4 in 13.91 s**. Final rerun after corrected pagination and complete catalog verification passed **4 tests, 0 failures/errors/warnings, 13.09 s, exit 0**, including strengthened nonempty digit/whitespace assertions. [Final live log](pilot-evidence/20261009-pilot/live-regression.log.1).

### W. Static Verification

**PASS:** whole-project Ruff check; Ruff formatting check (**438 files already formatted**); strict existing `mypy` invocation (**124 source files, no issues**); base test and effective pilot Compose validation; `git diff --check`. The first final formatting attempt found one new qualification-helper line; it was formatted, and the whole check rerun passed. No new suppressions were introduced. Final scan found no generated private secrets or JWT-shaped bearer material in the retained pilot evidence/documents. [Secret scan](pilot-evidence/20261009-pilot/secret-scan.json). Frozen target bytes are identical. All source/test/migration files in the earlier image provenance manifest still match; both recorded qualification images contain 287 Python files identical to the final workspace. [Static evidence](pilot-evidence/20261009-pilot/static-verification-final.json), [whole-check output](pilot-evidence/20261009-pilot/static-final-complete-recheck.log), [image/source verification](pilot-evidence/20261009-pilot/image-source-verification-final.json).

### X. Reusable Pilot Toolkit

`qualification/pilot/` contains deterministic catalogs, safe owned-project runner, assisted provisioning/authentication and HTTP transcript utilities, full generation journey, adversarial RLS/CAS tests, transition watcher, concurrent operations, offer-freshness membership verification, bounded semantic load, database/OpenSearch/Docker metrics, faults, live regression, diagnostic profilers and machine aggregation/hash manifest generation. Raw samples and failed logs remain reviewable.

```sh
python3 qualification/pilot/run.py all --run-id my-pilot --suffix final
python3 qualification/pilot/run.py load --run-id my-pilot --stage target
python3 qualification/pilot/run.py recovery --run-id my-pilot
python3 qualification/pilot/run.py regression --run-id my-pilot
python3 qualification/pilot/summarize.py docs/p1/pilot-evidence/my-pilot --campaign final --manifest
# Existing exact complete gate:
docker compose --env-file .env.example --profile test run --rm tests
```

Use `down` to stop this owned project while preserving its volumes; explicit `cleanup` additionally deletes only its disposable volumes. The runbook explains immutable restart/replay behavior and private secret storage. Concurrent unrelated full suites/load campaigns share VM resources and should be isolated for reproducible acceptance.

### Y. Remaining Limitations

**Performance remains blocked.** No tested full search mix has met p95 <400 ms and p99 <800 ms, including the one-user final baseline. Three-tenant 15-user requests can be functionally correct while missing latency objectives. The 50-RPS campaign encountered overload, session quotas, cleanup failures and generator saturation; those figures establish failed acceptance, not a clean maximum backend throughput. The corrected isolated pagination profile also failed acceptance, despite 732 complete traversals without semantic violations. Both invalid harness cohorts and all failing capacity attempts are retained. No traffic commitment follows from memory headroom or a healthy engine.

Synthetic three-tenant fixtures do not satisfy the outstanding real-customer/regional P1 requirement. No long soak, managed infrastructure, HA, backup/restore/PITR drill, live production traffic, SSD latency/IOPS guarantee, regional certificate deployment, capacity commitment or new user/admin permission model is claimed. Onboarding remains operator-assisted. Databases and search indexes include retained generations and realistic typed dependencies; commercial freshness and source authority must be honored by real clients. Larger catalogs are bounded by the existing complete-candidate limit and require measured scale work.

### Z. Final Engineering Assessment

1. **Yes, operator-assisted.** Existing provisioning/token tooling registers independent source principals; public self-service signup/login remains absent.
2. **Yes.** All original 500 products per tenant were accepted, published, indexed and verified by authenticated complete HTTP traversal.
3. **Yes.** Immutable compiled registries support title, brand, description and identifier search plus supported filters/facets/sort.
4. **Yes.** Actual V1/V2 queries changed rank order as recorded in K; data text was unchanged during the comparison.
5. **Yes within functional coverage.** Three tenants searched concurrently with CAS ingestion, independent generation activation and rollback. The frozen performance target failed.
6. **No confirmed leakage.** API, forced-RLS, reused connection, generation provenance and load semantic checks passed; 313 foreign-resource denials were confirmed in selected profiles.
7. **No unexplained corruption observed.** Final membership/title checks and all 13 before/after fault hashes passed. Intentional mutations and fixture corrections are documented; invalid duplicate flags were audited harness defects.
8. **No full mix met all acceptance gates.** The target achieved 5.60 operations/s at 15 VU with 100% operation success but 3.04-second p95. Baseline also failed latency; no qualified customer traffic commitment follows.
9. **Initially, slow health imports and durable indexing/fanout processing.** Indexing diagnostics measured roughly 49 items/minute and six engine calls/item; later PostgreSQL throttling/idle claim scans and broad canonical verification were measured.
10. **Measured candidate: 8 CPU ceilings and 6 GiB runtime caps on this 8-CPU/24-GiB VM, plus transient driver.** It accommodated catalogs without OOM but is not performance-qualified for 1–3 customers. See C/P for actual process/pool/memory evidence.
11. **Suitable for supervised internal functional/security trials; blocked for a customer pilot promising the declared latency/load.** Keep operator onboarding and synthetic qualification boundaries explicit.
12. **Capacity and propagation work, long soak, larger/real catalog evaluation, real customers and managed regional access, hardened certificates/roles, backup/restore/PITR and HA drills.** P1 remains 23/24; a single node does not qualify production HA.
