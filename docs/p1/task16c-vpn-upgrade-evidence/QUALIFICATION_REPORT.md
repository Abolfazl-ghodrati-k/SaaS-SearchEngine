# P1 Task 16C — supported Docker environment qualification

## A. Status

**COMPLETE.** The Task 16 full-suite/dependency environment blocker is closed.
Earlier BLOCKED entries remain preserved as historical evidence. This decision
does not claim overall P1 release qualification or start Task 17.

## B. Broken environment baseline

Docker Desktop 4.36.0/build 175267, Engine 27.3.1, Compose 2.30.3-desktop.1,
kernel 6.10.14-linuxkit, containerd 1.7.21 and runc 1.1.13 produced approximately
0.98–1.00 retained `/var/run/docker.sock` pairs/second through lifecycle-server
`HEAD /_ping`. Task 16B retained more than 136,000 pairs, approximately 4.97 GiB
combined daemon/lifecycle RSS, almost exhausted VM swap and a confirmed global
OOM killing OpenSearch. Closing other host apps did not prevent another OOM.
Increasing Docker to eight CPUs/24 GiB RAM/4 GiB swap allowed two green suites,
but retained pairs still grew 14 → 1,200 → 2,206; the old-version final idle
added 300 pairs in 300.206 seconds. Immediately before the upgrade, 3,461 retained
engine pairs and lifecycle/dockerd FDs 3,547/3,573 remained under the expanded
allocation. All earlier baseline and failed-run artifacts are preserved.

## C. Upgraded environment

Official Docker Desktop **4.93.0/build 240920**, Engine **29.8.1**, Compose
**5.5.1**, kernel **7.0.14-linuxkit**, containerd **2.3.5**, runc **1.5.1**,
docker-init **0.19.0**, on Ubuntu 24.04. Eight CPUs, 24 GiB configured RAM and
4 GiB swap remain in use. The existing 20.10.13 host CLI is compatible with the
engine's minimum API 1.40; no host-engine packages were changed.

