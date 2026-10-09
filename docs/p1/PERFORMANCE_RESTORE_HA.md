# Task 18 performance, recovery and deployment qualification

The local Task 18 campaign uses real canonical APIs, managed generations, PostgreSQL
and OpenSearch. It establishes executable behavior on a single Docker workstation.
The frozen regional three-zone release campaign and literal chosen-customer pilot
remain separate acceptance requirements. A Docker hostname or three containers on
one workstation cannot establish independent failure domains.

## Evidence and workload boundaries

Raw continuation evidence is in [task18-evidence](task18-evidence/). Failed attempts
are retained alongside corrected runs. `qualification/task18` contains repeatable
fixtures, read-only load routing, resource capture, isolated HA services and regional
candidate manifests. No benchmark or fixture writes directly into a production cell.

`scale_fixture.py` builds 2,000,000 roots across 100 independent source-owning tenants.
Each tenant repeats the same 20,000 raw item IDs to stress identity isolation. Rich
anchors use ordinary canonical CRUD/publication/projection and managed generation
construction, catch-up, validation and activation. Bounded administrative COPY and
external-version bulk writes fill 19,997 plain roots per tenant, including exact
canonical/materialization/index/visibility proofs. This synthetic seeding is solely
physical-corpus construction, never measured ingestion or rebuild throughput. The
manifest records source principals, immutable generations and actual counts; tokens
are minted in memory for the load campaign and never saved with evidence.

The unchanged `qualification/task09/benchmark.mjs` drives the actual Task 18 API via
a local adapter. Operation assertions check authorized item/group totals, unique IDs,
same-offer selection, facets and complete three-page cursor traversal. Fixed resource
budgets, physical root counts, open-loop arrivals, achieved throughput, scheduler
lateness, errors, P50/P95/P99/max and resource samples must accompany results. The
local gateway reports its own process usage distinctly from separately captured API
container statistics. The read-only engine proxy exposes only the benchmark's four
administrative metric/cache paths and binds to workstation loopback.

The frozen per-operation latency gates are P95 <400 ms and P99 <800 ms at 50 QPS.
For local diagnostics the generator admits a documented 5% completion-rate tolerance
and requires zero request or semantic errors. Cold and warm phases are separate.
100/250/500-QPS mixed runs and independent replica-count campaigns are measured even
when an overloaded local budget fails; failed runs do not become qualified evidence.
Bulk >=10 records/s, pure engine indexing >=10 documents/s, full projection/index/
visibility pipeline >=5 documents/s and parent fan-out <=10 seconds for the original
small fixture are transparent derived local thresholds, not frozen production guarantees.
The separately declared 102-dependent campaign uses <=60 seconds, as recorded before
execution in its threshold artifact and described below.
Snapshot authority replacement and full cursor traversal have separate measurements.

## Canonical-only restore and reconstruction

Use an isolated database and engine; stop all writers, connectors, workers and ingress
before restoration. Back up canonical PostgreSQL with all schemas, constraints,
receipts, journal/outbox, native ordering floors, source registrations, ownership and
publication, generation/configuration/compiler provenance, retained generations,
recovery attempt history, bulk manifest/checkpoints/outcomes and object metadata.
Protect the matching durable object directory/volume separately; object bytes cannot
be recovered from PostgreSQL rows. Back up PostgreSQL roles with provider-supported
secret handling; do not place plaintext credentials in repository evidence.

The executed drill used a consistent `pg_dump -Fc`, an isolated `search_restore`
database, `pg_restore --exit-on-error` and exact sorted per-table count/SHA inventories.
The source fixture contains richer catalog, a managed active and retained generation,
superseded catch-up attempts, compiled profiles and a pending object-backed import.
`finish-restore-verify-5.log` proves restoration of those inventories, closed serving
when the physical index is absent, and ordinary bulk resume after recovery.

OpenSearch is derived. A missing active managed index first fails closed. With ingress
closed, run `python -m search_platform.infrastructure.restore_search TENANT` under the
privileged migration/operator database role. It commits source admission closure,
locks canonical authority, verifies immutable compiled construction ownership and
canonical dependency/materialization proofs, and reconstructs in bounded pages using
exact external versions. Partial reconstruction is safely repeatable. It never changes
serving authority or reopens admission. The runtime app/worker role cannot execute it.

