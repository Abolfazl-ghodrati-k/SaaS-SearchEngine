# Reduced host contention full-suite attempt — 2026-10-03

The user explicitly authorized stopping other user applications, retaining Codex,
Docker and essential system services, then rerunning the heavy tests. Eight application
or optional background processes were sent SIGTERM and confirmed absent: Remmina,
GNOME Software, four Evolution processes, update-notifier and tracker-miner. No
Docker/desktop/network/session service was terminated and no settings were changed.

Host available memory rose from 17,762,228 to 18,965,460 KiB. A later host sample
had 19,054,680 KiB available and zero ten-second memory/I/O pressure. These are host
measurements, separate from the Docker VM's unchanged 8,219,959,296-byte allocation.

Exact unchanged full command:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

Result: **0 passed, 0 assertion failures, 616 setup errors, 0 skipped, 2 inherited
warnings, exit 1**. Pytest runtime **176.69 seconds**; complete command wall runtime
**594.89 seconds**, including dependency startup and static preflight. Formatting
205 files, Ruff lint and strict configured mypy (95 source files) passed. No test
assertions executed: the autouse session resource inventory failed at GET /_cat/indices
with httpx.ConnectError / DNS name resolution failure after OpenSearch exited. That
session failure was inherited by all 616 cases, not 616 independent application bugs.

OpenSearch initially became healthy. Its healthchecks then exceeded their five-second
budget, including one actual interval above 77 seconds. The kernel records a **new
global VM OOM**, killing Java PID 4811 in the test OpenSearch container. Docker reports
OOMKilled=true, exit 137, finished at **2026-10-03T10:51:19.219911+03:30** (Asia/Tehran). At the OOM only
108 KiB of 1,048,572 KiB VM swap remained free. The log also retains the older OOM;
new and old events are identified by distinct kernel timestamps and Java PIDs.
The newly killed Java process had 1,047,856 KiB anonymous RSS and 170,452 KiB file RSS.
The historical delayed PUT/DELETE signature is still not asserted reproduced.

The VM's sampled available memory declined from 1,315,444 KiB before the full run to
277,928 KiB during startup, then recovered after Java was killed. Runtime sampling
itself stalled during pressure, so no unsampled lower bound is claimed. Docker's
lifecycle and daemon still held roughly 5 GiB combined resident memory, with swap
almost full. Classified retained engine socket pairs grew from
**140721 to 141180** across the
experiment. These endpoint classifications are captured by the unchanged Task 16B
socket audit, without counting both endpoints as two connection pairs.

Every runtime sample retained the same VM boot ID and Docker process start identity:
lifecycle PID 229/start ticks 957; dockerd PID 291/start ticks 986. **Docker Desktop
was not restarted.** Starting the previously stopped test OpenSearch service through
Compose is documented separately and is not a Docker runtime reset. No application,
fixture, worker count, deadline, retry, assertion, dependency resource setting or
persistent volume was changed. Test and diagnostic containers were automatically
removed; no test workers remain in the final Docker inventory.

Post-run PostgreSQL has zero other client sessions, advisory locks and waiting locks;
33 generations and 60 tenants remain. OpenSearch is stopped, so its final live index
inventory cannot be verified. No index-writing test fixtures executed. Existing data
and all prior Task 16/16B/16C evidence remain preserved.

**Task 16 remains BLOCKED.** Closing host apps did not resolve the VM resource
exhaustion. More memory must be allocated to the VM to provide temporary headroom;
this would still not qualify a fix for the unbounded lifecycle connection defect.
No RAM change or runtime restart was performed. A corrected supported runtime is
still required for the original Task 16C qualification gate; overall P1 release
qualification is not claimed.

Evidence: apps-stopped.json; pre/post-run-sockets.jsonl; runtime-samples.jsonl;
full-suite.log/full-suite-result.json; kernel-oom-events.log (and complete retained
kernel output); OpenSearch state; final PostgreSQL/container inventories. The sampler
source is retained separately. App termination used exact process names and current
user ownership; the inherited repository hashes are verified separately.
