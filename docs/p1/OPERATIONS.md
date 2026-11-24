# Operating the implemented P1 foundation

## Current use

Architecture review is the active priority and testing is paused as of 2026-10-16. Old project containers have been removed; persistent volumes are retained. See [project status](../STATUS.md) and [local development](LOCAL_DEVELOPMENT.md) before recreating an environment.

The working tree expects schema revision **0071**. The qualification results below describe the 2026-10-08 checkpoint, not all subsequent changes. Treat environment names and execution results in older sections as historical records.

## Task 18 operational checkpoint — 2026-10-08

Final software qualification on 2026-10-08 passed 675 combined and 862 full-suite tests with zero failures/errors and intact resource audits. Production exposure still requires the external regional/customer gates in [release qualification](P1_RELEASE_QUALIFICATION.md).

The code at this checkpoint required schema `0061`. Rebuild the image and migrate before starting
compatible API/workers. PostgreSQL is canonical. Rich reference fan-out runs through
the projection worker; `--profile ingestion` adds the source-scoped object/bulk worker
and persistent object volume. The default pool is five connections per process,
without overflow; `DATABASE_POOL_SIZE` admits 1–10. Account for all replicas, process
counts, surge, workers, migrations and recovery in the database connection budget.

An index acknowledgment now recomputes indexing state only for its exact item in
the authoritative tenant partition. Generation topology changes retain their full
refresh. This avoids rewriting every tenant materialization after every item and
the resulting quadratic work/WAL; canonical, generation and lease fences remain
unchanged. Category reparenting/taxonomy and model-brand changes also validate
current incoming references before commit; see the bounded structural-change
rules in [rich catalog](RICH_CATALOG.md).

Use [rich catalog](RICH_CATALOG.md), [bulk/object imports](BULK_OBJECT_IMPORTS.md),
[full-shape connectors](FULL_SHAPE_CONNECTORS.md), and the [Task 18 qualification
runbook](PERFORMANCE_RESTORE_HA.md) for the new operational paths. Source priority/native policy is registered
before history. `source_search_policy` is operator-managed canary admission. Preserve
all receipts, native floors, generation/configuration/rollback evidence and owned
object bytes in backup. Restore into an isolated fenced environment, verify exact
canonical/configuration/workflow inventory, resume imports and reconstruct missing
engine state through the managed generation lifecycle.

The canonical driver applies a 5.5-second monotonic socket wait deadline in
addition to the server statement timeout and five-second connect timeout. A frozen
server therefore closes the connection on the requesting thread, rolls back the
uncommitted mutation, and returns a retryable 503. The next request receives a new
connection; exact retry remains receipt-idempotent. The ingestion scheduler uses
the same bounded pool and deadline as its canonical client.

Use the privileged `python -m search_platform.infrastructure.search_policy` CLI
with all four `--global-rate`, `--tenant-rate`, `--global-capacity` and
`--tenant-capacity` arguments to freeze shared admission. Database constraints
reject unsafe values; runtime roles cannot update this policy.

Shared search admission in schema 0057 fences token-bucket rate and leased
concurrency across every replica. Preserve operator budget policy in backups.
A killed API retains its conservative reservation until database-clock expiry;
completed requests release it. Review 429/error/tenant usage and pool/CPU pressure
before raising the defaults described in [public search](PUBLIC_SEARCH.md).