Then construct, rebuild, catch up, validate and activate a new managed generation
through the normal lifecycle. Preserve historical retained/configuration evidence.
Compare the declared rich filter/facet/sort/group/cursor slice before explicitly
readmitting each source with the operator source-policy CLI. The executed drill
reconstructed the old active index, activated a separately qualified replacement,
resumed its pending import and verified same-offer price/stock/facet behavior. Stop on
any inventory, ownership, compiler, canonical-proof or semantic mismatch.

## Executed local failure and PITR drills

`ha.compose.yaml` owns isolated volumes and a private network, three PostgreSQL nodes
and three manager/data engine nodes. Never reuse these names for another deployment.
Three engine copies are demanded by a generation-bound `replicas: 2` index contract;
construction/validation requires green allocation. The test profile verifies exact
compiled ownership on every managed write. Public search may continue from healthy
allocated copies during a single-node loss if canonical verification succeeds.

The drill accepted a receipt with a synchronous standby, fenced/stopped the writer,
promoted that standby and proved the acknowledged receipt plus all prior configuration,
generation and recovery histories survived. A data/manager node loss preserved rich
search; a paused configured engine endpoint returned retryable 503, canonical writes
continued and search converged on recovery. A paused PostgreSQL writer now triggers
the client's monotonic socket deadline, rolling back its uncommitted mutation with no
receipt. On reconnect, exact retry accepts once and replays the same durable receipt.
These measurements do not establish provider regional RPO/RTO.

PITR used an actual `pg_basebackup -X stream`, archived WAL, a saved flush LSN between
two accepted receipts and a fresh isolated replay target. At the paused target, the
first receipt exists and the later receipt does not; schema 0056, both compiled
configurations and all three catch-up attempts survive. The clone is kept isolated
and is not promoted into original serving authority.

Before closing the failover drill, the old fenced writer's entire data directory was
archived with an integrity-checked SHA, then only that owned volume was reseeded from
the promoted writer. Final evidence proves one writer, a streaming synchronous
standby, a third streaming candidate and all three engine nodes green. Local services
were stopped cleanly with backups/volumes retained. They can be resumed for inspection
without deleting historical evidence.

## Regional deployment and real-customer handoff

[deployment/README](../../qualification/task18/deployment/README.md) defines concrete
API/worker/migration resources, separate secrets, no Kubernetes role grants,
non-root read-only containers, heartbeat probes, zone spread, PDBs, immutable-image
rendering and default-deny ingress/egress with explicit private endpoint allowlists.
The provider must provision the durable multi-zone object PVC and verified-TLS private
PostgreSQL/OpenSearch services. No unreviewed manifest is applied automatically.

The available kubeconfig selects Docker Desktop on the local workstation; an
authenticated read-only `/version` probe returned connection refused. It provides
no managed regional context or independent provider zones. A chosen real customer,
authorized source credentials, query adapter and pilot slice are also absent. The
local source mapping/full-shape connector/canary/rollback rehearsals prepare those
campaigns; they cannot substitute for the literal regional/customer contract. Keep
admission closed until provider and customer owners supply and qualify those inputs.

The larger local ingestion diagnostic freezes additional derived criteria before its
first run: 102 rich brand dependents converge through fan-out/projection/index/
visibility in <=60 seconds, and a maximum admitted 1,000-item atomic scope commit
finishes in <=100 seconds (>=10 items/s). Initial authority publication and same-ID
whole replacement are measured separately from ten bounded upload chunks and manifest
validation. These modest local admission criteria do not revise regional thresholds.

Shared search budgets are now a database-fenced token bucket and source-private
leased reservations (schema 0057), with a conservative crash-expiry policy and a
cooperative request deadline. The per-tenant limit is shared by all registered
sources and all API replicas; source canary policy is evaluated before admission.
Freeze the operator-only rate/capacity policy with each campaign and report quota
rejections explicitly when testing a dominant tenant outside its declared budget.
The earlier restore/HA/PITR evidence used schema 0056; its recorded provenance
remains unchanged. A separate actual pg_dump/pg_restore drill at schema 0057
checks the new operator admission policy and runtime acquire/release privileges,
alongside canonical/configuration/ingestion/recovery inventories.

