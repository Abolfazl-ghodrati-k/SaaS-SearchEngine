# P1 Task 16B — Docker/OpenSearch transport qualification

**BLOCKED — 2026-10-03.** A narrower external environment blocker is now proven:
Docker Desktop's VM lifecycle process continuously retains new engine health-probe
connections, independently of repository tests/services. Global VM memory exhaustion
subsequently killed the test OpenSearch process while the repository was idle. This
is not a reproduction of the historical five-second index PUT/DELETE timeout signature,
and no corrective platform configuration/version has been qualified. Task 16 and the
P1 dependency/full-suite blocker remain open. Task 17 was not started.

## Historical baseline and evidence boundaries

The retained failed run collected 605 tests: 600 passed, five failed, one additional
teardown error, zero skips, two warnings, exit 1, 1455.01 seconds. Two construction
assertions lost their durable error details; three failures were OpenSearch index
creation `ReadTimeout`s, with an additional DELETE timeout on teardown. Index
`sp-title-v1-81aa347a05ad45439131afd4664a3172` (UUID
`N0ZBWlSoR2GgacvVbRL7XA`) started creation at 16:26:20.758 UTC and initialized at
16:26:28.454 UTC: 7.696 seconds versus the unchanged five-second HTTP budget.
The deletion response was not captured; late creation after an absence observation
remains a hypothesis. Existing failed-run evidence was not modified.

The previous investigation's unchanged 605-test pass, corrected 616-test pass and
180-test confirmation are historical evidence, not Task 16B post-mitigation runs.
Exact focused commands/counts remain in
[the original reproduction matrix](task16-evidence/reproduction-matrix.json).

## Measurement and producer attribution

The installed component is **Docker Desktop 4.36.0 (175267)**, with Engine 27.3.1,
Go 1.22.7, LinuxKit kernel 6.10.14, containerd 1.7.21 and runc 1.1.13. The host CLI
is separately version 20.10.13/API 1.41. CLI version is not the lifecycle binary version.

The old phrase "97,000 idle API connections" is refined to **connected AF_UNIX,
SOCK_STREAM endpoint pairs**. Linux `SOCK_DIAG_BY_FAMILY` UNIX diagnostics were
joined by socket inode to `/proc/<pid>/fd` ownership. At the initial classified
snapshot, approximately 134,219 pairs joined:

- `/usr/bin/lifecycle-server`, VM PID 229: anonymous client endpoint;
- `/usr/local/bin/dockerd`, VM PID 291: `/var/run/docker.sock` server endpoint;
- socket type 1 (stream), state 1 (connected), both receive/send queues zero.

Each pair contributes two process descriptors in total. These are neither TCP
connections nor OpenSearch HTTP sockets. A separate 21-pair forwarding path through
`/run/guest-services/docker.sock` remained at 21 in the initial and final snapshots.
The lifecycle frontend also uses `/run/guest-services/docker.proxy.sock`.

Two short, sanitized syscall traces captured lifecycle PID 229 calling
`connect("/var/run/docker.sock")`, then writing `HEAD /_ping`, about once per second.
The 20-second trace contains **20 new engine connections, each with a HEAD ping and
zero subsequent close calls**. Ordinary forwarded requests use the separate guest
socket and show close calls. Descriptor numbers can be reused before a probe connects;
[the analysis](task16b-evidence/health-trace-analysis.json) checks closure *after each
specific engine connect*, not whether that number was ever closed. All 20 descriptors
were still socket FDs at a follow-up **at least 373 seconds** after creation. Traces
retain methods/paths only, discarding query strings, headers and payloads. They are
perturbing diagnostics; idle growth was also measured without tracing.

Incoming HEAD pings appeared about every ten seconds, while outgoing engine probes
occurred every second. An internal recurring availability probe is therefore the
supported interpretation of the observed path; the precise private Go function and
its transport allocation/disposal implementation were not recovered. Retention is
proven; a specific missing `CloseIdleConnections` call is not asserted.