Operational `/metrics` is disabled unless a separate >=32-character
`TELEMETRY_TOKEN` is provisioned. A matching bearer returns bounded per-process
status/latency/in-flight/CPU/RSS counters; scrape every process/pod and aggregate
externally. Public tenant credentials cannot read it. Request correlation logs and
OpenTelemetry API spans contain route templates, methods, status and request IDs,
without payloads, query strings or credentials. The bounded SDK exporter described
in [trace export](#trace-export) is enabled only with an explicit collector endpoint.
Actual OTLP protobuf, receipt correlation, sampling/privacy and collector-failure
isolation are qualified locally; the regional operator must verify its own backend.

For opt-in per-query SQL timing, use the [database diagnostics guide](../p2/DATABASE_DIAGNOSTICS_FIXES.md).
Diagnostics default to OFF. Supply `PERFORMANCE_DIAGNOSTICS=true` explicitly to
the API and use an existing API-owned mode-0700 `QUERY_DIAGNOSTIC_DIRECTORY` for
private per-worker JSONL output. Retain protected metrics, raw HTTP samples and
capture-loss counters with each run before interpreting the query tables.

Whole admitted snapshot publication is atomic; legacy batch apply remains historical
and refuses rich scopes. Downgrades refuse durable histories that would be erased.
No migration at or before 0041 is rewritten. Local single-node development services
remain distinct from the frozen regional HA and customer pilot release gates.

The following foundation runbook records the earlier title-only deployment. Its
0038 qualification and failures are historical evidence; use current schema 0061
and the additions above when operating the Task 18 implementation.

This runbook covers the implemented title-only, platform-CAS foundation at schema
`0038`. It is a local development and qualification runbook. The complete P1 release
is **blocked**; see [release qualification](P1_RELEASE_QUALIFICATION.md). The frozen
[P0 handoff](../p0/TASK15_IMPLEMENTATION_HANDOFF.md) defines a larger release boundary.

## Services, startup and verification

Use Docker Engine/Desktop with Compose. PostgreSQL and OpenSearch retain named
volumes. PostgreSQL is canonical truth; OpenSearch can be rebuilt from it. No Redis,
broker or object-storage service is required by this implemented slice. Snapshot
chunks currently live in PostgreSQL; object-storage settings reserve future work.

```sh
cp .env.example .env
docker compose up --build -d --wait
docker compose ps -a
docker compose logs migrate api worker indexer reconciler snapshot-applier
docker compose --profile test run --rm tests
```

The example credentials, OpenSearch admin login, demo TLS and disabled certificate
verification are local-only configuration. A nonlocal deployment needs its own
credential, secret distribution, TLS/network, backup and service-role qualification.
Production readiness must not be inferred from this startup command.

The final qualification run also encountered engine administrative request timeouts
during index creation/deletion. Cluster health was green afterward; that does not
prove the request budget or dependency profile under churn. See the release report's
failed full-suite record. Do not extend deadlines or retry setup to hide that gate.

PostgreSQL starts first. `migrate` waits for PostgreSQL health, serializes runners
with a PostgreSQL advisory lock, and upgrades to `0038`. API and workers wait for
migration success. The API's liveness endpoint is `/health/live`; `/health/ready`
checks PostgreSQL and the exact schema head. It does not check search availability.
Canonical acceptance can stay available during an engine outage; search returns
`503 SEARCH_UNAVAILABLE`. A tenant with no active generation returns an empty result.

| Process | Responsibility | Health interpretation |
|---|---|---|
| `api` | Authenticated ingestion, configuration, status and search | Database/schema readiness; search health is separate |
| `worker` | Canonical outbox to materialization and index intents | Database/loop heartbeat; does not prove an empty backlog |
| `indexer` | Construction, rebuild, catch-up, validation, activation, rollback, index/visibility delivery and cleanup | Database/loop heartbeat; deferred engine work may remain |
| `reconciler` | Discover divergence and schedule existing repair work | Loop health; inspect quarantined work separately |
| `snapshot-applier` | Fenced bounded snapshot diff transactions | Loop health; inspect apply diagnostics separately |

Workers use `search_worker`; the API uses `search_app`. Both are non-superuser and
non-BYPASSRLS. Admin access is reserved for initialization, migrations and explicit
operator actions. The worker can enumerate tenant placement metadata for scheduling;
payload operations use transaction-local tenant RLS. Customers receive HTTP service
credentials, never database or OpenSearch credentials.

The test profile uses **separate** PostgreSQL/OpenSearch services and volumes. Do not
point tests at live/customer data: fixtures deliberately create/delete their own rows
and indexes, and migration tests create/drop isolated scratch databases. Tests include
real subprocess kills and terminate a test API database connection. All four projection
processes and their original deadlines remain enabled.

## Migration and credential procedure

After code changes, rebuild before applying migrations:

```sh
docker compose build
docker compose run --rm migrate
docker compose up -d --wait
docker compose exec postgres psql -U search_admin -d search -c 'SELECT version_num FROM alembic_version;'
```

Stop API/worker instances running incompatible code before an upgrade. Readiness
requires the code's exact schema expectation; merely reaching any Alembic head is
insufficient. Never reset the migration version to bypass a failure.

An empty `0038 → 0037 → 0038` round trip is tested. An empty `0038 → 0028 → 0038`
round trip is also tested for schema drift. These are development-only procedures.
Downgrades refuse to erase durable generation/retirement/cleanup evidence. Refusal
is the expected safe result, not permission to delete evidence to force a downgrade.
Historical migrations and the expected head remain unchanged by release qualification.

For local tenant/source provisioning and a 15-minute token, use the privileged
Compose tool environment:

```sh
docker compose --profile tools run --rm --entrypoint python generations -m search_platform.infrastructure.local_provision example-tenant source
```

Treat the printed token as a credential. No public token-minting endpoint exists.
Every authenticated transaction checks source activity, principal identity and
credential version. An operator revokes a source by setting its registration inactive,
or advances its credential version to invalidate existing tokens. Provisioning refuses
to reactivate an inactive source. Accepted work survives subsequent credential revocation.
Changing `.env` does not rotate an existing database role's stored password.

## Canonical flow and recovery

```text
authenticated mutation / atomic publication / fenced snapshot apply
  → one PostgreSQL transaction: canonical state + receipt + journal + outbox
  → projection lease → canonical dependency check → materialization + index intent
  → generation-bound index lease → external-version document write → index progress
  → refreshed search observation → exact visibility progress
  → public search: PostgreSQL active generation + engine candidates + canonical proof
```

Use receipt `progress_url`, `/v1/canonical/entities/item/{id}`, and
`/v1/canonical/scopes/{scope_id}/checkpoint` to recover concurrency state. Retry an
ambiguous acceptance with the **identical** event and semantic body. A changed body
requires a new identity and explicit source reread/CAS recovery; do not silently rebase.
Delete/recreate preserves revision floors and changes incarnation. Unpublish/delete
immediately excludes stale hits through the request-time canonical/visibility join.

Snapshots stage immutable desired state. Complete verifies the manifest, chunk sequence
and item count before `ready`. Apply separately rechecks authority/scope/mutation fences,
uses durable bounded cursors, and advances the scope epoch at completion. An interrupted
enumeration is never authority to delete absent items. An empty complete snapshot still
uses the normal fenced apply path. Recover a superseded observation by rereading the
checkpoint and enumerating the source into a new snapshot identity.

## Generation operations and provenance

```text
registry publication → activation intent → compilation + serving compatibility
  → immutable plan → constructed identity → owned compiled index
  → rebuild boundary B → catch-up target C → validation observation D
  → activation → active serving / retained predecessor
  → rollback applicability R → canonical convergence → atomic serving swap
  → explicit retained-generation retirement → explicit leased physical cleanup
```

Use the authenticated plan-scoped resources documented in
[construction](COMPILED_INDEX_CONSTRUCTION.md), [rebuild](PLAN_BOUND_GENERATION_REBUILD.md),
[catch-up](PLAN_BOUND_GENERATION_CATCHUP.md), [validation](PLAN_BOUND_GENERATION_VALIDATION.md)
and [activation](PLAN_BOUND_GENERATION_ACTIVATION.md). POST accepts `{}`; optional
idempotency keys equal the plan ID. Read the exact resource until its durable result is
terminal. Status identifies immutable plan/artifact and canonical boundary evidence.
Registry head/activation intent is not a serving pointer.

Only PostgreSQL `search_generation.state='active'` selects serving. The engine uses a
concrete generation name; no alias is created or used. Search pins that resource until
the request ends. Activation retains its predecessor; retention alone does not authorize
rollback. Rollback explicitly names an eligible plan-bound retained UUID and captures R,
converges its canonical data, then atomically swaps serving and records the result.

**Recovery gap:** a plan-bound catch-up has one immutable C and validation one immutable
D per generation. `needs_catchup` or activation invalidation cannot be repaired by
replaying those endpoints: replay recovers the old resource. The repository has no public
new-attempt operation for that generation. Do not use legacy routes or rewrite C/D to
work around this. New construction identities are possible, but repeated abandonment is
not qualified online recovery. This is a release blocker, not a claimed recovery procedure.

`POST /v1/generations/{id}/retirement` requires a retirement UUID header and `{}` and
atomically retires a retained target. An active generation cannot be retired; retired is
terminal. `POST /v1/generations/{id}/cleanup` separately requires a cleanup UUID header
and `{}`. Cleanup requires exact retirement, completed construction/activation, ownership,
no unfinished referencing work and physical incarnation proof. Legacy indexes, manually
created replacements, and retired construction cancellations without that evidence do
not qualify for managed cleanup. There is no arbitrary TTL, force-delete or unretirement.

## Failures and investigation

| Observation | Safe action |
|---|---|
| PostgreSQL/schema unavailable | Restore the dependency; API returns 503, workers retain work; retry identical accepted request identity |
| Engine unavailable/timeout/incomplete or malformed search response | Restore engine availability; search returns 503; inspect persisted retry/error state |
| Worker killed with a live lease | Restart the normal worker and allow database-clock expiry/reclaim; never reset tokens manually |
| `retry_wait` | Inspect dependency/error and due time; work remains durable with capped backoff |
| Rollback `invalidated` | Recover current fences and use a new rollback identity for a still-eligible retained target |
| Snapshot apply `superseded` | Re-enumerate into a new snapshot from a fresh public checkpoint |
| Validation `needs_catchup` / activation `invalidated` | Treat as the recovery gap above; original evidence must remain immutable |
| Cleanup ownership/UUID/alias conflict | Stop destructive actions; investigate external modification; do not substitute a new owner or UUID |
| Cleanup outcome ambiguous after DELETE | Restore dependencies and let the original leased job reconcile actual absence |
| Terminal/quarantined work | Inspect durable error and provenance; there is no general public reset/force-success API |
| Active physical index missing | Search fails closed; investigate and construct a new verified generation from canonical truth; no automatic recreation is claimed |

Read `/v1/snapshot-apply/diagnostics` and
`/v1/generations/{generation_id}/rebuild/diagnostics` only according to the exposed OpenAPI paths and
the source/controller authorization rules. For privileged local diagnostics:

```sh
docker compose exec postgres psql -U search_admin -d search -c "SELECT tenant_id,item_id,state,attempts,next_attempt_at,last_error_code FROM platform.outbox WHERE state <> 'completed';"
docker compose exec postgres psql -U search_admin -d search -c "SELECT tenant_id,generation_id,state,version,epoch,physical_index FROM platform.search_generation ORDER BY tenant_id,created_at;"
docker compose exec postgres psql -U search_admin -d search -c "SELECT tenant_id,generation_id,status,attempts,last_error_code,deletion_observation FROM platform.generation_cleanup;"
docker compose exec postgres psql -U search_admin -d search -c "SELECT tenant_id,item_id,state,attempts,last_error_code FROM platform.reconciliation_work WHERE state='quarantined';"
```

Cleanup holds database and resource locks through deletion/readback, and construction
holds resource locks through creation. Administrative engine replacement outside that
protocol cannot be atomically fenced by PostgreSQL. Restrict external write credentials
and investigate out-of-band changes. Never use wildcard/prefix engine deletion as recovery.

## Shutdown and remaining operational gates

`docker compose down` preserves named volumes. Do not add `--volumes` during ordinary
shutdown or qualification. Worker SIGTERM/SIGINT stops new claims; abrupt termination
leaves durable leases and fenced retryable work.

Local service persistence and subprocess recovery do not prove backup/PITR restore,
regional HA, replica loss, rolling Kubernetes deployment, rate/admission fairness,
two-million-item/100-tenant load, production secret rotation or a customer pilot. Those
remain explicit release gates. No safe production restore procedure, final RPO/RTO or
capacity envelope has been qualified in this repository.

## Task 16 dependency and fixture investigation

[Full-suite stabilization](FULL_SUITE_STABILIZATION.md) separates reproduced fixture
ownership defects from the still-unproven cause of the prior OpenSearch timeouts.
The unchanged 605-test baseline and isolated five previously failed cases have passed;
this alone does not close the dependency blocker.

For a slow full run, inspect the runtime as well as service health. Record Docker
`NFd`/`NGoroutines`, VM available memory/free swap and I/O pressure, PostgreSQL
sessions/locks, OpenSearch JVM/descriptor/thread-pool state and concrete index creation
intervals. A green health check is not proof that index creation meets its request
budget. This investigation observed around 97,000 idle Docker API connections and
almost exhausted VM swap; it has not established which client produces that buildup
or that it caused the original five-second deadline failures.

Retain exact failed construction `status`, `attempts` and `last_error_code` before
fixture teardown. Fixture cleanup now continues sibling index deletion, reports errors
with each concrete name, verifies absence, closes clients/pools, and owns crash-test
children through kill/join/close. Dependency unavailability still fails the test gate;
cleanup errors are not suppressed or retried broadly. Do not remove pre-existing
indexes, tenant rows, scratch databases or named volumes to manufacture a clean gate.

Task 16's final corrected full gate passed 616 tests (two warnings, exit 0,
1125.52 seconds), followed by an expanded 180-test confirmation (two warnings, exit 0,
287.37 seconds). Both session-end resource audits passed; post-run inventories retained
existing generation/index identities and no other client sessions or advisory/waiting
locks. Static verification passed. **Task 16 remains BLOCKED:** the original transport
instability was not reproduced and its cause remains unestablished. The unchanged
605-test original image also passed before these fixes. Blocker 4 and P1 release
qualification remain open; see the linked investigation for exact commands, ownership
corrections, resource measurements and limitations.