The original one-pod adapter measured a complete three-page traversal for each
pagination arrival, creating up to 150 API requests/s at a nominal 50 traversals/s.
Those failed overload diagnostics remain preserved. Task 14 §9 specifies page
operations, so the corrected adapter sends exactly one API request per arrival and
maintains bounded source-private cursor chains. It checks every page against the
expected prefix and every completed chain against the full eligible sequence;
page, completed-traversal and expiry counters accompany raw measurements. The
pre-run page-unit addendum leaves API resource and latency/error gates unchanged.

The initial asynchronous load adapter also spent excessive time in optional-library
detection and connection scheduling. It now uses the already locked synchronous
HTTP client through a bounded 128-thread executor. This qualification-only routing
change introduces no dependency, token, result or authority cache. The physical scale
corpus subsequently exposed canonical tenant/item lookups scanning source-oriented
index ranges. New migration 0058 adds the corresponding nonunique index; observed
three-candidate query time fell from about 13 ms to under 1 ms. Schema 0059 reduces
search context setup to one private invoker call while retaining live registration
checks and transaction-local forced RLS. Failed measurements and original query plans
remain available with corrected runs.

Each admitted API search now retains one bounded pooled connection through its
admission, canonical/PIT/cursor work and release. Admission still commits before
engine I/O; presentation/cursor storage and release use separate source-fenced
transactions. Holding the pool slot prevents new admissions from starving searches
that already own durable reservations, and avoids repeated pool checkout/ping work.
Canonical mutations retain the existing explicit shared-transaction rule. One-slot
concurrency, committed acquisition, fresh transaction context, cursor fences and
lease release are verified together with the richer query regressions.

## Corpus and measurement interpretation

The frozen corpus contains exactly 2,000,000 physical roots across 100 tenants,
with overlapping item IDs. Each tenant has three rich anchors built through normal
canonical/publication/managed-generation workflows; administrative COPY supplies
19,997 additional plain roots with exact projection/index/visibility proofs. The
manifest records this provenance. Corpus construction is neither ingestion nor
rebuild throughput evidence, and this density does not qualify two million rich
multi-offer roots. Bulk, snapshot and fan-out throughput use separate normal
canonical workflows without concurrent load or HA interference.

The held-slot one-pod run `finish-load-one-pod-7` uses four CPU/1 GiB, eight API
processes and one pool slot each. Every warm 50-QPS phase has zero errors and meets
P95 <400 ms/P99 <800 ms: mixed 156/207 ms; lexical 144/176; filtered 145/171;
offer price sort 148/178; facets 196/265; grouping 234/321; pagination pages
337/545. Achieved rates are 49.59–49.86 QPS. The cold mixed phase fails tail latency
at P95 998 ms/P99 1722 ms despite zero errors. Its assessment explicitly retains
that failure; warm success is not evidence of repeated regional or cold-start
qualification. The earlier one-pod run 5 passed its cold phase, but does not erase
the later variation.

Replica campaigns keep the same per-pod limits and fixed dependencies while
sharing an eight-vCPU Docker VM on a single workstation. API CPU samples saturate
the assigned pod or shared host capacity; PostgreSQL WAL/lock waits also appear.
The 100/250/500-QPS runs fail their latency/error targets. Adding Docker replicas
does not add physical CPU, independent engine capacity or provider zones. Preserve
every raw phase and resource sample, including post-overload recovery phases.
The standalone warm 50-QPS result does not replace those failed system-rate
measurements. The required regional campaign remains unqualified until the actual
resource envelope and independent provider cell can execute its frozen protocol.

The [chosen-customer pilot runbook](CUSTOMER_PILOT.md) specifies the real source,
query adapter, controlled admission, acceptance, rollback and sanitized evidence
needed for the remaining literal customer gate.

## Measured ingestion and independent consumers — 2026-10-05

