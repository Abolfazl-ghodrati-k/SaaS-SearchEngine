# Regional cell inputs and pilot gate

These manifests are a candidate to qualify in the chosen managed regional cell.
They do not establish a deployed production environment. Pin an immutable image
built from the verified tree; run the serialized migration job with the separate
migration role before readiness. Provision private TLS endpoints, credential/key
rotation, registered connector egress, default-deny network/RBAC controls and
telemetry using the provider's supported workload identities and secret references.
Never use `.env.example` passwords or demo TLS in a regional deployment.

Search API starts with a fixed four-CPU/1-GiB budget and eight processes. Pools of one
connection mean eight per pod, 80 at ten pods, and 88 including one surge pod;
reserve separate migration/worker/failover capacity, with at least 176 database
connections available in this candidate. Disable HPA during fixed-resource tests.
Outside isolated one-pod tests, spread three replicas across three zones and retain
two available replicas. Independent worker scaling uses the same image and separate
restricted roles; connectors receive only canonical API credentials. The object PVC
must use a durable regional storage class qualified for the chosen access/backup mode.

Required external inputs are the managed Kubernetes context, three-zone PostgreSQL
writer/synchronous-standby/failover endpoints, multi-node OpenSearch endpoint and
backup/object service configuration. The selected provider must verify exact engine
version/plugins/PIT/analyzers/external-version and replica allocation compatibility.
A profile with `replicas: 2` requires all three copies before generation qualification.

Freeze a two-million-root/100-tenant manifest, measured workload distributions,
operation latency/error thresholds (Task 09 P95 <400ms/P99 <800ms), worker arrival and
backlog limits, RPO/RTO and soak length before the campaign. Execute per-operation
50-QPS, mixed 100/250/500, independent one/two/three/five/ten-pod tests and separate
ten-pod >=500-QPS measurement with fixed dependencies. Freeze operator search-budget rate/capacity with the workload; defaults are
100 requests/s per tenant and 1,000 globally with leased tenant/global concurrency
16/256. Every API replica uses the same database fence. Include explicit 429
accounting and reserve neighbors before the dominant-tenant campaign.
Capture CPU/throttle/RSS,
engine queues/GC/rejections, DB connections/WAL/lag and tenant fairness. API loss,
writer fencing/promotion, manager/data loss, objects, PITR and canonical-only restore
must preserve authority and receipts; restore redundancy before closing the drill.

Pilot input additionally requires the chosen real customer source and affected query
adapter. Map source IDs/units/version/deletion/publication semantics using the
full-shape connector fixtures, then compare the declared query/filter/facet/sort/
group/cursor slice at identical boundaries. Rehearse import/update handoff, canary
admission, managed activation and retained rollback. Store run manifests and raw
acceptance/latency/freshness/failure evidence without customer credentials or payloads.
Close admission on any authority/tenant leak or semantic mismatch; perform the
ordinary retained-generation rollback and independently verify its pinned profile.
The local synthetic pilot rehearsals cannot stand in for a literal customer campaign.

Render these templates with `python3 render.py --image REGISTRY/IMAGE@sha256:DIGEST
--postgres-cidr APPROVED_PRIVATE_CIDR --engine-cidr APPROVED_PRIVATE_CIDR
--output candidate.yaml` (arguments must be on one shell line). PyYAML is needed by
this offline renderer. It refuses unpinned images and unrestricted/public endpoint
CIDRs. Endpoint allowlists are provider inputs; no guessed addresses are admitted.
The DNS policy assumes the provider uses the labeled kube-dns pods in kube-system;
review the actual CNI, DNS and private endpoint topology before server-side validation.
An ingress controller/client namespace and pods both need the documented authorized
labels. Nothing receives Kubernetes API privileges: the service account has no role
bindings and token automount is disabled. No public LoadBalancer is created.