## Task 16B Docker Desktop preflight — 2026-10-03

The earlier generic "idle API connections" count is now classified as connected
UNIX stream pairs: Docker Desktop 4.36.0 lifecycle PID 229 → dockerd PID 291 at
`/var/run/docker.sock`. A recurring `HEAD /_ping` path adds about one retained
connection per second independently of running repository services. Test OpenSearch
was later killed by a global VM OOM, with swap almost entirely consumed.

Use the [read-only diagnostic and exact invocation](DOCKER_TRANSPORT_QUALIFICATION.md)
to capture process/socket ownership, VM memory and swap before qualification and
after cooldown. It requires both VM PID/network namespaces and permission to inspect
FDs, reports measurements without inventing a numeric release threshold, and performs
no cleanup. Retain `docker inspect` OOM/health state and kernel OOM events. A helper
container's ordinary network namespace does not expose the VM socket population.

**No supported mitigation has been qualified.** A restart alone does not close the
blocker. Establish bounded sockets/memory under a verified platform correction,
healthy OpenSearch and owned-resource baselines, then collect engine CRUD timings
and two complete runs without an unexplained intervening reset. Preserve existing
indexes, tenants, scratch databases and volumes. The original stall signature is
still causally unresolved; Task 16 remains BLOCKED.


## Task 16C upgrade qualification — 2026-10-03