The larger ingestion diagnostic passed its unchanged, pre-execution thresholds in
[measurement 4](task18-evidence/finish-ingestion-measurements-4.json) and the
[complete result](task18-evidence/finish-ingestion-performance-persistent-4.json).
One four-CPU/1GiB container ran four persistent ordinary consumer processes, each
with one database connection. Initialization completed before input staging and is
reported separately. The complete post-publication pipeline timer includes all
projection, index acknowledgement, refresh and visibility work.

| Measured operation | Actual result | Frozen local gate |
|---|---:|---:|
| Object-backed bulk, 100 rich roots | 33.23 roots/s | >=10 roots/s |
| Managed engine indexing, 100 roots | 28.05 roots/s | >=10 roots/s |
| Complete post-publication convergence | 8.42 roots/s | >=5 roots/s |
| Brand fan-out, 102 exact dependents | 11.53 seconds, zero outstanding | <=60 seconds |
| Initial 1,000-root atomic snapshot | 18.68 seconds | <=100 seconds |
| Same-ID 1,000-root whole replacement | 12.89 seconds | <=100 seconds |

The initial slow measurements remain retained. The repair restricts each index
acknowledgement's progress refresh to its exact root and authoritative placement
partition. Generation topology changes still run their required complete refresh;
canonical locks, leases, RLS and generation/incarnation/version fences remain intact.
The regression proves an unrelated materialization's physical row and hash do not
change when another root is acknowledged. Persistent processes avoid repeated
initialization between ingestion stages without subtracting actual pipeline work.

Independent 1/2/4-process runs subsequently completed without work errors and with
exact rich serving/fan-out convergence. For 100 roots, measured indexing stage times
were 9.00 / 5.59 / 4.02 seconds; projection was 11.00 / 6.18 / 6.14 seconds.
[Raw execution](task18-evidence/finish-independent-worker-scaling-after-index-repair.log)
and [measurements](task18-evidence/finish-independent-worker-scaling-after-index-repair-measurements.json)
retain per-process work and CPU records. These are bounded local consumer measurements,
not proof of independently provisioned regional worker or engine capacity.

The first complete 600-second mixed diagnostic delivered 30,000/30,000 responses
at 49.98 QPS with zero request/semantic errors, but failed tails (P95 493.72 ms,
P99 1163.96 ms). The first 80%-dominant/99-neighbor fairness run completed 30,000
requests at 49.97 QPS; P95 380.34/P99 651.06 ms passed, while one reported gateway
transport failure correctly failed its overall gate. All 99 neighboring tenants
received traffic. Both raw failed results are preserved; short passing warm phases
do not waive these measurements. Their resource samples show variable API CPU
pressure on the shared physical workstation. A later pre-frozen equal-budget
variant records reduced request round trips, a shorter gateway idle lifetime,
explicit transport-error counters and four processes/two pool slots (eight total
connections), with the original latency/error/completion thresholds unchanged.


## Current code measurements — 2026-10-05

The latest independent normal-workflow ingestion measurement,
[run 5](task18-evidence/finish-ingestion-performance-current-5.json), passes every
frozen local gate: object bulk 31.357 roots/s, managed indexing 27.318 roots/s,
complete pipeline 8.444 roots/s, 102-dependent fan-out 11.846 seconds with zero
outstanding work, and initial/replacement 1,000-root snapshots 19.166/14.002 seconds.
Four persistent ordinary consumers share four CPU/1 GiB and four database connections;
startup is recorded separately before input staging. These are logical root rates.

The real [API instance-loss rehearsal](task18-evidence/finish-api-instance-loss.json)
passes 100 rich requests during loss, exact canonical accept/retry receipt recovery
and 20 requests after restart, with no request or semantic errors. The loss phase
was 14.740 seconds; the full rehearsal was 59.589 seconds.

The roundtrip repair combines restricted-policy evaluation with budget acquisition
and calculates the conservative cursor deadline in the generation read. It removes
600 SQL executions from an actual 300-page profile (5,600 to 5,000), while retaining
fresh source authority in every transaction. The CPU measurements varied; no CPU
speedup is inferred from the count reduction.

