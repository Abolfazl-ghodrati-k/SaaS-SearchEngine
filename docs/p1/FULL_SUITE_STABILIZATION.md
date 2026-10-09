# P1 Task 16 — dependency and fixture stabilization

Investigation dates: 2026-10-02–03 (Asia/Tehran; captured timestamps are UTC). Status: **BLOCKED**. Other P1 release blockers
remain outside this task. The original qualification and its evidence are retained.

## Original failures and provenance

The prior complete qualification collected 605 tests: 600 passed, five failed,
one teardown error, zero skips, two warnings, exit 1, 1455.01 seconds. Exact tracebacks
are retained in [the original log](release-evidence/full-suite-latest.log).

- `test_generation_rollback.py::test_rollback_is_durable_idempotent_and_canonically_caught_up`:
  initial compiled index construction returned false; the job error was removed by fixture
  cleanup without being captured. This was before the rollback assertions.
- `test_generation_rollback.py::test_physical_index_identity_and_structure_fail_closed[settings-GENERATION_SETTINGS_MISMATCH]`:
  OpenSearch transport `ReadTimeout` during prerequisite legacy index creation.
- `test_plan_generation_validation.py::test_post_c_authority_and_topology_changes_are_invalidated[authority_generation]`:
  initial compiled construction returned false before the validation assertions;
  persisted per-job error was not retained.
- `test_search.py::test_malformed_engine_response_never_becomes_empty_success[missing_hits]`:
  prerequisite index PUT timed out. Its concrete index was created later and left empty.
- The same search test with `[invalid_hits]`: prerequisite PUT timed out and subsequent
  fixture DELETE also raised `ReadTimeout` at teardown.

The earlier 604-pass/one-failure run failed a synthetic search-response shape in
`test_serving_baseline.py::test_contract_matches_real_mapping_and_query_builder`.
The preceding qualification corrected that assertion fixture; it is not a dependency
failure and was not changed by Task 16.

Engine logs for `sp-title-v1-81aa347a05ad45439131afd4664a3172` show creation beginning
at 16:26:20.758 UTC and index initialization resuming at 16:26:28.454 UTC: 7.696 seconds
against the unchanged five-second HTTP budget. Its recorded UUID is
`N0ZBWlSoR2GgacvVbRL7XA`; prior qualification removed that exact owned empty fixture
and verified absence. No wildcard deletion is used here.

## Confirmed ownership defects and corrections

1. Base acceptance fixture registered no cleanup until after provisioning and yield.
   Interrupted provisioning could leave committed tenant/source rows. SQL cleanup failure
   also bypassed runtime/admin engine disposal. Cleanup is now registered on acquisition
   in an `ExitStack`, before provisioning, and pool disposal runs even when SQL cleanup fails.
2. Indexing fixture called readiness before establishing cleanup, and deletion failures
   stopped sibling cleanup and client closure. Cleanup now encloses readiness/yield,
   attempts deletion of every owned generation, verifies acknowledged deletion/absence,
   reports every failure with its concrete name, and always closes the HTTP client.
   Once identities are read, SQL cleanup failure no longer bypasses index cleanup.
3. Alembic runner returned connections to an undisposed engine pool. Repeated in-process
   migration runs retained idle sessions until object collection. `migrations/env.py` now
   disposes its engine on success/failure; advisory locking and historical migrations
   remain unchanged.
4. Three older multiprocessing crash tests did not own child handles on exceptional
   parent exit. They now reuse Task 13's existing all-child kill/join/close context,
   preserving all exit-code assertions and deadlines. The four-worker projection test,
   cached spawn imports, and its 20-second per-child deadline are unchanged.
5. Connector SQLite contexts committed/rolled back without closing their connections.
   With GC disabled, 100 real reads increased descriptors from 4 to 105; GC returned
   them to 4. The connection context now commits/rolls back and explicitly closes in
   `finally`. Both successful and interrupted-transaction regressions fail against the
   original image and pass with the correction. Connector worker fixture disposal also
   now runs if its SQL cleanup fails.

6. Reconciliation fixture cleanup removed every repair-linked outbox row through
   its admin connection, including rows owned by other fixtures. Cleanup is now
   tenant-scoped, with a real two-tenant regression proving foreign work survives.

These are demonstrated lifecycle defects. They are **not** asserted to be the cause
of the prior OpenSearch stalls. In particular, connector tests occur after the failed
rollback/validation cases and cannot cause those earlier failures in standard order.

## Container and dependency evidence

The observed Docker Desktop VM has eight CPUs and about 7.65 GiB available to
containers. Neither test dependency has a CPU quota, memory limit, or PID limit;
shared memory is 64 MiB. OpenSearch retains its 512 MiB JVM heap, memory lock and
65,536-descriptor limit. No resource settings, concurrency or deadlines were changed.

