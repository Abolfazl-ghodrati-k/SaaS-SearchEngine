# Task 15 — Final P0 Review and Solo Implementation Handoff

**P0 design complete — 2026-09-13. Ready to begin P1 implementation; not production-qualified.** Tasks 05–14 remain frozen. This task creates the implementation handoff, not implementation code or another architecture phase. Capacity is one engineer assisted by Codex. All owner roles in earlier documents map to that engineer initially; AI is not an independent reviewer, security authority or on-call operator.

## 1. Final decision and review outcome

**Yes: the architecture is sufficiently defined to start implementation.** No unresolved architectural decision prevents starting the first authenticated canonical acceptance slice. Route/schema/DDL details become bounded coding tasks with tests immediately before their consuming slice. Production hardware, shard count, provider selection and final operational SLOs do not block local work. They remain gates for the deployment or capacity claim that depends on them.

The minimum production-capable release is a tenant-isolated lexical search platform with durable ingestion, resumable imports, safe generation rebuilds, validated configuration and qualified operations. It is reached at the end of P1, not when the first local search succeeds. It is a partial search-product release, not full Searchia replacement. Earlier statements that P1 has not started remain historical facts; this handoff recommends the next coding work without claiming it has been done.

No frozen decision needs reopening. The key sequencing correction is to include atomic state/receipt/journal/outbox acceptance, tenant authorization and revision checks in the first write path. A later reliability phase expands recovery and concurrency coverage; it does not retrofit durability into an unsafe direct-write prototype.

## 2. Architecture freeze review

Frozen means architectural review is required to change the guarantee. Flexible means an implementation choice within that guarantee. Unknown means evidence is still needed for a particular qualification or integration claim. Choosing an implementation mechanism does not permit weakening its contract.

