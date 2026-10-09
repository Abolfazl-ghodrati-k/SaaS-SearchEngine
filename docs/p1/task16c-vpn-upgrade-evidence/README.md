# Official Docker upgrade through the existing VPN — 2026-10-03

The user explicitly requested opening v2rayN, using its VPN to install the Docker
update, and turning the VPN off afterward. The installed v2rayN application was
started using its existing selected profile. Its local Xray mixed proxy listens
on 127.0.0.1:10808; no global system proxy or TUN configuration was enabled.
VPN credentials, profile addresses, subscription URLs and generated outbound
configuration are not retained in repository evidence.

The official Docker Desktop 4.93.0/build 240920 package downloaded successfully
through this local proxy, resolving the previous HTTP 403 download blocker.
The 465,061,400-byte package matches the published SHA-256:

```text
69891903d7ea488e045cf9efea7d0566472aedf4bc3e8dab8baf50d153ca120d
```

`apt-get --simulate install` plans exactly one package upgrade (Docker Desktop),
with no package additions or removals. Existing test dependencies and Desktop
were shut down gracefully; the Desktop service reports inactive/result success.
The stopped VM disk/resource-settings backup completed successfully. Administrator
authentication supplied by the user was passed through an echo-disabled terminal;
the credential was not written to logs, source or evidence files. The official
installer exited 0 and upgraded only Docker Desktop. The initial pending graphical
authentication was closed before using the supplied credential.

Installer: `/tmp/task16-docker-upgrade/docker-desktop-4.93.0-amd64.deb`.
Data backup: `/tmp/task16-docker-upgrade/data-backup/` (private directory).
This directory retains installer verification, package plan, old runtime/socket
state, volumes and dependency identities, plus preservation hashes. All earlier
Task 16/16B/16C and expanded-resource evidence remains intact.

Docker Desktop 4.93.0/build 240920 is installed and running: Engine 29.8.1,
Compose 5.5.1, kernel 7.0.14-linuxkit, containerd 2.3.5, runc 1.5.1. The existing
20.10.13 CLI is compatible with this engine's minimum API 1.40; no host-engine/CLI
package changes were required. An optional CLI upgrade was simulated only and
not applied. Docker retains eight CPUs, 24 GiB RAM and 4 GiB swap. v2rayN and its
owned Xray core have been stopped, and the 10808 local proxy is closed.

The old lifecycle process is absent. The daemon now serves
`/var/run/docker.raw.sock`, with connections owned predominantly by the `initd`
supervisor. Auditing only the old socket path would be insufficient; an all-process
audit explicitly covers both old and new engine paths. An initial 60.062-second
comparison recorded 21 → 20 connections, with 16 original server endpoint inodes
retained and five no longer present. This is operational evidence of bounded
connection reuse/replacement, not a fresh HTTP-method trace or a claim that Docker
officially fixed this exact bug. Full upgraded-runtime qualification is in progress.
Task 16 remains **BLOCKED** until all completion gates pass.

## Host suspend interruption and controlled recovery

The first generation batch returned 271 passed, one failed, no errors/skips,
two warnings, exit 1, 2347.70 seconds pytest time. It is retained as a failed,
unqualified run. The activation test failed during preparation, before executing
its mutation-invalidation assertion: an index-create PUT timed out after a measured
1704.522 seconds and the durable work remained `constructing` with no terminal
error code. The VM's periodic resource sampler had a matching 1707.422-second gap.

The host journal independently records system suspend at 12:49:57 Tehran time
and resume at 13:18:21 on 2026-10-03 (1704 seconds). This establishes an external
host interruption of request/lease timing; it is not evidence of the previous
approximately-one-socket-per-second leak. No request timeout or lease was extended.

A temporary `systemd-inhibit` block for sleep, idle and lid handling now wraps the
controlled rerun, full suites and final five-minute observation. Its lock is released
when this qualification process exits; no persistent power settings changed.
The single interrupted test passed on rerun: one passed, zero failed/errors/skips,
two warnings, exit 0, 7.38 seconds pytest time (15.34 seconds total command time).
The entire generation batch is rerunning, followed by lifecycle regressions and
two unchanged full commands with no Docker restart between them.

Original interrupted telemetry is retained in `runtime-samples.jsonl`; uninterrupted
recovery telemetry is separately recorded in `runtime-samples-uninterrupted.jsonl`.
Only the original diagnostic monitor container was replaced. Docker's VM, daemon,
supervisor and dependencies were not restarted or reset for this recovery.

One read-only host journal/inhibitor inspection encountered an automatic approval
review deadline, not a policy finding. The permitted narrower retry read the suspend
journal successfully; subsequent inhibitor activation and inspection succeeded.
No permission block remains from that timeout.

## Final qualification decision

**Task 16 COMPLETE.** See [the final A–S qualification report](QUALIFICATION_REPORT.md)
for exact results, repeated-suite/resource boundaries, disclosed failed host-suspend
attempt, supported environment requirement, static checks and preservation proof.
The earlier progress/blocked statements above are retained as the installation and
qualification timeline. This closes only the Task 16 environment gate; no overall
P1 release qualification or Task 17 work is claimed.