### Candidate controls and repository audit

Source/tests/migrations contain no Docker SDK, testcontainers, Docker-socket HTTP
client or Docker pytest plugin. Three test subprocess sites execute bounded Python
crash probes with captured output, a 30-second timeout and waited termination.
PowerShell qualification/restart scripts call Docker synchronously and are not
executed by the required pytest command. OpenSearch adapters use httpx with a
five-second timeout, `trust_env=False`, bounded default pools and deterministic
fixture/worker closure; Task 16's exception-path cleanup regressions remain intact.
Connector HTTP clients are fixture-owned, and SQLite closure is explicit.

Controls did not attribute growth to GUI statistics, CRI clients, CLI version calls
or repository healthchecks:

- repeated ping/version/list requests through engine, frontend and guest sockets,
  including `Connection: close`, showed only ambient growth;
- repeated CRI info/image/container-list requests and API v1.41/v1.43 stats requests
  showed only ambient growth;
- a synchronized 45-second GUI pause did not stop growth; automatic resumption was
  verified. The earlier pause did not overlap its sampler and is inconclusive;
- with OpenSearch already stopped by OOM, PostgreSQL was briefly stopped after
  confirming zero other client sessions. Engine FDs rose 135,380 → 135,412 over
  32.03 seconds. PostgreSQL was restarted with its existing container/volume;
- an owned disposable no-healthcheck container ran three `exec true` commands and
  was removed. No operation-specific attribution is claimed from this trial.

Idle Docker Desktop with no running repository services is a minimal reproduction
of accumulation. No application patch is justified for this vendor-owned producer.
This excludes repository activity as a *necessary* producer, not every possible
additional external caller under all workloads.

## Timeline, memory and transport consequences

Prior Task 16 samples measured approximately 97,000 → over 109,000 daemon/proxy FDs,
combined RSS around 4 GiB and heavily consumed swap. Task 16B initially measured
133,905 lifecycle and 133,909 daemon FDs, combined RSS 5,335,420 KiB and combined
process swap 692,480 KiB. The same long-lived VM processes remained in place.

Final classified checkpoints, without a Docker restart:

| UTC on 2026-10-03 | Engine socket pairs | Lifecycle FDs | Daemon FDs | VM available KiB | Free swap KiB |
|---|---:|---:|---:|---:|---:|
| 05:59:48.824 | 136,293 | 136,381 | 136,395 | 1,406,472 | 264 |
| 06:00:10.463 | 136,314 | 136,422 | 136,425 | 1,113,372 | 208 |
| 06:00:30.589 | 136,334 | 136,434 | 136,432 | 1,432,516 | 4 |

Thus the classified population increased 41 pairs over 41.76 seconds (~0.98/s).
Combined final RSS was 5,197,848 KiB (~4.96 GiB), combined process swap 1,009,024 KiB,
and total VM swap 1,048,572 KiB. RSS does not increase monotonically with each FD:
paging, GC and other activity affect it. These snapshots establish accumulation and
coincident memory pressure, not a precise per-connection memory cost or exclusive
responsibility for all runtime RSS. Host physical RAM and VM available RAM are
separate: the host had roughly 17 GiB available; this VM had only about 7.65 GiB RAM.

Before any intervention, Docker inspect reported test OpenSearch **OOMKilled=true,
exit 137**, finished **2026-10-03 02:40:45.225 UTC**. Kernel evidence identifies a
**global** OOM (not a container memory cap) killing the Java process in that exact
container. At the OOM, swap had 216 KiB free out of 1,048,572 KiB. Lifecycle RSS was
676,382 pages (~2.58 GiB), daemon RSS 539,921 pages (~2.06 GiB); together their swap
was 168,640 pages (~659 MiB). OpenSearch had ~1.65 GiB anonymous RSS, despite its
512 MiB Java heap setting. Daemon OOM adjustment was -999 and lifecycle -500,
while Java's was zero. The kernel proves exhaustion killed Java; it does not prove
all the memory was caused by the socket leak.