**BLOCKED before installation.** The user authorized upgrading Docker Desktop and
confirmed that the agent should perform the installation. The actual host requires
administrator authentication (`sudo -n true`: password required). The official current
release package requests return HTTP 403 with an explicit country restriction; the
existing configured local proxy is unavailable. No package was downloaded/verified
locally, no upgrade was installed and Docker Desktop was not restarted.

The final 4.36.0 baseline records 136,956 retained engine socket pairs, lifecycle/daemon
FDs 137,048/137,049, combined RSS about 4.97 GiB and only 956 KiB free VM swap.
The current official release candidate is 4.93.0/build 240920; it remains uninstalled
and unqualified. New idle/service/CRUD observations, focused/generation qualification
and both full-suite runs await the actual upgrade. Static verification passed.

The [installation handoff and qualification sequence](task16c-evidence/INSTALLATION_HANDOFF.md)
retains exact baseline/version/access evidence and the official installation sources.
The revised completion gate permits qualification of a corrected, supported, bounded
environment with two green full runs on the same runtime even if the exact historical
request remains forensically unresolved. That gate is not yet satisfied. Existing
Task 16/16B measurements and original document contents are preserved; application
guarantees, deadlines and concurrency remain unchanged. Task 17 was not started.


## Full-suite attempt after closing host apps — 2026-10-03