| Source / major decision | Frozen | Flexible during implementation | Unknown and when needed |
|---|---|---|---|
| [Task 05](GENERALDATA_PRODUCT_CONTRACT.md): legacy boundary | Preserve GeneralData/Catalog service boundaries and minimize caller changes; customer DTOs stay in compatibility adapters | Adapter packaging, mappings and fixture harness | Exact target types, totals/facets/deep-page/sort semantics and incumbent outputs before affected adapter rollout; not before generic Core |
| [Task 06](CATALOG_UPDATE_CONTRACT.md): first connector | Tapsi schema/CAP/units/events remain external source evidence, not Core entities or dependencies | Connector language, transport client and checkpoint storage | Actual native version coverage, units, deletion and snapshot/change handoff before that connector's acceptance |
| [Task 07](TASK07_CANONICAL_VALIDATION.md): tenant/canonical model | Tenant-scoped opaque IDs; optional groups; zero-to-many offers; independent inventory; domain ownership and incarnation-pinned references | Internal types, files and private relational representation consistent with model | Concrete schema/field bounds while coding each slice |
| Task 07: mutation protocol | Native versions or CAS/refresh or scoped snapshot; immutable request deduplication, patches with base revisions, lifecycle authority, permanent compact floors and explicit recreation | Transaction helper and serialization implementation | Executable adversarial cases during P1; source chronology is not inferred from arrival order |
| [Task 08](SEARCH_INDEX_CONTRACT.md): retrieval | Frozen strict mapping/document semantics, correlated same-offer filtering/sort/facets, grouping/totals/cursor rules and revisioned writes | Engine client and query-template organization | Production index footprint and permitted payload tails during qualification |
| [Task 09](TASK09_EXECUTABLE_QUALIFICATION.md): evidence | Existing conditional-pass scope and raw results cannot be inflated into production evidence | Reuse fixtures/generator ideas in a new production harness | Bounded pod, two-million-root, replicated/distributed/soak results remain unexecuted |
| [Task 10](TASK10_SAAS_CONTROL_PLANE.md): configuration | Immutable validated tenant bundles, CAS publication, request version pinning, compatible generation, audited rollback/revocation; allow-listed behavior | CLI/API administration, internal compiler modules and delivery implementation | Exact machine schemas and supported bounded grammar as features are implemented; propagation/revocation timing before exposure |
| [Task 11](TASK11_SEARCH_RUNTIME.md): serving | Tenant-agnostic bounded compiler, private engine adapter, no customer queries/DSL, explicit failure/completeness and versioned cache/cursors | Framework, runtime, local cache implementation; cache may initially be disabled | Operation latency/error acceptance, relevance and dependency capacity before release |
| [Task 12](TASK12_PRODUCTION_DATA_PLANE.md): durable flow | Atomic canonical acceptance + receipt/journal/outbox; coherent materialization; at-least-once conditional workers; accepted/indexed/visible distinction | PostgreSQL polling, batch sizes, lease mechanics within fences; no broker required | Throughput, fan-out ceilings and recovery timings in P1 tests |
| Task 12: rebuild/snapshot | Rebuild from canonical truth; generation fences, coverage/catch-up and safe activation; atomic admitted snapshot scope, no unlimited catalog transaction | Controller/state-machine code and bounded scheduling | Scope size, rebuild headroom and race/failure evidence before release |
| [Task 13](TASK13_STORAGE_ARCHITECTURE.md): storage | PostgreSQL truth/hot workflow state; object artifacts/archive; OpenSearch rebuildable projection; tenant-bucket high-volume partitioning and retention floors | Driver, migration tool, indexes justified by access paths, numeric partition count | Physical DDL is a coding deliverable; sizing/retention/backup timing need evidence before operating commitments |
| [Task 13 API](TASK13_CANONICAL_API.md): public ingestion | Single/bulk/snapshot/receipt/reconciliation semantics, authority, retries, conflicts and error distinctions | Route spelling and concrete OpenAPI/JSON Schema representation | Bounded request/job/retention limits before enabling the corresponding endpoint |
| [Task 14](TASK14_PHYSICAL_ARCHITECTURE.md): physical target | Kubernetes deployment; regional HA model; one authoritative write placement, no dual writes; placement hidden from Core; shared/dedicated security semantics | Deployment tooling, managed provider meeting capabilities, numeric resources and qualified node/shard layout | Provider/KMS/residency and HA/DR evidence before relevant environment; no procurement from local benchmark |
| Tasks 10–14: horizontal scale | No correctness-critical pod-local state; tenant/global budgets across replicas; >=50 QPS per bounded API pod/retained operation and separate ten-pod >=500 test | Host packaging, HPA signals, pools and deployment process | Measured scaling, shared dependency limits and fairness; not arithmetic extrapolation |

Tasks 05–14 and their referenced canonical/index contracts govern implementation. Earlier broad architecture examples do not override the later frozen storage/placement decisions. Framework recommendations are defaults, not another design approval gate.

## 3. Smallest production-capable P1 boundary

| Capability | Included by end of P1 | Minimum completion condition |
|---|---|---|
| Tenant foundation | Manual tenant/source provisioning, scoped credentials, role/domain authorization, revocation, quotas and audit | Two tenants reuse IDs without collisions/leaks across reads, writes, status, objects and search |
| Configuration | One supported lexical profile family with registered fields, bounded weights, filters/facets/sorts/pagination; immutable validation/publication/rollback | Unknown operators reject; mapping changes require rebuilt generation; no mixed bundle/generation response |
| Canonical ingestion | Single mutations, full/patch semantics, native and CAS modes, bulk, scoped snapshots, receipts and bounded reconciliation/status | Atomic state/receipt/journal/outbox; duplicate/concurrent retries and delete/recreate fences tested |
| Canonical storage | PostgreSQL tenant-bucket layout, RLS/tenant keys, references, retained floors, hot journal and durable work; object-backed import/report artifacts | Real transaction tests and schema migrations; no in-memory correctness authority |
| Projection/indexing | Coherent full-document assembly, reverse-reference fan-out, durable claims/retries/quarantine, external projection revisions and visibility progress | Kill/retry and out-of-order execution converge without losing accepted work |
| Search | Lexical search, typed filtering, same-offer sorting, bounded offset/PIT pagination, basic configured facets; frozen grouping behavior when exposed | Task 08 semantics pass for advertised profiles; required features never silently disappear under load |
| Generation operations | Canonical-only rebuild, catch-up, validation, fenced activation and bounded old-generation retention | Rebuild/config races and stale worker attempts cannot publish wrong generation |
| Integration | Simple file/export connector and a second distinct REST/webhook-style fixture connector using the same public APIs | Standalone and grouped/multi-offer shapes, unversioned refresh and snapshot-only paths need no Core edits |
| Production operations | Kubernetes role deployments, private data services, HA, metrics/traces/audit, admission/pool bounds, backup/restore and rollback runbooks | Applicable Task 14 correctness, scale, failure and restore gates pass before production exposure |