OpenSearch healthcheck exec launches timed out from 02:34–02:39 UTC before the kill,
with recorded intervals of roughly 32 seconds and one over 107 seconds. These are
runtime exec-launch failures, **not measured OpenSearch HTTP latency samples**.
No pytest container was active at discovery. OpenSearch remains stopped in its
original OOM state; diagnostic helpers and the GUI pause have ended.

Tests address `https://test-opensearch:9200` through Compose DNS and the internal
`search-platform_default` bridge (172.19.0.0/16). No host port is published for that
service. Requests do not traverse the Docker API proxy; a possible mechanism is
indirect VM scheduling/memory/I/O pressure. No networking change was made.

### Causal limit

A naturally occurring global OOM is stronger evidence of an external environment
failure than generic correlation, but differs from the historical PUT/DELETE
`ReadTimeout` with delayed successful index initialization. **The historical signature
was not reproduced in Task 16B.** There are no new low/intermediate/high-resource
OpenSearch CRUD latency distributions or post-elimination comparison. Deliberately
adding pressure or relaunching the engine in a VM with effectively no free swap
would risk another global OOM without resolving the remaining causal ambiguity;
no stressor was added. No repository data or named volume was deleted.

New generation, migration and complete-suite phases were not run because no fix or
supported mitigation has been established and the engine is unavailable. The prior
suite-phase observations and session resource gates remain retained; they are not
substituted for the requested new timeline. The only new pytest execution was the
two dependency-free SQLite lifecycle cases below.

## Mitigation boundary, diagnostic and qualification still required

**No corrective platform mitigation was applied or qualified.** Official release
notes/settings were reviewed without finding a verified matching lifecycle-probe
fix. A newer Desktop version or native Linux Engine is a candidate investigation,
not a demonstrated cure. A read-only native-engine check did not establish a usable
alternative environment. No Desktop restart, upgrade, memory increase, Kubernetes
change, timeout increase, retries, worker reduction or assertion weakening occurred.
Stopping the repository services did not release the accumulated socket population.
There is no supported per-probe recovery established here; a VM restart would
necessarily destroy process-owned descriptors, but was not tested and is not accepted
as the fix.

The new [read-only socket audit](tools/docker_socket_audit.py) discovers Docker VM
processes, classifies both UNIX endpoints and reports FD/RSS/swap snapshots. It reads
no request payloads or credentials and changes no service/data/settings. Use both
VM PID and network namespaces; ordinary helper-container network namespaces cannot
see the VM's UNIX socket diagnostic population. It explicitly errors on missing
processes, inaccessible FD symlinks or unmatched network namespace. It reports data,
not an invented numeric release threshold:

```sh
docker run --rm --pid host --network host --cap-add SYS_PTRACE --user 0 \
  --entrypoint python -v "$PWD:/workspace:ro" -w /workspace \
  search-platform-dev:local docs/p1/tools/docker_socket_audit.py \
  --samples 3 --interval 15 --phase idle
```

Sampling scans hundreds of thousands of descriptors and took about 5–7 seconds per
classified checkpoint. Do not run it at sub-second intervals. The initial attempt
without the host network namespace reported FD/memory only; that evidence is retained
as `preflight-isolated-network-timeline.jsonl`, and the final script rejects that
incomplete configuration. It must not be treated as a zero-socket observation.

A qualifying environment must first demonstrate that the identified connection
population and runtime memory remain bounded, have usable VM headroom, and have
healthy OpenSearch with no intervening global OOM. Preserve test data/index baselines.
Capture focused, generation, migration, both full-suite and cooldown checkpoints,
plus health/create/inspect/bulk/delete timings for exclusively owned disposable
indexes. Recover the durable error and timed adapter log on any recurrence. Then
run focused regressions and **two** executions of:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