With four API processes and two pool slots each, unchanged four-CPU/1-GiB budget and
eight total pooled connections, [single-pod v3](task18-evidence/finish-load-one-pod-v3-assessment.json)
passes all six warm operations at 50 QPS with zero errors. P95/P99 in milliseconds:
lexical 153/194, filtered 162/214, price sort 154/195, facets 203/375, grouping
196/293, pagination 273/356; mixed 162/201. Cold mixed fails at 565/856 despite
zero errors. This does not erase earlier cold, system-rate or sustained failures.

Actual OTLP protobuf export now has local wire qualification, including ingress and
DB parentage, receipt correlation, zero-sample error retention, collector failure
isolation and secret/query redaction. The performance endpoint remains unset during
load so collector transport is separately measured. See [operations](OPERATIONS.md)
and [deployment verification](task18-evidence/finish-trace-deployment-render-verification.json).


The subsequent [600-second balanced v3 run](task18-evidence/finish-local-soak-v3-assessment.json)
completed 30,000 responses at 49.976 QPS, zero errors, missed arrivals or transport
faults, but failed P95 576.31 ms/P99 1011.76 ms. Recorded API quota throttling was
only 0.206 seconds across the sampled period; it does not establish the tail cause.
No specific scheduling/thermal subcause is asserted.

The [dominant-tenant v3 run](task18-evidence/finish-fairness-v3-assessment.json)
passes the unchanged local gates: 30,000 responses at 49.992 QPS, P95 387.31 ms/P99
613.77 ms and zero errors, missed arrivals or transport faults. Tenant zero received
24,000 requests and all 99 neighbors shared 6,000 with zero errors. Five operations
exclude pagination to respect the declared dominant source's cursor-storage quota.
This qualifies that exact bounded local fairness workload, without replacing the
regional repetitions, independent failure zones or 24-hour soak.


## Rebuild fixture and controller corrections

The actual 20,000-root rehearsal exposed harness errors before a successful
transition could be claimed. The initial request used weight 20, above the closed
contract's maximum 10, and the API rejected it without publishing revision 2.
The corrected candidate changes the identifier weight from 10 to 9. The complete
failed logs remain alongside subsequent attempts.

The COPY seeder also omitted `canonical_item.projection_revision` while explicitly
storing revision-1 materializations. Rebuild correctly refused that mismatch. The
[owned-fixture correction](task18-evidence/finish-scale-projection-fixture-correction.json)
aligns only 19,997 verified COPY-created rows in tenant `task18-load-12f3e6f560dd-001`;
it preserves metadata, heads, incarnations, materializations and engine documents.
The correction completed 196 ordinary reconciliation jobs. Future seed COPY includes
the allocation floor. Earlier load results and their original provenance remain
retained; administrative fixture construction is never ingestion throughput.

The persistent worker barrier now atomically renames completed JSON into its visible
path. Resume checks use the actual construction status `completed` and the normal
HTTP 200/`duplicate=true` workflow retry response. Fresh/default test paths retain
their original 201/202 assertions. Rebuild/catch-up/validation/rollback loop bounds
are explicitly 512 for 20,000 roots; ordinary default helper bounds remain unchanged.
The existing constructed generation and immutable plan are resumed rather than
recreated. Every attempt retains separate raw traffic, controller and resource logs.


The [v6 50-QPS rebuild stress](task18-evidence/finish-rebuild-under-traffic-v6-assessment.json)
failed request gates: 82,754 recorded responses included 75,940 request errors;
recorded P95/P99 were about 5,004/5,006 ms. It processed 9,500 roots before an engine
PUT exceeded its unchanged five-second deadline. The product persisted the retry;
the harness incorrectly asserted on the returned failure and aborted. The raw
requests, resource samples, controller log and a completed-worker checkpoint are
retained. No incomplete response is counted successful.

Subsequent persistent consumers observe failed attempts explicitly and honor normal
durable retry backoff. They retain bounded error-log tails and count only successful
processing outcomes. The separate uncontended ingestion qualification still requires
zero failed attempts. Client deadlines, offered traffic and acceptance thresholds
remain unchanged. Resumption uses the same durable generation, plan and rebuild cursor.