At investigation entry the Docker daemon held approximately 97,000 descriptors and
idle HTTP goroutines; its internal lifecycle API proxy held a matching socket count.
Their measured resident memory totaled about 4 GiB, with roughly 666 MiB additionally
swapped. VM swap was almost full. OpenSearch itself used about 1,100 descriptors out
of 65,536, no old-generation GC collections or thread-pool rejections were observed,
and PostgreSQL had no surviving test application sessions at the initial sample.

The daemon goroutine profile identifies idle `net/http.(*conn).serve` socket reads,
not blocked fixture calls. Thirty ordinary API pings and thirty `Connection: close`
pings did not reproduce socket growth. Thus the accumulating internal proxy sockets
are confirmed, but their creating client/path and causal link to the original stalls
are not established. Baseline telemetry records real VM I/O pressure, including a
31.44% ten-second observation, without a concurrent OpenSearch timeout reproduction.
Do not infer causation or increase the five-second budget from those facts alone.

The corrected full run retained the same 25 concrete test index names/UUIDs and
33 logical generation records. Post-run PostgreSQL inventory contained no other
client sessions, advisory locks or waiting locks; existing Task 8/13 scratch databases
were retained. Both dependencies stayed healthy without restarts or OOM kills.
Actual cgroup limits were `max` for memory/PIDs and `max 100000` for CPU quotas.

Its 86 runtime samples recorded daemon descriptor growth from 108,839 to 109,894,
OpenSearch descriptor peak 1,124/65,536, queue peak one, zero rejections and zero old-GC
collections. A separate whole-repository static check overlapped the early full run;
the sampled peaks of 79.68% I/O pressure and 41.11% memory pressure occurred during
that overlap. Those peaks cannot be attributed to the test suite alone. Probe maximum
was 3.148 seconds, with no observed transport errors. The confirmation batch runs
without that concurrent static job. No runtime socket producer was identified.

## Reproduction and regression matrix

The unchanged original image ran the required full Compose command and passed:
**605 passed, zero failures/errors/skips, two warnings, exit 0, 1064.36 seconds**.
The before/after inventories retained exactly the same 33 logical generations and
37 total indexes (including system indexes); no baseline test resource was added.
This establishes that the original failure is intermittent; it does not resolve it.

Ten real lifecycle regressions initially passed in 10.84 seconds. The final expanded
set, including the corrected tenant-isolation regression and session resource audit,
passed **11 tests**, two warnings, exit 0, in 9.59 seconds. Two Alembic
configuration warnings from the initial ten-case run were removed by using the repository's
existing `path_separator=os` test convention; no warning filter was added.

The exact historical failures passed in isolation: **5 passed**, two warnings,
exit 0, 21.26 seconds. Their related files passed **42 tests**, two warnings,
exit 0, 130.40 seconds. All generation test files plus compiled index construction
passed **272 tests**, two warnings, exit 0, 680.78 seconds. These runs retained
all original worker/process counts and deadlines.

The initial broad batch reported 150 passed and one failure in the newly added
reconciliation ownership regression (two warnings, exit 1, 193.55 seconds). Its setup
reopened ordinary acceptance work rather than creating a repair-linked outbox row;
the test now simulates absent scheduling work before any worker claims it and
explicitly asserts both repair rows exist before cleanup. An intermediate setup
check rejected deletion of completed work referenced by projection history (10 passed,
one new-regression failure, two warnings, 9.19 seconds); those foreign keys were
preserved, and the final setup removes only its own unclaimed pending work. The ownership assertion was preserved. Session-end resource
audit was clean even after that assertion failure. The corrected broad batch passed
**151 tests**, zero failures/errors/skips, two warnings, exit 0, in 166.70 seconds.
The corrected required full command then passed **616 tests**, zero failures/errors/skips,
two warnings, exit 0, in **1125.52 seconds**. The session-end ownership audit passed.
The expanded post-full confirmation passed **180 tests**, zero failures/errors/skips,
two warnings, exit 0, in **287.37 seconds**, with another clean session resource audit.
It includes all new lifecycle regressions, Task 13 projection/process tests, killed-worker
release probes, migration roundtrips and all five historical failing cases. Services,
image, worker counts, deadlines and test assertions were retained.

## Recorded commands

Exact focused commands, counts, timings and log names are stored in
[the reproduction matrix](task16-evidence/reproduction-matrix.json). The required full
command is `docker compose --env-file .env.example --profile test run --rm tests`.
The original image SHA is
`7ede58e66b475073cb86677295844504a6cda9cec91dc848819bc71c15bc7d28`;
the corrected qualification image SHA is
`693a89cd44744162e110ce5eeffc6f4895a5184fbc6f9b422f0be151b8688d5b`.
Image provenance and the 605-to-616 test manifest retain all original test identities.