At the user's direction, stopped eight other user application/background processes
and reran the unchanged full Compose test command without restarting Docker Desktop.
Host available RAM rose to about 18 GiB, but the Docker VM retained its roughly 8 GiB
allocation and approximately 5 GiB of daemon/lifecycle RSS. OpenSearch became healthy,
then a new global VM OOM killed its Java process. All 616 tests errored at session
setup before application assertions; zero passed/failed/skipped, two warnings, exit 1,
176.69 seconds pytest time and 594.89 seconds total command time. Formatting, lint
and strict typing passed. The session inventory's engine request failed after the kill.

Classified retained engine sockets increased 140,721 → 141,180. PostgreSQL retains
33 generations/60 tenants with no other client sessions or advisory/waiting locks.
The [reduced-contention evidence](reduced-contention-evidence/README.md) retains full
logs, new OOM/kernel evidence, resource samples and exact commands. Closing host apps
was insufficient for this VM allocation; no RAM/deadline/concurrency change or runtime
reset was applied. Task 16 remains BLOCKED and overall P1 release qualification is
not claimed.


## Expanded Docker resources and repeated full runs — 2026-10-03

At the user's direction, allocated all eight logical CPUs, 24 GiB RAM and 4 GiB
swap to Docker. Backed up the original host settings and restarted Desktop once
to activate them; persistent volumes were preserved. Docker reports 23.47 GiB
usable RAM. Desktop remains 4.36.0/build 175267, not an upgraded supported runtime.
The restart also cleared the accumulated socket population, so resource expansion
and runtime reset are confounded.

The unchanged full Compose command passed twice on the same runtime with **no
restart/reset between runs**: each had 616 passed, 0 failed/errors/skipped,
2 warnings, exit 0. Pytest times were 956.21 s and 925.19 s (total command times
988.30 s and 960.60 s). Both existing session teardown audits passed. Baseline and
post-run resource identities match: 33 generations, 60 tenants, 25 test-prefixed
index names/UUIDs and six PostgreSQL databases; no unexpected database clients,
advisory/waiting locks or surviving workers. OpenSearch remains healthy.

Minimum sampled VM available RAM was 20.46 GiB, with zero swap use. Nevertheless,
retained engine pairs grew 14 → 1,200 → 2,206 across activation and the two runs.
A further 300.206-second idle observation added 300 pairs (2,282 → 2,582;
0.9993 pairs/s). The old leak remains unbounded. Five transport cycles had no
errors; their maximum request time was 0.314 s under the unchanged five-second
budget. Whole-repository Ruff and strict mypy passed, and inherited work was
preserved. No application deadlines, retries, concurrency or assertions changed.

The [expanded-resource evidence](expanded-resource-evidence/README.md) retains
both full logs, socket ownership, periodic memory/FD samples, exact runtime
versions, transport timings and final inventories. Increased resources support
current development testing; they do not close the supported environment gate.
The allocation remains in effect. Task 16 remains **BLOCKED**; no overall P1
release qualification or Task 17 work is claimed.


## Task 16C supported environment qualification completed — 2026-10-03

**Task 16 COMPLETE.** This entry supersedes the earlier historical BLOCKED statuses
for the full-suite/dependency environment gate. It does not qualify the overall P1
release or begin Task 17. The [Task 16C qualification report](task16c-vpn-upgrade-evidence/QUALIFICATION_REPORT.md)
retains exact results, resource boundaries, causality limits and all raw evidence.

Docker Desktop 4.36.0/build 175267 remains the proven broken baseline: approximately
one retained engine pair per second, more than 136,000 accumulated pairs, about
4.97 GiB daemon/lifecycle RSS, exhausted VM swap and confirmed global OOM kills of
OpenSearch. More RAM allowed green runs but did not remove that leak.

The official, checksum-verified Docker Desktop **4.93.0/build 240920** upgrade is
installed on Ubuntu 24.04: Engine 29.8.1, Compose 5.5.1, kernel 7.0.14-linuxkit,
containerd 2.3.5, runc 1.5.1 and docker-init 0.19.0. The user's resource allocation
of eight CPUs, 24 GiB RAM and 4 GiB swap is preserved. Persistent volumes/data were
backed up and retained. The existing VPN profile was used only for the official
download and is now stopped, without global proxy/TUN changes.

The old lifecycle-server is absent. The actual engine path is now
`/var/run/docker.raw.sock`, primarily dockerd PID 244 ↔ initd PID 134. The old-path
probe was repeated and an all-process audit additionally covers the new path; it
is not sufficient to infer a fix from zero old-path sockets. Initial idle pairs
were 21 → 20 over 60.062 seconds with endpoint reuse/disappearance/replacement;
service-only pairs stayed 25 → 25 over 150.347 seconds. Uninterrupted qualification
recorded 18–28 pairs over
2766.608 seconds, minimum 20.285 GiB
VM available memory and zero VM swap use. No fresh HTTP-method trace establishes
whether `HEAD /_ping` remains; no official exact-bug-fix claim is made.