Keep the first supported configuration grammar deliberately small; reject unsupported fields/rules explicitly. Preserve the frozen extension contract rather than implementing every ranking rule or UI at once. Likewise, implement entity families incrementally, but do not flatten inventory into item price or make groups mandatory to simplify the first fixture. The final P1 release includes the listed ingestion modes and import paths; intermediate milestones must advertise their narrower scope.

Start with shared PostgreSQL placement and compatible shared search generations. Preserve placement identity/epoch and explicit generation targeting from the beginning. Do not sell dedicated tiers or tenant movement until those operations are implemented and qualified. Production HA is not deferred simply because local development uses one instance.

## 4. Remaining decisions: only block the dependent work

| Decision/artifact | Does it prevent starting P1? | Resolve when / simplest action |
|---|---|---|
| Runtime/framework/tool versions | No architectural blocker | First scaffold: use the existing Python application direction unless the engineer has a concrete constraint; select one maintained framework/driver/test toolchain and pin versions then. Do not build two alternatives |
| First mutation OpenAPI/types/DDL | Needed for the first acceptance implementation, not a separate phase | Write them with its fixtures and migration in the first coding task; derive exact guards/errors from Task 13 |
| Tenant auth mechanism and RLS context | Must exist before the first endpoint accepts writes | Use scoped tenant/source service credentials for the local slice, a common authorization boundary, secure storage/revocation and transaction-local tenant context; no anonymous or payload-trusting shortcut |
| Numeric body/batch/lease/scope limits | Needed before enabling each feature | Start with explicit conservative test limits, reject excess, measure and tune. Do not claim a production envelope from these initial values |
| Snapshot publication algorithm and partition uniqueness | Must be proven before snapshot/receipt path is released | Use bounded PostgreSQL transactions and tests for partition keys, cross-scope authority and idempotency; do not postpone to load tests |
| Provider, KMS, residency and backup policy | No for local implementation; yes for production deployment | Select one Task 14-compatible managed environment in hardening, then exercise credentials/restore/retention |
| Hardware, shards, final SLO/RPO/RTO | No for coding | Freeze candidate resources and acceptance criteria before qualification; derive production values from evidence |
| Actual Tapsi semantics and other legacy operation contracts | No for generic platform | Resolve only when implementing/testing the affected connector or adapter; prohibit full replacement claims meanwhile |

No new theoretical architecture phase is required. If coding exposes a contradiction, record the exact failing invariant, smallest reproducible case and proposed contract change; review only that decision. Routine route/tool/index tuning stays in implementation.

## 5. Solo development roadmap

Work serially, one demonstrable slice at a time. Each phase has an exit test and produces reusable code/evidence, not another proposal. No calendar estimate is justified before measuring the engineer's delivery pace; split work until it fits one reviewable change, track actual cycle time and reforecast from completed slices.

### P1.1 — Authenticated local vertical slice

Build the repository skeleton, local PostgreSQL/OpenSearch/object-store dependencies and a reproducible smoke command. Implement tenant/source registration, scoped auth, initial immutable lexical bundle and tenant placement record. Define the first canonical schema/migration with tenant bucket keys, RLS, head/domain state, receipt/journal and outbox. Add minimal polling projection/index workers with durable revision checks, then a bounded lexical Search API and file connector.

The first slice can expose only a small explicit operation subset while being built. Extend it to optional groups, multiple offers and independent inventory before calling the vertical-slice milestone complete. Run two tenants with overlapping IDs and a same-offer counterexample. Local single instances are development conveniences, not topology acceptance.

