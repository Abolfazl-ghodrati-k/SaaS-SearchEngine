# Expanded Docker resources — 2026-10-03

This is the user's requested resource experiment, not a Docker Desktop upgrade.
Docker Desktop remains 4.36.0 (175267), Engine 27.3.1 and Compose
2.30.3-desktop.1. Task 16 remains **BLOCKED**: the external socket leak is
still present and a current supported replacement has not been installed.

## Environment change

Allocated all eight host logical CPUs, 24 GiB VM RAM and 4 GiB swap. Docker
reports 25,198,493,696 usable memory bytes (about 23.47 GiB). The host retains
roughly 9 GiB outside this allocation for Codex and essential system services.
Other user applications were stopped in the preceding reduced-contention attempt.

The sparse host settings file was backed up at
`/home/babi/.docker/desktop/settings-store.json.task16-resource-backup` before
updating `MemoryMiB`, `Cpus` and `SwapMiB`. Existing proxy and other settings
were preserved. PostgreSQL was gracefully stopped before applying the settings.
The Desktop service stop reached systemd's timeout; it was then started normally.
No volumes or persistent project data were deleted. The settings remain applied.

One runtime restart was required to activate the resource settings. The fresh VM
boot ID is `a49755b1-ecdd-4d32-900f-ecec88ee5f11`; lifecycle PID 224/start ticks
744 and dockerd PID 289/start ticks 773. This also discarded the previous leaked
socket population. Increased RAM and a fresh runtime are therefore confounded:
this experiment cannot isolate which change enabled recovery.

The exact initial socket probe recorded **14 → 29 retained engine socket pairs
in about 15 seconds**. Extra resources did not eliminate the observed leak.

## Qualification results

Two unchanged full commands completed on this same runtime:

```text
docker compose --env-file .env.example --profile test run --rm tests
```

No restart/reset/manual resource cleanup is allowed between these runs. No
application deadlines, retries, assertions, parallelism or test selection changed.
Periodic VM process/memory samples and full logs are retained here.

Run 1 passed: **616 passed, 0 failed, 0 errors, 0 skipped, 2 warnings, exit 0**;
956.21 seconds pytest time and 988.30 seconds total command time. Its format, lint
and strict typing checks passed. Baseline/after inventories are identical:
33 generations, 60 tenants, 25 test-prefixed search index names/UUIDs and six
PostgreSQL databases, with zero other database client sessions, advisory locks
or waiting locks. OpenSearch is healthy with `OOMKilled=false`; the suite
ownership teardown passed, including its surviving-worker check.

Retained engine socket pairs rose to 1,200 after Run 1. This is consistent with
the already-proven roughly-one-pair-per-second accumulation, not boundedness.
Run 2 also passed on the same VM, without restarting Docker.


| Run | Passed | Failed | Errors | Skipped | Warnings | Exit | Pytest seconds | Command seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 616 | 0 | 0 | 0 | 2 | 0 | 956.21 | 988.30 |
| 2 | 616 | 0 | 0 | 0 | 2 | 0 | 925.19 | 960.60 |

Both commands performed their existing formatting/lint/strict typing checks and
passed the existing session teardown audit for surviving workers and unexpected
dependency resources. All five historical failure tests and generation subsystem
tests were included in both full suites; no separate focused/generation batch
was run in this resource experiment. The two warnings are the existing
Starlette/httpx and AnyIO deprecations. No monkey/chaos testing was added.

## Resources after repeated runs

Baseline and both post-run inventories are identical, including index UUIDs.
PostgreSQL reports no other client sessions, advisory locks or waiting locks.
OpenSearch remains healthy; `OOMKilled=false`, Java PID 1344/start ticks 9942.
The runtime monitor recorded one VM boot ID and the same lifecycle/daemon process
identities throughout both runs and the post-run observation.

| Point | Retained engine pairs | Lifecycle FDs | Daemon FDs | Combined lifecycle/daemon RSS |
| --- | ---: | ---: | ---: | ---: |
| Fresh resource activation | 14 | 97 | 110 | 149.55 MiB |
| After Run 1 | 1,200 | 1,290 | 1,311 | 247.05 MiB |
| After Run 2 | 2,206 | 2,318 | 2,344 | 315.32 MiB |
| End of five-minute observation | 2,582 | 2,672 | 2,693 | 331.66 MiB |

The observation ran 300.206 seconds with repository dependencies alive but no test
workload. Engine pairs increased **2,282 → 2,582**, exactly 300 additional pairs,
about **0.9993 pairs/second**. Five minutes was sufficient to expose the historical
approximately-one-pair-per-second behavior. Socket/FD boundedness **FAILS**.
Minimum sampled VM available RAM was 20.46 GiB; VM swap use remained zero.
The earlier OpenSearch OOM did not recur during these two runs,
but neither long-term boundedness nor a supported platform correction is proved.
This is a resource increase plus runtime reset, not a qualified leak mitigation.

## OpenSearch transport sample

After both suites, five owned create/read/write/delete cycles used the existing
adapter and unchanged five-second timeout. Thirty measured requests had zero
errors/timeouts. Maximum times: create 0.314 s, inspect 0.0044 s, document write
0.131 s, document read 0.0051 s, delete 0.141 s, health 0.0264 s. All five uniquely
owned diagnostic indexes were explicitly confirmed absent. These are bounded
responsiveness samples, not production performance qualification. The precise
historical delayed PUT/DELETE signature remains unproven.

## Static checks and preservation

Whole-repository `ruff format --check .` passed for 285 files, `ruff check .`
passed, and strict `mypy --cache-dir=/tmp/mypy-cache` passed for 95 source files
without configuration changes. Both full commands also passed their own static
checks. `git diff --check` and the final inherited-file/prefix preservation audit
are retained alongside the raw evidence. Existing project volumes remain intact.
Only new experiment evidence and append-only updates to the four Task 16 documents
were added; all inherited application, test, migration and Compose work was retained.

The expanded resources remain configured, and PostgreSQL/OpenSearch remain ready
for further development testing. Temporary diagnostic containers were removed.
Task 16 remains **BLOCKED** because Desktop 4.36.0 still leaks and no current
supported release has been installed/qualified. Task 17 and overall P1 release
qualification were not started. Current official package download/authentication
blockers remain recorded separately in `../task16c-evidence/`.