The continued 20,000-root rebuild reached `rebuilt` with all 20,000 required
roots populated. Attempt v7 then exposed a catch-up proof query that chose a
quadratic materialized join with stale new-generation statistics. The exact
pre-fix query timed out at two seconds; the same requirements and progress rows
completed in 451.422 ms with unique-root lateral lookups. Attempt v8 exposed
that same join in the database completion trigger. Sequential migration `0060`
repairs the trigger while preserving its proof conditions, invoker mode, owner,
privileges and trigger attachment. The API validation/activation and retained
rollback proof queries use the same unique-root lookup.

Attempt v9 completed catch-up, validation and normal activation. Its harness
then incorrectly required identical relevance order while intentionally changing
identifier weight from 10 to 9. Physical compiled-query score evidence is retained
in `finish-rebuild-physical-score-diagnostic.json`; neither changed ordering nor
failed attempts are reported as passing parity. The continuation compares explicit
configured ordering across these two configurations and retains their relevance
results separately. Exact unchanged-profile parity remains covered by the rich
profile regression suites.

The earlier final-head backup/restore rehearsal completed at schema `0060`:
`pg_dump -Fc` and `pg_restore --exit-on-error` reproduced canonical/configuration,
ingestion, recovery and operator admission inventories in an isolated clone.
Restored application credentials acquired and released a durable search-budget
lease; compiled replicated-generation provenance remained valid. The source was
unchanged, only the isolated clone was dropped, and all three owned HA PostgreSQL
volumes were retained. Raw execution and backup checksum are in
`finish-final-head-restore-execution.json` and `finish-final-head-restore.log`.

Focused execution 64 passed 61 tests but failed the final session inventory audit
because it overlapped a separately started qualification controller and its four
workers. This is retained as a failed execution. The combined and final suites
must run after qualification processes stop; their resource audit is unchanged.

The normal rollback of that same generation committed after scanning all 20,000
roots. A real 600-second, 50-QPS workload during its scan completed 30,000 requests
at 49.588 QPS, but recorded 28,034 unexpected errors, P95 5,004.219 ms and
P99 5,006.333 ms: **FAIL**, with all raw responses and resources retained in
`finish-rollback-continuation-traffic*`. No retry, latency threshold or request
budget was relaxed. The fixed workstation does not qualify the frozen deployment
campaign under simultaneous rebuild/rollback work.

After commit, one aggregate visibility stage contained 20,000 asynchronous roots.
The diagnostic's 120-second aggregate wait expired; the durable rollback remained
`rolled_back` and the visibility work remained recoverable. Large-corpus collection
now permits a bounded 2,400-second aggregate stage wait, while the default stays
120 seconds. Worker leases, individual service deadlines, zero-error requirements
and every performance gate are unchanged. Final convergence records its actual
elapsed time and backlog. The long-campaign seed recipe supplies explicitly future
offer/inventory validity; the normal rich test fixture retains its original
one-day default, and expiry is still qualified by dedicated tests.

Final convergence **passed** on that same durable rollback: 20,000 roots scanned,
`rolled_back`, no pending visibility work, zero failed consumer attempts in the
remaining drain. Four normal workers completed the final visibility stage in
612.303 seconds; the entire capture command took 627.167 seconds. Actual serving
query totals were 3 rich roots, 3 grouped-query eligible items, 1 correlated
in-stock offer result and 100 plain bucket roots. The complete descending grouped
cursor returned `shared` and `b` once each. Evidence is
`finish-rebuild-rollback-final-convergence.json` and its execution/log. This closes
the local durable workflow; the failed traffic capacity measurements remain failed.

## Final schema, restore and owned-fixture cleanup — 2026-10-08

Migration `0061` adds nonunique `(placement_bucket, tenant_id, item_id)` indexes on
the partitioned index-progress and index-work tables. Existing generation keys
interposed the generation ID, causing materialization foreign-key checks to scan
unrelated generation entries during cleanup. The actual progress lookup fell from
215 buffers to 7 buffers; observed query times were 3.911 ms and 0.477 ms. These
individual timings have different cache conditions and are not a controlled latency
benchmark. The indexes preserve all rows, foreign keys, RLS and grants. Installation
took 18.197 seconds; before/after plans and the populated migration roundtrip test
are retained.