The historical five tests passed (20.38 s); all 272 generation tests passed
(644.55 s), and 11 lifecycle regressions passed (7.16 s). Each passed with zero
failures/errors/skips, two warnings and exit 0. Both unchanged full commands passed
with **616 passed, 0 failed/errors/skipped, 2 warnings, exit 0**: pytest
857.73 s and 872.38 s
(total command 883.04 s and 897.51 s).
The same VM boot ID and daemon/supervisor/OpenSearch process start identities
persisted; **no restart/reset/manual socket clearing occurred between runs**.
The final 300.001-second idle observation remained bounded,
where the old defect would add about 300 connections.

| Boundary | Engine pairs | dockerd FDs | initd FDs | dockerd RSS MiB | initd RSS MiB | VM available GiB | VM swap used KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before Run 1 | 25 | 79 | 175 | 130.65 | 192.99 | 20.752 | 0 |
| After Run 1 / before Run 2 | 25 | 79 | 175 | 132.05 | 193.03 | 20.803 | 0 |
| After Run 2 | 25 | 79 | 177 | 131.22 | 193.16 | 20.666 | 0 |
| After final idle | 25 | 79 | 175 | 132.14 | 193.17 | 20.737 | 0 |

Two five-cycle transport probes recorded 60 requests with
zero errors/timeouts under the unchanged five-second budget. All owned diagnostic
indexes were removed. Persistent identities remained exactly 33 generations,
60 tenants, 25 inherited test index names/UUIDs and six PostgreSQL databases;
PostgreSQL retained no other clients/advisory/waiting locks, session teardown audits
passed and OpenSearch remained healthy without an OOM kill.

The initial generation batch is explicitly retained as failed (271 passed, one
failed, pytest 2347.70 s). An independently recorded 1704-second host suspend
interrupted a 1704.522-second create request and produced a matching telemetry gap.
The single test subsequently passed (7.38 s), then the entire batch and both full
runs passed with a temporary sleep/idle/lid inhibitor. No test contract or persistent
power setting changed. Docker/dependencies were not restarted for this recovery.

The exact historical delayed PUT/DELETE request remains forensically unresolved.
The proven old platform leak/resource exhaustion/OOM and supported replacement's
bounded repeated qualification satisfy the revised Task 16C gate. The supported
project qualification environment is Docker Desktop 4.93.0/build 240920 with this
allocation; later supported releases must pass the same gate. Version 4.36.0 and
periodic restart workarounds do not qualify.

Whole-repository Ruff formatting/lint and strict configured mypy passed (286 files,
95 source files), as did the full-command preflight. Final `git diff --check` and
preservation evidence accompany the report. All 629 inherited files remain intact:
625 byte-identical and these four documents append-only with original prefixes
preserved. No application, tests, migration, Compose, timeout, concurrency, retries
or assertions changed; no reset/stash/revert/destructive clean/stage/commit occurred.

Use the all-engine-path audit retained in this evidence directory for this runtime;
the historical helper's lifecycle-server/old-path scope alone cannot assess it.
Capture boot/process-start identities, daemon and initd FD/RSS, VM memory/swap,
OpenSearch health and dependency inventories before and after qualification.
Keep the host awake with a temporary sleep inhibitor during timing-sensitive runs;
release it when finished. Do not change application deadlines to mask host suspend.
The upgraded persistent settings and private pre-upgrade backup are retained; the
temporary local VPN proxy is closed. No factory reset or volume deletion is needed.


## Task 17 recovery and explicit abandonment — 2026-10-03

Use the [durable recovery runbook](DURABLE_GENERATION_RECOVERY_AND_ABANDONMENT.md)
for the exact closed request schemas, predecessor UUIDs and failure semantics.
After canonical mutation makes validation stale, create a catch-up successor with
its current predecessor, wait for convergence, then create a validation naming
that exact catch-up. Request activation only with the current passed validation;
an invalidated activation requires its own successor UUID and new validation.
Exact UUID retries return the original resource. Read historical attempts by UUID.
Keep the existing active generation serving throughout this workflow.

For an explicit decision to stop a never-served plan-bound generation, POST its
`/v1/generations/{generation_id}/abandonment` resource with a fresh UUID and one of
`operator_stopped`, `plan_inapplicable`, `intent_superseded`, `provenance_invalid`.
Unexpired authoritative workers and pending activation/rollback prevent this
operation. Allow ordinary lease expiry/takeover; do not clear leases manually to
force abandonment. Active/retained generations use existing rollback/retirement.

Once abandonment commits, request the existing `/cleanup` resource with `{}` and
its required cleanup UUID in `Idempotency-Key`. Task 15 ownership/engine UUID,
replacement-index, serving-fence and crash-reconciliation checks remain mandatory.
An interrupted managed construction intent can be reclaimed, including a lost
creation acknowledgment. No allocation intent means no managed physical allocation
is proven; it does not authorize manual index deletion. Evidence remains after
cleanup. There is no automatic age-based abandonment or retention policy.