The second must not depend on an unexplained restart/manual cleanup. Compare against
pre-mitigation observations and the historical exception/timing/server-event signature.
All of these post-mitigation gates remain unfulfilled.

## Verification, inventory and preservation

Task 16B command:

```sh
docker run --rm --entrypoint sh -v "$PWD:/workspace" -w /workspace \
  search-platform-dev:local -c 'ruff format docs/p1/tools/docker_socket_audit.py && ruff format --check . && ruff check . && mypy && PYTHONDONTWRITEBYTECODE=1 pytest -q -p no:cacheprovider tests/test_fixture_lifecycle.py::test_connector_sqlite_connection_closes_without_gc'
```

Results: whole-repository formatting **280 files**, Ruff lint passed, strict configured
`mypy` **95 source files** passed. The two existing SQLite cases passed, zero failures,
errors or skips, two inherited warnings, exit zero, **2.76 seconds**. This does not
qualify engine/dependency behavior. `git diff --check` and final preservation checks
are recorded separately in the evidence directory.

PostgreSQL: zero other client sessions, zero advisory locks, zero waiting locks,
33 generation records, 60 tenant records; both pre-existing migration scratch databases
remain. Final live OpenSearch index/HTTP inventories cannot be measured with the
engine stopped, so no new index-preservation assertion is made. No new index-writing
tests or requests were run. Prior physical/logical baselines remain evidence.

Both requested Task 16B complete-suite runs are **not run**; passed/failed/skipped/
errors/warnings/exit/runtime are **not applicable**, not zero. No long-run boundedness
pass is claimed: idle accumulation remains unbounded over the measured interval.

All 125 initially dirty/untracked file hashes were captured before editing. Only the
three requested shared documentation files received appended follow-up sections;
their complete original byte prefixes were verified. Other inherited work and every
prior Task 16 evidence file remain byte-identical. New artifacts are confined to this
report, the diagnostic and `task16b-evidence/`. Temporary tracing binaries were removed
by exact owned filename after use. No staging, commit, reset, stash, revert, destructive
clean or migration rewrite occurred.

## Evidence map

Raw and derived files are under [task16b-evidence](task16b-evidence/):

- `initial-*`, `socket-classification.json`, `unix-socket-inventory.json.gz`:
  initial process/version/state and socket ownership;
- `lifecycle-request-trace.json`, `lifecycle-health-trace.json`,
  `health-trace-analysis.json`, `health-connection-persistence.json`: creation,
  method/path, subsequent-close analysis and persistence;
- `proxy-*`, `stats-*`, `controlled-*`, `gui-*`, `services-stopped-timeline.json`,
  `desktop-cli-calls.json`: negative candidate controls, including inconclusive trials;
- `kernel-oom-events.log`, `kernel-global-oom-memory.log`, initial/final OpenSearch
  states: the independent later global-OOM failure;
- `preflight-idle-timeline.jsonl`, final PostgreSQL/container inventories,
  `static-and-local-regressions.log`, `commands-and-results.json`,
  `worktree-preservation.json`, `diff-check.log`: final verification;
- `*-source.txt`: retained diagnostic/experiment implementations. Raw trace data is
  sanitized before persistence; no original HTTP buffers are retained.

Task 16 remains **BLOCKED**. The external producer is now attributed, but direct
historical stall causality, a supported correction and repeatable qualification remain
open. Overall P1 release qualification is not claimed.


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

| Operation | Samples | Maximum seconds | Errors/timeouts |
| --- | ---: | ---: | ---: |
| create | 10 | 0.427972 | 0 |
| delete | 10 | 0.140726 | 0 |
| document_read | 10 | 0.042026 | 0 |
| document_write | 10 | 0.194927 | 0 |
| health | 10 | 0.036176 | 0 |
| inspect | 10 | 0.019739 | 0 |