Create secrets through the provider secret mechanism, without checking values into
this tree. `search-runtime`: app DATABASE_URL with verified PostgreSQL TLS, trusted
issuer AUTH_SIGNING_KEY, private OPENSEARCH_URL/username/password and verified TLS.
`search-worker`: worker DATABASE_URL and a separate non-issuer configuration key
required by Settings (projection/index/reconciliation never mint credentials); `search-worker-engine` additionally has engine credentials.
`search-ingestion`: app DATABASE_URL, restricted WORKER_DATABASE_URL for tenant/source
scheduler discovery and trusted signing key. `search-migration`: separate migration
DATABASE_URL and a separate non-issuer Settings key; it never goes into an
API or worker pod. Only API and trusted ingestion receive the actual issuer key. Provision a separate
`TELEMETRY_TOKEN` for API monitoring if required; public source tokens cannot scrape
metrics. The renderer does not create, read or output secret values.

Provision the `catalog-objects` PVC before API/ingestion pods. It must support the
multi-zone simultaneous access mode and fsync/atomic-rename semantics used by the
object store, filesystem ownership 10001 and protected backups. Local emptyDir is
only for bounded temporary files and heartbeats. External customer connectors run
separately with an explicitly approved source endpoint policy and only canonical API
credentials; worker pods require no remote customer egress.

Apply namespace/account and reviewed policies first, then the migration Job alone.
It has no automatic retry and a 600-second deadline: inspect a failure before retrying
under the single migration lock. Wait for its success and verify Alembic head 0061
before applying Deployments and Service/PDB resources. Worker readiness uses its
actual durable-loop heartbeat; lease expiry permits takeover after abrupt loss.
The two replicas per worker role use at most 20 connections (ingestion has two pools)
plus at most 10 during a simultaneous worker surge. Together with 88 API connections,
reserve at least 176 for this candidate and budget migration/operator/failover work
explicitly; increase that floor if provider maintenance uses additional connections.

`roles.yaml` adds independently bounded Ingestion and Control APIs. Search uses
`API_ROLE=search`, eight processes and no object mount; Ingestion uses `ingestion`,
two processes, the durable object PVC and no OpenSearch credential/client; Control
uses `control`, two processes and the private engine credential. Their budgets are
two CPU/1 GiB each, three zone-spread replicas and PDB minimum two. Secrets
`search-ingestion-api` and `search-control-api` provide the appropriate app database,
issuer and optional monitoring keys; only Control also receives engine credentials.
Ingress admission uses distinct namespace identities for ingestion and control;
Search's query-adapter namespace cannot use those paths through the Search service.

Including ten Search replicas plus surge (88 connections), two replicas of each
worker role plus simultaneous surge (30), and three Ingestion/Control replicas
plus each surge (16 + 16) gives 150 connections. This complete candidate supersedes
the earlier Search/worker-only 128 floor: reserve at least 176 backend connections,
including measured migration/operator/failover headroom. Fixed-resource tests keep
all non-tested role budgets fixed, and recording only an API pod count is insufficient.

Search uses eight processes and one pooled connection each after the local equal-resource
process-distribution qualification. Uvicorn admits at most 64 connections/tasks per
process, with a bounded 128 connection backlog. Ingestion/control use the same per-process
HTTP cap with their separate process/pool/resource limits. Application-level tenant/global
leased admission remains shared across all search replicas. The local load adapter also
bounds active upstream calls to 128 and active plus waiting calls to 256; proxy overload
is a reported 503 and never an unbounded executor queue.

For private trace collection, include the approved `--trace-cidr` during rendering.
This adds a collector-only TCP 4318 egress policy for the API and worker roles.
Populate each role Secret with `TELEMETRY_ENDPOINT` (complete verified-TLS
`https://...:4318/v1/traces` URL), optional separate `TELEMETRY_EXPORT_TOKEN`, and
`TELEMETRY_SAMPLE_RATIO` (default 0.1). The bounded SDK exporter is constructed in
each process only when an endpoint is configured. Confirm actual receipt-linked
HTTP/database/projection spans in the provider collector and its access policy.