Migration 0039 refuses downgrade when plan-bound attempt/activation or abandonment
evidence exists. Preserve the evidence and use a forward migration; do not delete
control-plane history to force a downgrade.

## Task 18 capability-parity operating boundary — 2026-10-03

Task 18 remains **BLOCKED**. Use the
[capability matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) and
[run evidence](task18-evidence/README.md) before advertising catalog/search profiles.
The API currently supports item/title platform-CAS mutations, bounded item publication,
PostgreSQL snapshot staging/fenced apply and a fixed 20-candidate title search window.
Unsupported search parameters now reject; an accepted lexical registry artifact
with filters/facets/sorts/cursor policy does not prove those features are served.

Keep source-owned canonical reads restricted. The current serving join applies
source RLS and cannot qualify tenant-wide search through a different source credential.
Do not widen canonical policies or expose worker credentials as a workaround.

The existing analyzer's ZWNJ rule does not implement its declared space replacement.
A probe of correctly escaped rules establishes the encoding fix, but changing existing
mapping/settings expectations in place would invalidate historical index ownership
verification. Preserve compiler/artifact/generation evidence and deliver a versioned
forward evolution with retained-generation verification and migration qualification.
Do not alter old migrations or manually edit/delete historical artifacts to make
this qualification pass.

Snapshot completion uses bounded server-side streaming and unchanged manifest bytes.
Interrupted staging resumes through GET status and exact chunk retries; completion
is atomic. READY apply remains a separate bounded, scope-fenced workflow. Created/
recreated items must be published before search eligibility. Normal writes never
force refresh; Task 18 refreshes are test convergence actions, not an API guarantee.
No new migration is installed; runtime schema remains `0039`.


## Task 18 continuation — analyzer and serving authority

This amendment supersedes the preceding Task 18 descriptions of the two executable
failures and schema head. Schema head is now `0040`. Existing generations retain
analyzer 1.0, original artifacts/fingerprints and historical evidence. New generations
and new compilations default to 1.1; use a managed plan, construction, rebuild B,
catch-up C, validation D and activation to change serving semantics. Never modify
an owned index's analyzer in place. Explicit compiler 1.0 remains a compatibility
choice; old compilation retries retain their durable version. Rollback uses the
target's analyzer. Downgrade refuses new-version provenance; reconcile retention
explicitly rather than deleting audit history to force a downgrade.

Tenant-wide search uses a private bounded serving-proof function. PUBLIC and worker
execution are denied, canonical source RLS remains forced, and canonical reads remain
source-owned. Do not grant broader canonical SELECT or substitute engine title/proof
for current canonical truth. Resource pinning includes the canonical verification
phase, so concurrent serving changes cannot redirect an in-flight request.

The [Task 18 matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) still blocks overall
parity for required configured search, richer catalog, native ordering, bulk/object
imports and full-shape connectors. Existing snapshot staging/apply remains bounded
PostgreSQL staging; it is not an object import or whole-catalog atomic serving switch.

## Task 18 compiled profile operation — 2026-10-04

Schema head is `0041`. Use `POST /v1/search` only after the ordinary managed
construction, B/C/D and activation workflow. Its profile is the active generation's
verified immutable artifact. Publishing a new registry revision is not serving
activation. The fixed GET route remains available with its established title window.
See [public search](PUBLIC_SEARCH.md) for the closed request and exact admission limits.

Treat `SEARCH_ADMISSION_LIMIT` as a rejected exact query; do not convert it to a
successful truncated list. `SEARCH_CURSOR_LIMIT` means the source has 16 live
sessions. Sessions expire after 120 seconds, and a new source-owned session deletes
that source's expired rows. No current-canonical check is bypassed on replay.
`SEARCH_CURSOR_STALE` requires a fresh initial query; an expired cursor returns 410.
Malformed/mismatched or foreign cursor reuse returns 400. Required engine failures
return 503. Only owned PITs are closed; process death is bounded by engine PIT expiry.
Normal API calls do not force index refresh.

Migration 0041 adds only bounded ephemeral result sessions with forced tenant/source
RLS. Worker/PUBLIC table access is revoked. Existing canonical and audit grants stay
unchanged. Downgrade waits for all live sessions to expire, then removes only ephemeral
state. It preserves generation/analyzer/compiler and historical lifecycle evidence.
Never delete historical evidence to force an older migration downgrade.

Task 18 remains **BLOCKED** for richer catalog/offer/group semantics, reference fan-out,
native ordering, atomic snapshot replacement, bulk/object imports, full-shape
connectors and broader parity. The existing PostgreSQL snapshot apply remains the
same batch-wise authoritative path. These features must still use the shared canonical
journal/outbox and generation lifecycle; no competing ingestion authority was added.