The actual schema-`0061` canonical backup/restore also passed. It ran `pg_dump -Fc`
and `pg_restore --exit-on-error`, verified canonical/configuration/ingestion/recovery
inventories, admission policy, compiled provenance and an application budget lease,
then dropped only its isolated clone. The source was unchanged and all three owned
HA PostgreSQL volumes remain available. Host execution took 68.325 seconds. The
backup SHA-256 is `bbc601485dcc0237fa3f992bec1dfe351ef3b96fb9d974c6f801ac6a87bf83b3`.
Evidence is `finish-final-head0061-restore-execution.json` and its logs. A subsequent
read-only `pg_restore --list` confirms both new lookup indexes in that actual backup
(`finish-head0061-backup-toc.log`). The populated migration roundtrip in the final
regression also verifies unchanged rows/security, valid nonunique indexes and
retained foreign-key enforcement.

Owned-corpus cleanup completed for exactly 101 manifest-owned tenants with prefix
`task18-load-12f3e6f560dd-`. Exact unrelated tenant inventories and physical index
names/UUIDs were preserved. The original corpus manifest and every raw passing and
failed measurement remain retained (`finish-scale-cleanup.json`). Final regression
and full-suite checks run without qualification controllers or load workers so the
unchanged session inventory audit can detect real resource leaks.

## Final software execution gates — 2026-10-08

The isolated combined 48-suite regression passed: **675 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1621.27 s; total command 1645.665 s**.
The exact final command `docker compose --env-file .env.example --profile test run
--rm tests` passed: **862 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1755.58 s; total command 1792.948 s**. Both final resource audits passed. Ruff
format/check and strict mypy (124 source files) passed; qualification harness checks
also passed separately. These executable software gates close the implementation
regressions, including the `0060`/`0061` populated migration roundtrips, while every
failed local performance measurement above remains a failure. See the final
[release decision](P1_RELEASE_QUALIFICATION.md) for external regional/customer inputs.

## Task 18 release-evidence continuation — 2026-10-09

Reanalysis of the failed 600-second rollback traffic found 1,966 successful
responses, 18,980 client `TimeoutError` records and 9,054 responses with
`LOCAL_LOAD_GATEWAY_CAPACITY_EXCEEDED`. All 31 historical resource samples omitted
the Task 18 controller, which hosts its four persistent consumer processes. The
captured API, gateway, PostgreSQL and OpenSearch CPU means sum to 682.734%, but that
is an incomplete workload envelope. These observations show timeouts and gateway
saturation; they do not establish the precise causal bottleneck. The capacity
verdict remains **FAIL**, and missing historical controller measurements cannot be
reconstructed. See the source hashes and per-operation counts in the
[capacity diagnosis](task18-evidence/finish-continuation-capacity-diagnosis-1.json).

The read-only resource sampler now includes `task18-` controllers automatically
and records CPU throttling, current/maximum memory and memory events for every
selected container under `resource_cgroups`. It retains the existing `api_cgroups`
field for historical consumers. An empty selection returns explicit missing-data
evidence instead of invoking Docker statistics for unrelated containers. Resource
command timeouts are retained as evidence at the unchanged 15-second deadline.
No service deadline, admission policy or performance threshold changed.

Five qualification-only checks passed after the retained failing reproductions
([green execution](task18-evidence/finish-continuation-resource-green-2.json)).
Ruff format/check passed for all 35 qualification files
([static execution](task18-evidence/finish-continuation-resource-static-2.json)).
An actual network-isolated temporary controller with 0.5 CPU and 64 MiB limits
confirmed automatic capture of its limits and cgroup data alongside the real
dependencies. Only that temporary controller was removed; protected running
container names and IDs were unchanged
([live evidence](task18-evidence/finish-continuation-resource-live-1.json)).

Production source, production tests and migrations remain byte-identical to the
285-file frozen image manifest. The earlier 675-test combined regression and
862-test full suite therefore still qualify those unchanged software bytes; they
were not rerun for this read-only qualification-tool correction. The earlier final
hash index remains historical, with separate continuation preservation evidence.
No new regional capacity run or customer pilot is claimed. The local context is
`docker-desktop`; actual managed regional access and the real customer's source
and query adapter paths remain required
([availability check](task18-evidence/finish-continuation-external-inputs-1.json)).
