# Task 16C installation handoff — 2026-10-03

**BLOCKED before installation.** The requested upgrade is authorized by the user,
including the follow-up instruction to install it ourselves. No additional permission
is being requested. Two technical prerequisites remain unavailable:

1. Official Docker Desktop package requests return HTTP 403. The returned CloudFront
   page explicitly says its distribution blocks access from this country. The latest
   URL, exact 4.93.0 build URL and checksum URL were attempted. Docker Desktop's existing
   local SOCKS proxy at 127.0.0.1:8086 refuses connections; its settings were not changed.
2. On the actual host, `sudo -n true` reports `sudo: a password is required` (exit 1).
   Tool escalation permits a host command but does not supply administrator credentials.
   No installation command, Desktop shutdown/restart, credential change or privilege
   workaround was performed. No administrator password was requested or recorded.

No cached Docker Desktop DEB was found in Downloads, /var/cache/apt/archives or /tmp.
No official package was downloaded, hashed locally or installed. The only SHA below
is the **vendor-published expected hash**, not verification of an available local file.

## Official candidate

As observed on 2026-10-03, Docker's release notes identify **4.93.0**, released
2026-09-28, build **240920**, as the current release. This is a candidate, not a
qualified mitigation or an assertion of a vendor fix for the specific probe defect.

- [Release notes](https://docs.docker.com/desktop/release-notes/#4930)
- [Supported Ubuntu upgrade procedure](https://docs.docker.com/desktop/setup/install/linux/ubuntu/#upgrade-docker-desktop)
- [Official package](https://desktop.docker.com/linux/main/amd64/240920/docker-desktop-amd64.deb)
- [Official checksums](https://desktop.docker.com/linux/main/amd64/240920/checksums.txt)
- Vendor-published DEB SHA-256:
  `69891903d7ea488e045cf9efea7d0566472aedf4bc3e8dab8baf50d153ca120d`

Ubuntu 24.04 LTS is listed by Docker as a supported platform. Docker's apt repository
is already configured for noble. The official procedure installs the downloaded DEB
through apt. Once legitimate package access and an authenticated administrator session
are available, follow that procedure; preserve the existing VM data and named volumes.
Do not perform a factory reset, uninstall/purge, volume deletion or migration rewrite.
No unverified or third-party package should be substituted.

## Final broken-environment snapshot

The installed version remains Desktop **4.36.0 (175267)**, Engine **27.3.1**,
Compose **2.30.3-desktop.1**, containerd **1.7.21**, runc **1.1.13**, docker-init
**0.19.0**, kernel **6.10.14-linuxkit**. Host CLI is separately **20.10.13**.

At 2026-10-03 06:10:51.830 UTC, the same read-only UNIX socket diagnostic reported:

| Measure | Value |
|---|---:|
| lifecycle PID | 229 |
| dockerd PID | 291 |
| lifecycle → dockerd /var/run/docker.sock pairs | 136,956 |
| lifecycle FDs | 137,048 |
| dockerd FDs | 137,049 |
| lifecycle RSS | 2,809,248 KiB |
| daemon RSS | 2,398,412 KiB |
| combined RSS | 5,207,660 KiB (~4.97 GiB) |
| combined process swap | 1,008,256 KiB |
| VM MemAvailable | 1,399,312 KiB |
| VM free swap / total | 956 / 1,048,572 KiB |

The classification method is unchanged: inode ownership from /proc joined to UNIX
SOCK_DIAG in the VM's PID and network namespaces. The existing Task 16B rate of
0.98169 retained pairs/second and global OpenSearch OOM evidence remain authoritative.
This final snapshot does not establish a new rate or any post-upgrade improvement.
Host memory is recorded separately in host-memory-baseline.txt.

## Qualification sequence after installation

No new application/test implementation is needed to proceed. All deadlines, worker
counts, test identities and engine settings remain unchanged.

1. Capture installed Desktop/build, Engine, Compose, CLI and runtime versions, plus
   VM boot/process start identities, volume/container inventory and resource baseline.
   The restart to activate the actual product upgrade is an acceptable boundary.
2. Stop only repository services; preserve volumes. Observe idle for **five minutes**,
   sampling every 30 seconds. The old rate predicts roughly **294 retained pairs**
   in that interval. Inspect continued HEAD /_ping behavior only as needed to establish
   reuse/closure or a changed healthcheck architecture; do not assume missing matches
   from the audit indicate zero resources if the architecture/process name changes.
3. Start test PostgreSQL/OpenSearch without pytest and observe for another five
   minutes. Verify stable sockets/FDs/memory/swap and live OpenSearch. Record baseline
   tenant/generation/index identities, including UUIDs, before any writing tests.
4. Collect 20 bounded, sequential cycles of cluster health, create, inspect,
   document indexing and delete, using exclusively owned disposable indexes. Consume
   responses, close the client and verify final absence. Keep the five-second budget;
   record each duration/status/exception and median/max per operation. Stop and report
   any residual index/transport failure rather than silently retrying it.
5. Run the exact five historical cases, generation batch and lifecycle regressions
   from task16-evidence/reproduction-matrix.json. Sample before/after resources and
   retain the existing session ownership audit. No changes to concurrency/deadlines.
6. Run the required full command twice, **without a Desktop/VM restart, manual socket
   clearing or environment reset between runs**. Sample resources every 30 seconds
   and retain boot/process identities at each boundary. Keep complete logs, exact
   counts/warnings/exit/runtime, PostgreSQL client/lock inventories, OpenSearch health
   and index identity differences, and test worker inventories.
7. Observe a further five-minute idle period after Run 2; the old defect would add
   approximately 294 pairs. Qualify bounded resource lifecycle, not merely a lower
   slope. Preserve the runtime across the whole sequence.

Required full command for each run:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

If current supported Desktop still grows without bound, retain the evidence and
prepare a minimal vendor reproduction requiring no private application source.
Task 16 remains BLOCKED in that case. No official fix for this exact bug is asserted.

## Causality and completion rule

The user revised the completion gate for Task 16C: exact forensic reproduction of
one historical PUT/DELETE timeout is not required once the broken 4.36.0 platform is
replaced by a supported environment demonstrably free of unbounded accumulation,
with healthy OpenSearch and repeated green qualification without resets. Separate
that environment-root-cause conclusion from exact historical request causality.

Here the upgrade did not occur, so this revised gate is still unmet. Historical tests,
generation/lifecycle batch, Full Run 1, Full Run 2, and upgraded idle/service/transport
observations are **not run**. Their counts/exit/runtime are not applicable, not zero.
No empty placeholder full-suite logs are presented as executions.

## Independent verification and preservation

The existing application image was used read-only for:

```sh
docker run --rm --entrypoint sh -v "$PWD:/workspace:ro" -w /workspace \
  -e PYTHONPYCACHEPREFIX=/tmp/python-cache search-platform-dev:local \
  -c 'ruff format --check . && ruff check . && mypy --cache-dir=/tmp/mypy-cache'
```

Formatting: **281 files**; Ruff lint passed; strict configured mypy passed for
**95 source files**; command exit zero. The cache location does not weaken typing
configuration. git diff --check and original-file/prefix hashes are retained separately.

All Task 16/16B evidence is preserved. Shared documentation adds only this Task 16C
status and handoff, with exact original prefixes verified. No application, test,
Compose, migration, timeout, concurrency or credential edits were made. Nothing was
staged, committed, reset, stashed, reverted or destructively cleaned. Other P1 tasks
and overall release qualification were not started.