## Assumptions and remaining limits

Tests use the isolated Compose test services and preserve their named volumes and
pre-existing data. The process inventory assumes the isolated PID namespace provided
by the Compose test container. Child cleanup must precede fixture row deletion. Engines and
HTTP/SQLite resources must be released even if cleanup reports errors.

An unavailable dependency can prevent deletion; such errors remain qualification
failures and carry concrete resource identities. There are no blanket cleanup retries,
error suppression, test skips, serialization, or relaxed assertions. The initial
construction assertion now retains `status`, `attempts` and `last_error_code` so a
future failure can be diagnosed before teardown removes the owned rows. The adapter
also logs failed transport method, concrete resource, exception type and elapsed time
without logging credentials, payloads or document identifiers. Its exception contract
and deadline remain unchanged.


## Session boundary resource gate

The full dependency profile now takes a session inventory and checks it again after
all fixtures have torn down, while pytest is still alive and before Docker removes
its container. It rejects added/removed test indexes (including UUID changes), tenant
and generation identities, scratch databases, new PostgreSQL sessions and surviving
worker subprocesses. Python's shared spawn resource tracker is recognized separately:
it owns the parent's tracker pipe and exits on EOF, and does not run worker code or
hold database/index resources. Pure unit invocations without dependency settings do
not run the external inventory; the mandated Compose command always runs it.

This gate matters for an ambiguous index PUT: a client timeout need not cancel the
server-side creation. A DELETE/HEAD absence observation while creation is still
pending cannot prove future absence. The historical leaked index initialized after
the client budget, and its deletion response was not captured; late creation after
an absence observation is a hypothesis, not a proven response sequence. The session
gate detects such residual creation without converting it into a passing fixture or
adding cleanup retries. Dependency unavailability remains an explicit failure, not
an asserted resolved atomicity guarantee.

## Final Task 16 decision

**BLOCKED.** The full test command and additional confirmation are green, and the
confirmed ownership defects have regression protection. However, the unchanged
605-test original image also passed before these corrections. Neither that run, the
focused matrix, nor corrected qualification reproduced the historical OpenSearch
transport stalls or recovered the lost construction-job error details. The actual
instability root cause remains unestablished, so Task 16's causal completion gate
and the dependency/full-suite release blocker remain open.

Docker API socket accumulation and VM memory/I/O pressure are measured facts; their
producing caller and causal relationship to index initialization delays are hypotheses.
Controlled ping, version and container-list API trials did not reproduce the buildup.
No runtime restart, resource increase, deadline change, broad retry, skip, concurrency
reduction or assertion weakening was used. An ambiguous delayed index creation can
still escape an immediate absence observation; the new session gate reports such
residual resources as failure, rather than asserting deletion under an unavailable
dependency is guaranteed. A captured recurrence with the new per-request and durable
job diagnostics, correlated to runtime and engine events, is still needed to establish
and fix that remaining failure mechanism.

Whole-repository `ruff format --check .` (279 files), `ruff check .`, strict project
`mypy` (95 source files), and `git diff --check` passed. All 605 original test identities
remain; 11 regression cases were added. Of 56 initially dirty/untracked files, 51 are
byte-identical and five received scoped Task 16 additions/edits. The two inherited
qualification/operations documents retain their exact original prefixes, and three
inherited source edits are isolated in the evidence patch. Existing migrations,
Compose settings and Task 13 projection source are preserved. No files were missing,
staged, reset, stashed, reverted, destructively cleaned or committed by Task 16.

P1 release qualification is not claimed. Tasks 6–15 retain their established COMPLETE
boundaries; the other product, drift-recovery and operational release blockers remain
outside this investigation.


## Task 16B external transport investigation — 2026-10-03

**BLOCKED.** [Docker transport qualification](DOCKER_TRANSPORT_QUALIFICATION.md)
refines the prior generic connection count to connected UNIX stream pairs owned by
Docker Desktop 4.36.0 lifecycle PID 229 and dockerd PID 291. A recurring
`HEAD /_ping` path opens approximately one retained engine socket per second, even
with repository services stopped. Twenty traced connections had no subsequent close
and all remained present over six minutes later. The later global VM OOM killed
test OpenSearch while the repository was idle.

This proves a narrower external environment blocker, but not the historical index
PUT/DELETE timeout signature. No platform mitigation or two post-mitigation full
runs have been qualified. The previous 616/180 passes retain their historical meaning.
The shared documentation above and all previous failed-run evidence are preserved.
New raw evidence, a reusable read-only diagnostic, negative candidate controls and
qualification limits are linked from the follow-up report.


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

Both full-suite logs, exact command/result JSON, periodic runtime samples, boundary
inventories and the final idle interval are linked in the new evidence directory.
The host-suspend failed attempt remains available alongside the uninterrupted pass.