**Exit:** a connector uploads canonical products, durable receipts appear, workers make them searchable through authenticated APIs, retries do not duplicate effects, tenant separation and same-offer checks pass, and restart resumes accepted work. No direct API-to-engine write replaces the outbox.

### P1.2 — Complete ingestion and recovery semantics

Complete native/CAS modes, patches, ownership, delete/recreate floors and reverse-reference fan-out. Add bulk record outcomes, object-backed snapshot chunks/manifests, validation and atomic bounded-scope publication, status/reconciliation, lease recovery, retry/backoff/quarantine and indexed/visible progress. Implement canonical-only generation rebuild, catch-up and safe activation. Add the second connector fixture with authoritative refresh behavior for unversioned webhooks.

**Exit:** deterministic concurrent-write/snapshot, duplicate, stale-event, worker-crash and generation-race tests pass against real dependencies; incomplete snapshots cannot delete live data; wiping the search projection and rebuilding needs no customer source access. Two worker processes exercise claims/fences before Kubernetes is introduced.

### P1.3 — Usable configuration-driven lexical product

Expand the initial bundle into the supported field/weight/filter/facet/sort/pagination registry. Implement validation and preview, CAS publication, activation intents, version distribution, audit/revocation and rollback through CLI/API. Complete lexical/filter/sort/basic facet/pagination profiles, including frozen grouping semantics where supported, and PIT expiry/version behavior. Keep result caching disabled until identity/freshness tests justify enabling it.

**Exit:** a tenant changes supported search behavior without Core edits; invalid/unsupported rules reject; incompatible mappings require a rebuilt generation; concurrent requests and stale nodes cannot mix revisions. Port all relevant Task 08 assertions to the actual runtime. Basic bundles and request pinning already exist in P1.1; this phase expands them rather than retrofitting tenant configuration.

### P1.4 — Production hardening and qualification

Deploy the same application in separate Kubernetes search/ingestion/control/worker roles, with Task 14 availability and resource boundaries. Configure one managed regional environment, secrets, network isolation, pools, admission, probes/drain, metrics/traces and backup policy. Freeze run manifests and operation criteria, create two-million-root/100-tenant fixtures, then run bounded one-pod >=50-QPS profiles, 100/250/500 system loads and separate ten-pod >=500 qualification. Test independent worker/engine scale, noisy neighbors, soak, failures, configuration/rebuild under traffic, PITR and canonical-only restore.

**Exit:** applicable Task 14 production gates have reproducible passing evidence, accepted operating limits and exercised runbooks. Failed tests block the affected release/capacity claim, not unrelated coding. Dedicated placement moves and multi-region execution remain unimplemented/unqualified and unadvertised; Task 14's future-tier tests remain tracked rather than falsely passed. Shared regional HA, replica loss, restore and multi-pod safety are mandatory for this release.

### P1.5 — Bounded first-customer pilot

Integrate the chosen source and affected query adapter behind existing service boundaries. Resolve that slice's Task 05/06 unknowns with executable fixtures and source coverage. Rehearse import, update handoff, comparison, traffic switch and rollback. Expose only qualified operations to a controlled pilot within the measured envelope.

**Exit:** declared pilot semantics, freshness and operational gates pass; rollback works; the engineer can diagnose/recover it. Recommendations/image matching and other unimplemented legacy functions remain with existing systems. This is not permission to retire all Searchia integrations.

## 6. Explicit deferrals