`API_ROLE` defaults to `all` for local combined operation. Regional deployments use
`search`, `ingestion` or `control` to expose independently bounded HTTP surfaces
from the same Core image. Search exposes retrieval; Ingestion exposes canonical,
catalog, bulk/object, snapshot and publication paths; Control exposes configuration
and generation lifecycle paths. Other surfaces and combined OpenAPI/docs return
404. All allowed public operations retain normal authentication and authorization.
Operational health and protected metrics remain available. Ingestion startup requires
no engine credential/client. The regional candidate supplies separate Deployments,
Services, PDBs, secret references and ingress identities for these roles.

The scale campaign exposed tenant-item proof lookups scanning source-oriented index
ranges. Migration 0058 adds a nonunique tenant/item index to the partitioned canonical
root table; it changes no authority, RLS, incarnation or uniqueness constraints.
Migration 0059 adds a private SECURITY INVOKER function for search transaction context
and current source verification in one round trip. It sets only transaction-local GUCs
and retains forced RLS; PUBLIC and worker execution are denied. Search still checks
current credentials, generation/provenance, canonical candidates and dependency fences
on every request. Other canonical mutation paths retain their existing context setup.
The empty migration round trip and populated historical upgrade are qualified together.

Each admitted API search now retains one bounded pooled connection through its
admission, canonical/PIT/cursor work and release. Admission still commits before
engine I/O; presentation/cursor storage and release use separate source-fenced
transactions. Holding the pool slot prevents new admissions from starving searches
that already own durable reservations, and avoids repeated pool checkout/ping work.
Canonical mutations retain the existing explicit shared-transaction rule. One-slot
concurrency, committed acquisition, fresh transaction context, cursor fences and
lease release are verified together with the richer query regressions.

## Trace export

Set `TELEMETRY_ENDPOINT` to the operator-approved collector's complete HTTP(S)
`/v1/traces` URL. Production uses verified TLS on the private collector endpoint;
embedded URL credentials, query parameters and fragments reject at startup.
`TELEMETRY_EXPORT_TOKEN` is an optional separate bearer secret of at least 32
characters. `TELEMETRY_SAMPLE_RATIO` defaults to 0.1 and admits 0–1. Without an
endpoint the exporter and its thread are absent. Protected metrics use their own
`TELEMETRY_TOKEN`, independent of export authentication and tenant credentials.

The OpenTelemetry SDK exports OTLP protobuf over HTTP with at most 512 queued
spans, batches of 64, a one-second batch interval and a two-second export deadline.
Normal trace IDs are sampled consistently after completion; error/security spans
and generation activation/rollback transitions are retained regardless of normal
sampling. The queue and exporter cannot become canonical scheduling authority.
Shutdown flushes the bounded queue; collector failure does not reject an accepted
mutation or alter worker fences. Collector error-body logging is redacted.

HTTP spans contain method, route template, status and generated request ID; a valid
W3C `traceparent` links approved ingress traces. Database child spans expose only
PostgreSQL and a closed operation-name enum, never SQL or parameters. Projection,
index, visibility, bulk and generation transition spans expose bounded diagnostic
identities and revisions. Canonical acceptance and asynchronous projection share
`workflow.receipt_id`, enabling receipt/event correlation through durable work.
The collector must restrict access to these tenant/source/entity diagnostics.
Raw queries, entity payloads, credentials and exception messages do not enter spans.

Pass explicit approved private `--trace-cidr` values to the deployment renderer
when enabling collection; its optional collector egress policy permits TCP 4318.
Supply the endpoint/export secret to each appropriate role's existing Secret.
Verify actual collected spans, receipt correlation and error retention before
claiming collection in the managed provider's backend. The collector itself and
its retention/access policy belong to the regional operator. The
[SDK exporter setup](https://opentelemetry.io/docs/languages/python/exporters/)
defines the underlying OTLP transport.


## Task 18 schema revision map

The current head is `0061`. Revisions `0001`–`0041` retain their original bytes.
New revisions are sequential; upgrade through the serialized migration role and
retain canonical/configuration/workflow history. Populated downgrade refusal is a
safety outcome, not permission to delete history.

| Revisions | Purpose |
|---|---|
| 0042 | Atomic admitted-scope snapshot publication |
| 0043–0044 | Typed rich catalog, references/fan-out and projection origins |
| 0045–0048 | Bulk/object operations and atomic/import/scope/worker fences |
| 0049–0052 | Native item/catalog ordering, source teardown and registration |
| 0053–0056 | Restricted source traffic, payload proofs, multiple source scopes and offer fulfillment |
| 0057 | Database-fenced shared search budgets and bounded leases |
| 0058 | Nonunique tenant/item lookup index for candidate verification |
| 0059 | Private invoker function for fresh authenticated transaction context |
| 0060 | Unique-root progress lookup in the catch-up completion guard; preserves proof, privileges and retained history |
| 0061 | Nonunique exact materialization-reference lookup indexes across generations; all foreign keys and security preserved |

The [qualification report](P1_RELEASE_QUALIFICATION.md) records executed tests and
restore evidence. The [rich catalog](RICH_CATALOG.md),
[bulk/object import](BULK_OBJECT_IMPORTS.md) and
[connector](FULL_SHAPE_CONNECTORS.md) guides specify the public lifecycle contracts.