The [official release](https://docs.docker.com/desktop/release-notes/#4930)
package was installed using the [Ubuntu installation/upgrade procedure](https://docs.docker.com/desktop/setup/install/linux/ubuntu/#upgrade-docker-desktop).
Its SHA-256 matched Docker's published checksum. The existing v2rayN profile
provided only an explicit local download proxy and was stopped after installation;
no global proxy/TUN changes were made. Administrator credentials were not retained.
The stopped VM disk and settings backup remains private under
`/tmp/task16-docker-upgrade/data-backup/`. The runtime activation restart was part
of the upgrade; no periodic restart/reset was used during qualification.

## D. Socket-leak comparison

The old-path audit was repeated with repository services stopped. The old
lifecycle-server is absent and its old engine path has no retained pairs. Because
the architecture changed, an all-process UNIX SOCK_DIAG/FD-owner audit also covers
`/var/run/docker.raw.sock`, `/run/docker.raw.sock` and the old engine/guest paths.
The actual upgraded engine path is `/var/run/docker.raw.sock`, primarily dockerd
PID 244 ↔ initd PID 134. Initial idle pairs were 21 → 20 in 60.062 seconds;
16 original server endpoint inodes remained, five closed/disappeared and replacements
were observed. A services-only interval had 25 → 25 pairs over 150.347 seconds.
All upgraded samples span 6650.150 seconds (including
the explicitly retained host-suspend gap), range 18–33 pairs.
The uninterrupted recovery/qualification spans 2766.608 seconds,
range 18–28, with maximum sampling
gap 30.094 seconds. Counts return to their small
baseline; this is bounded behavior over the measured window, not a lower linear
growth rate labeled fixed.

| Boundary | Engine pairs | dockerd FDs | initd FDs | dockerd RSS MiB | initd RSS MiB | VM available GiB | VM swap used KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before Run 1 | 25 | 79 | 175 | 130.65 | 192.99 | 20.752 | 0 |
| After Run 1 / before Run 2 | 25 | 79 | 175 | 132.05 | 193.03 | 20.803 | 0 |
| After Run 2 | 25 | 79 | 177 | 131.22 | 193.16 | 20.666 | 0 |
| After final idle | 25 | 79 | 175 | 132.14 | 193.17 | 20.737 | 0 |

## E. Memory and swap comparison

The broken baseline approached 4.97 GiB daemon/lifecycle RSS and swap exhaustion.
In uninterrupted upgraded qualification, daemon RSS ranged
129.49–132.14 MiB,
initd RSS 192.95–193.17 MiB,
minimum VM available memory 20.285 GiB and
maximum VM swap used **0 KiB**. Host memory/pressure and backend/VM process samples
are retained separately in `host-resource-samples.jsonl`; host swap is not confused
with the Docker VM's unused swap. OpenSearch remained running/healthy with its
unchanged PID/start ticks and no OOM kill.
The VM's cumulative `oom_kill` counter is zero for this boot, independently
confirming no process OOM kills in the upgraded runtime.

## F. Lifecycle health-probe behavior

The old lifecycle-server process was replaced operationally by initd and a raw
engine socket. Endpoint persistence and disappearance establish connection
reuse/replacement/closure. No fresh HTTP-method trace was performed, so whether
`HEAD /_ping` still occurs or its exact cadence is **not established**. No vendor
claim that Docker fixed this exact private bug is made.

## G. OpenSearch transport qualification

Two sets of five bounded cycles covered health, index create/inspect, document
write/read and index delete, 60 requests in total, using
the unchanged **five-second request budget**. No failures/timeouts occurred;
only uniquely owned diagnostic indexes were created and all were confirmed absent
after cleanup. No retries or application sleeps were introduced.

| Operation | Samples | Maximum seconds | Errors/timeouts |
| --- | ---: | ---: | ---: |
| create | 10 | 0.427972 | 0 |
| delete | 10 | 0.140726 | 0 |
| document_read | 10 | 0.042026 | 0 |
| document_write | 10 | 0.194927 | 0 |
| health | 10 | 0.036176 | 0 |
| inspect | 10 | 0.019739 | 0 |

## H. Historical failure tests

The exact five retained failed tests passed: **5 passed, 0 failed/errors/skipped,
2 warnings, exit 0**, pytest 20.38 seconds, total command 28.34 seconds.
The exact selection/command is retained in `historical-failure-tests-result.json`.
Original periodic resource samples cover the focused run.

## I. Generation subsystem qualification

The complete generation batch passed **272 tests**, 0 failed/errors/skipped,
2 warnings, exit 0, pytest **644.55 seconds**, total command **649.58 seconds**.
Lifecycle regressions passed **11 tests**, 0 failed/errors/skipped, 2 warnings,
exit 0, pytest **7.16 seconds**, total **15.45 seconds**.

The first generation attempt is preserved as failed: 271 passed, one failed,
0 errors/skipped, 2 warnings, exit 1, pytest 2347.70 seconds. Its index-create
request elapsed 1704.522 seconds during an independently confirmed host suspend
of 1704 seconds; the telemetry gap was 1707.422 seconds. The failure was during
preparation before the test's mutation assertion. That test then passed separately
in 7.38 seconds, and the entire batch passed as reported above. A temporary host
sleep/idle/lid inhibitor covered the uninterrupted batch, both full suites and final
idle observation. It changed no persistent power settings or test guarantees and
was released when the pipeline exited. Docker and dependencies were not restarted
for this recovery. This external interruption is disclosed, not hidden as a green run.

## J. Full-suite Run 1

Exact command: `docker compose --env-file .env.example --profile test run --rm tests`.
**616 passed, 0 failed, 0 errors, 0 skipped, 2 warnings, exit 0**.
Pytest **857.73 seconds**; total command **883.04 seconds**.
Both warnings are retained deprecations in Starlette/HTTPX and AnyIO.
Session teardown audits passed, dependency identities matched baseline, PostgreSQL
had no other clients/advisory/waiting locks, and OpenSearch remained healthy.

## K. Between-run resource state

The resource table records the exact boundary. VM boot ID stayed
`6c7b34c2-2fc0-42d4-bdba-9f3b3c55019f`; dockerd PID 244/start ticks 2132 and initd PID 134/start ticks
235 are unchanged across the whole upgraded timeline and both suite boundaries.
OpenSearch PID 1465/start ticks 74443 also remained unchanged. No Docker restart,
VM reboot, reset or manual socket clearing occurred between runs.

## L. Full-suite Run 2

The same exact Compose command on the same Docker runtime passed:
**616 passed, 0 failed, 0 errors, 0 skipped, 2 warnings, exit 0**.
Pytest **872.38 seconds**; total command **897.51 seconds**.
The same teardown, healthy-service, inventory and zero-client/lock checks passed.

## M. Post-run boundedness

After Run 2 and final transport/static checks, a sleep-protected
**300.001-second** idle interval ran without restart.
The old approximately-one-per-second defect would add approximately 300 pairs.
Periodic idle samples instead recorded 22 → 18
pairs (range 18–22); the final
diagnostic boundary recorded 25 pairs, including its
temporary diagnostic activity. Final FD/RSS/VM state is in the resource table.
OpenSearch remained healthy; inventories still contained the same 33 generations,
60 tenants, 25 inherited test-prefixed index names/UUIDs and six PostgreSQL databases,
with no other database clients or advisory/waiting locks.

## N. Historical causality assessment

Docker Desktop 4.36.0 has a proven repository-independent unbounded socket leak,
severe memory/swap exhaustion and confirmed global OOM killing OpenSearch. The exact
historical delayed PUT/DELETE timeout was not individually reproduced, and is not
retroactively declared proved. The separate host-suspend timeout is independently
attributed to the measured suspend. Replacing the broken qualification environment
produced bounded resources, responsive transport and two green unchanged full runs.
This establishes the qualified environment correction required by Task 16C.

## O. Supported mitigation

For this project's qualification environment, upgrade from Docker Desktop 4.36.0
to **qualified Docker Desktop 4.93.0/build 240920** on Ubuntu 24.04 with the measured
eight-CPU/24-GiB-RAM/4-GiB-swap allocation. Later supported releases require the same
bounded-resource/repetition gate before being declared qualified. Docker Desktop
4.36.0 is not a supported qualification environment for this project. More RAM or
periodic restarts alone do not qualify its demonstrated leak. These measurements
are not a minimum hardware sizing or production performance claim. Keep the host
awake through timing-sensitive qualification runs; use a temporary inhibitor.

## P. Static verification

Whole-repository `ruff format --check .`, `ruff check .` and strict configured
`mypy --cache-dir=/tmp/mypy-cache` passed using the unchanged application image and
a read-only worktree mount. Ruff checked 286 files; mypy checked 95 source files.
Each exact full command also passed its configured formatting/lint/type preflight
(205 formatted files in the application image).
Final `git diff --check` and worktree preservation results are retained separately.
No configuration was weakened.

## Q. Documentation

Append-only completion entries update `FULL_SUITE_STABILIZATION.md`,
`P1_RELEASE_QUALIFICATION.md`, `OPERATIONS.md` and `DOCKER_TRANSPORT_QUALIFICATION.md`.
This directory contains old/new versions, installer/checksum/backup/VPN state,
socket ownership and FD/RSS/memory/swap samples, request timings, failed and passed
focused logs, both full-suite logs, uninterrupted process identities, suspend
classification, final inventories and verification results. Existing Task 16/16B,
earlier Task 16C, reduced-contention and expanded-resource evidence is preserved.

## R. Worktree preservation

All 629 inherited files are accounted for: 625 remain byte-identical and four
documentation files retain their exact original byte prefixes with append-only
completion entries. Application, tests, migrations, Compose, request deadlines,
parallelism, assertions and all earlier evidence are unchanged. No reset, stash,
revert, destructive clean, staging, commit or migration rewrite occurred.

## S. Task 16 final decision

**COMPLETE.** All Task 16C environment gates pass on a supported, bounded,
repeatably stable runtime. The full-suite/dependency blocker is closed. Overall
P1 release qualification, Task 17, restore/pilot/performance qualification and
other product capability work remain outside this decision.