| Deferred feature | Why safe now / condition for return |
|---|---|
| Vector/semantic retrieval, embeddings and advanced ML ranking | Lexical MVP does not require inference; keep canonical/search boundaries and add only when judged relevance evidence supports the feature |
| Recommendation engine and image search | Separate operation contracts/workloads; absent from this release and explicitly excluded from full replacement claims |
| Additional store/suggestion/Catalog operations beyond qualified lexical slice | Implement when their concrete contracts and individual qualification are scheduled; never alias an incompatible generic endpoint and call it complete |
| Enterprise dedicated clusters and complex tenant migration automation | Shared-tier release restricts customers to its qualified envelope; placement handles/epochs preserve extension. Return before admitting tenants whose security/load/recovery needs exceed it |
| Multi-region serving/failover automation | First deployment has one home write region. Do not promise regional failover SLOs; maintain regional backup/disaster runbook and recovery evidence appropriate to the offered tier |
| Self-service UI, billing, metering product and rich admin panel | Manual authenticated provisioning/CLI suffices; tenant usage, security audit and quotas are still required |
| General mapping designer, arbitrary plugins and workflow engine | Explicit connector code and durable PostgreSQL state machines cover actual inputs; retain connector/API boundaries and versioned mapping references |
| Kafka, distributed cache and service mesh by default | PostgreSQL outbox and bounded local caches/direct private networking suffice until measurement shows need; optional components cannot become truth |
| Sophisticated autoscheduling/placement optimizer and archive analytics | Manual placement and bounded retention jobs suffice; integrity, archival required by chosen retention and recoverable backups are not deferred |

Deferral narrows delivered capability; it does not erase a frozen contract or weaken isolation. If a customer needs a deferred capability, implement/qualify it or do not admit that requirement into the MVP.

## 7. Solo execution strategy and module boundaries

Use one repository and one application codebase with clean modules and a few executable host roles. Shared build artifacts may run as separate Kubernetes Deployments for independent scaling. Avoid a microservice per entity, custom workflow framework, universal persistence abstraction, pluggable engine ecosystem or speculative multi-cloud layer.

Keep these boundaries explicit: public contracts; tenant/auth context; canonical acceptance; durable work/projection; search plan/compiler; engine adapter; configuration/placement; external connectors; customer query adapters. Core imports no customer connector/DTO or database-source client. PostgreSQL and OpenSearch adapters may be concrete; interfaces are justified at these actual boundaries, not around every class. No distributed transaction, message broker or generic saga framework is needed for the initial state machines.

Recommended future layout (directories are not created by this task):

```text
src/search_platform/
  contracts/             # Canonical, search, configuration types/errors
  tenancy/               # Auth context, source authority, quotas
  canonical/             # Acceptance, revisions, lifecycle, snapshot rules
  configuration/         # Bundle validation/publication and placement handles
  projection/            # Assembly, fan-out, generation state machines
  search/                # Bounded plan/compiler and response semantics
  infrastructure/
    postgres/            # Concrete repositories, claims, transaction/RLS context
    opensearch/          # Explicit generation writes and query translation
    objects/             # Artifact access and integrity
  hosts/                 # Search, ingestion/control and worker entry points
connectors/              # File fixture, second-source fixture, later Tapsi
adapters/                # Customer query compatibility, outside Core
migrations/              # Reviewed ordered database changes
tests/
  unit/                  # Pure semantic rules
  integration/           # Real PostgreSQL/OpenSearch/object dependencies
  conformance/           # Frozen cases, tenant/race/recovery fixtures
deploy/local/            # Disposable development environment
deploy/kubernetes/       # Added during hardening
qualification/           # Preserve task09; add actual-runtime campaign separately
docs/                    # Frozen design and concise implementation decisions
```

For every coding change, the engineer supplies Codex a narrow objective, relevant contract sections, allowed modules and observable acceptance criteria. Codex can implement, generate fixtures, run checks and summarize failures. The engineer reviews transaction boundaries, auth, migrations, concurrency and test evidence before merging. An AI review is useful additional scrutiny, not independent assurance. Use one active implementation change; parallel AI changes to shared acceptance/schema code are unnecessary for this capacity.

Prefer small commits, deterministic fixtures and one reproducible local command. Test pure rules cheaply, but prove SQL/RLS/leases/engine semantics against real dependencies. Use crash/race tests where correctness depends on interleavings. Do not replace these with mocks or code-mirroring tests. Keep secrets and real customer payloads out of fixtures. Record a short evidence note per milestone and maintain only a small next-work queue; avoid generated scaffolding nobody can operate.

Before exposure, the engineer must be able to provision/revoke a tenant, inspect a receipt, recover stuck work, rebuild an index and restore backup using the runbooks. Buy managed operations where practical instead of building another control system. If support capacity cannot meet a proposed SLA, limit the pilot commitment rather than invent a larger team.

