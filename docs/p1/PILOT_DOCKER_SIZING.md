# Fixed-resource local pilot profile

> Qualification is paused as of 2026-10-16. Previous pilot containers and unused images were removed; data volumes remain. The commands and sizing below are retained for reference, not an active campaign. See [project status](../STATUS.md).

The independent `compose.pilot.yaml` override leaves development/test configuration
intact. The owned Compose project creates separate PostgreSQL, OpenSearch and catalog
object volumes. No database or search port is published. API port 18009 binds only
to 127.0.0.1. The default network is internal; API alone also joins a bridge for its loopback port. This single database/node deployment
is **not HA** and has no regional/backup/restore service commitment.

| Service | CPU cap | Memory cap | Reservation | Processes / database pool |
|---|---:|---:|---:|---|
| PostgreSQL | 1.5 | 1 GiB | 256 MiB | max 64 connections |
| OpenSearch | 2 | 3 GiB | 1,536 MiB | one node; 1 GiB fixed heap |
| API | 2 | 768 MiB | 128 MiB | initial 1 process, pool 5, overflow 0 |
| Projection worker | 1 | 256 MiB | 64 MiB | 1 process, pool 2, projection batch 8 |
| Index/lifecycle workers (combined) | 1 | 512 MiB | 128 MiB | 2 replicas, each 0.5 CPU/256 MiB and pool 2 |
| Reconciler | 0.25 | 256 MiB | 64 MiB | 1 process, pool 1 |
| Snapshot applier | 0.25 | 256 MiB | 64 MiB | 1 process, pool 1 |
| Total long-running | **8** | **6 GiB** | **2.19 GiB** | bounded runtime pool sum 13 |

Driver temporarily adds 1 CPU/512 MiB; migration/init limits are 0.5 CPU/512 MiB
and 0.25 CPU/128 MiB respectively and exit before qualification. CPU caps are
ceilings rather than reservations; keep host/test/generator contention in evidence.
The observed Docker host has 8 CPUs and approximately 24 GiB. The profile leaves
substantial memory for Docker, OS, filesystem cache and bursts; reservations are
not preallocated RAM. PostgreSQL uses 128 MiB shared buffers, 8 MiB work_mem
**per operation**, 64 MiB maintenance memory and 512 MiB effective cache estimate.
The pool/connection limit and bounded query schema constrain but do not mathematically
guarantee a worst-case PostgreSQL memory bound; OOM evidence remains decisive.

Assumptions: 500 root products per tenant (1,500 total), five catalog categories,
seven brands, one offer/inventory per product; full initial batch, then roughly one
write/s under mixed load. Searches return at most 20 initial items, exercise up to
100 for traversal, and include typed filters/facets/sorts. One tenant can have many
active users. Search admission already has shared tenant/global rate/concurrency
budgets; PostgreSQL pools have zero overflow. No extra PostgreSQL instances,
OpenSearch nodes or workers are added without measurements. Each tenant has active
and retained generations plus a temporary build; compiled indexes use one shard and
zero replicas. Persistent SSD is assumed; disk latency/IOPS are not established by
this workstation campaign.

Runtime containers drop capabilities and deny privilege escalation; no container is
privileged. The pre-existing short root object-volume initializer is retained for
ownership setup. Rotating generated secrets live outside the repository; the pilot
does not use `.env.example` passwords. OpenSearch's bundled local security uses TLS
with certificate verification disabled on the private local network. A public
deployment requires managed certificates, least-privilege search credentials and
separate protected operator ingress, consistent with the existing production docs.
Container logs rotate at 10 MiB x3 for long-running services. Restart policy is
unless-stopped; one-off migration/init are not service replicas.

The first startup found that full-module worker health imports took longer than the
5-second probe deadline under a CPU cap, despite fresh heartbeats. Pilot healthchecks
now import only standard-library path/time code and enforce the same worker-specific
15/60-second freshness limits. They do not relax dependency or heartbeat authority.
Failed startup and subsequent measurements remain in evidence. Readiness is
database/schema readiness; the API dependency starts after healthy OpenSearch, but
OpenSearch loss during runtime still requires fail-closed search probes.

Final process count and measured capacity are reported in `PILOT_QUALIFICATION.md`;
do not infer supported customer traffic from these candidate limits alone.

Measured indexing initially had one leased consumer with six engine calls per document.
Two independent leased consumers share the same aggregate CPU/memory cap; this is
a controlled parallelism change, with initial and tuned transition-minute evidence retained.
The public authenticated cursor release operation allows clients to end completed or
abandoned snapshots without raising the existing 16-session quota or changing replay
semantics for snapshots that remain open. Load latency includes that explicit cleanup.

PostgreSQL's initial one-CPU cap showed sustained throttling and a projection backlog;
a separate controlled increase to 1.5 CPUs is retained with before/after queue and
completion-minute measurements. No memory, connection or timeout setting changed.

A final separate projection CPU comparison raises its cap from 0.5 to 1 CPU, with
its pool, process count and memory unchanged. Eight steady CPU caps equal the
observed eight-CPU VM; the short-lived driver adds a one-CPU ceiling. Actual demand,
generator lateness and throttling must be considered before claiming headroom.

The final controlled polling comparison restores the indexers to the existing one-second
interval instead of the ingestion-oriented 0.1 seconds. Both replicas remain active
with identical resource limits, pools and lease fences. This reduces repeated idle
lifecycle-claim queries while trading up to a second of work pickup delay. Projection
retains 0.1 seconds and batch eight; reconciler and snapshot applier use one second.