## 8. Final P0 risk register

| Risk | Impact | Mitigation | Blocks P1? |
|---|---|---|---|
| Tenant/auth or pooled RLS context bug | Cross-tenant disclosure/mutation | Tenant context from credentials, qualified keys/RLS, reused-connection and negative tests from first slice | No start block; blocks any endpoint exposure until tested |
| Incorrect native/CAS/patch semantics | Stale state or overwritten domains | Task 07/13 fixtures, real transactions and explicit errors | No; blocks completion of affected mutation path |
| Missing atomic outbox/receipt | Acknowledged update lost or duplicated | Commit state/journal/receipt/outbox together; crash and duplicate tests | Must be in first write slice; cannot defer |
| Delete/recreate or reference mistakes | Resurrected data, invalid offer stock | Permanent compact floors, incarnations, authority and dependency tests | No; blocks lifecycle/projection release |
| Partition uniqueness error | Duplicate receipts/entities across buckets | Single authoritative mapping and DDL constraint tests before migration use | No; first schema task must resolve |
| Incoherent projection/engine progress | Wrong price/stock or false visibility | Consistent dependencies, external revisions, conditional completion and visibility probes | No; blocks search/recovery release |
| Snapshot exceeds transaction envelope | Long locks or partial/incorrect absence deletion | Bound scopes, stage/validate, atomic publication and conflict tests | No; blocks snapshot enablement until bounded |
| Stale generation/config activation | Mixed or obsolete serving state | CAS pointers, epochs, compatible bundles and race tests | No; blocks configuration/rebuild release |
| Tenant movement complexity | Dual writes/lost destination updates | Defer automation, retain handles/fences, prohibit unsupported moves | No; blocks offering movement/dedicated tier |
| Performance/fan-out unknown | Unpredictable latency/freshness | Bounded admission, 2M/100-tenant qualification, fair quotas and measured limits | No; blocks performance and production claims |
| Backup/object/config mismatch | Unrecoverable canonical state | Version/hash manifests, retained WAL/keys and isolated restore drills | No; blocks production release |
| Actual Tapsi source/adapter uncertainty | Incorrect pilot compatibility/freshness | Verify only affected source contracts, explicit fallback mode and fixtures | No; blocks that integration rollout |
| Solo workload/AI-generated defects | Review gaps and unoperable platform | Small slices, real dependency tests, manual invariant review, managed services and limited pilot | No; blocks release if operation/recovery cannot be demonstrated |

## 9. First milestone and first coding task

**First milestone:** P1.1's two-tenant local vertical slice: authenticated upload -> durable receipt/outbox -> projection -> lexical search, with restart safety and a same-offer counterexample. This is a local correctness milestone, not production acceptance.

**First coding task: implement transactional canonical item creation with tenant/source authorization and idempotent receipts in PostgreSQL.**

1. Scaffold the single application/test toolchain and local PostgreSQL environment. Define the minimal canonical create request/receipt schema and errors from Task 13, including authority/scope guards and expected head revision.
2. Add tenant/source/authority, stable bucket mapping, head/domain, receipt/journal and outbox migrations with tenant keys and RLS. Add provisioning fixtures for two tenants sharing raw item/event IDs; use scoped credentials at the API boundary.
3. Implement one bounded create transaction: authorize, hash/deduplicate, validate guards, create state, insert receipt/journal/outbox and acknowledge only after commit. Unsupported operations explicitly reject until implemented.
4. Prove with real PostgreSQL: identical retry returns original outcome; same event/different body conflicts; concurrent duplicate delivery has one effect; wrong tenant/source cannot read/write/status another; injected pre-commit failure leaves no partial accepted state. Then restart and confirm committed receipt/work persist.

Do not add OpenSearch writes in this first change. The next change consumes its durable intent through the projection/index boundary to complete the milestone. No architecture decision or hardware purchase is required to start this task.

**Handoff verdict: start P1 with this bounded task. P0 architecture is complete; production qualification, future tiers and full legacy replacement remain explicit later gates.**
