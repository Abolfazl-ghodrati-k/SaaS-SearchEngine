# P0 readiness review

Recorded 2026-09-12 under [R03, explicit user direction](evidence/P0_DIRECTION_2026-09-12.txt). Current production traffic evidence is sufficient for the architecture/capacity-planning phase. P0 is not complete, but precise Searchia request-rate reconstruction and observability completeness are no longer gates.

**R04 correction:** Core is a reusable multi-tenant SaaS. Public canonical APIs separate it from external source connectors. Minimum tenant/source registration and isolation are foundation work, superseding conflicting R03 deferrals. Task 06 is frozen only for Tapsi connector design. See [boundary decisions](SAAS_BOUNDARY_REVIEW.md).

## Decision priority and migration budget

Apply this order: **correctness/relevance → safe migration → minimal backend change → availability/degradation → performance/scalability → operational simplicity → future extensibility → architectural purity**.

Minimum practical TapsiShop backend change is a **hard constraint**. Preserve the current controller/handler/service operating model and the separate GeneralData and Catalog `ISearchiaService` boundaries. Prefer no caller change; accept localized implementation registration, configuration and adapter translation. Avoid controller/application-service changes unless necessary; strongly avoid cross-service redesign or widespread DTO/API migration. Search engine, inference, ranking, indexing and storage/topology details remain inside the platform.

For any proposed change above an adapter, a decision entry must answer:

1. Why cannot the existing abstraction support the requirement?
2. What breaks if the caller remains unchanged?
3. Which exact callers/files/contracts must change?
4. Could compatibility translation avoid the change, and why or why not?

No above-adapter change is approved by this review. Existing final-response caches may need a narrowly justified correction if they violate freshness or identity requirements; their mere existence does not authorize a broad rewrite.

## Work retained because it affects readiness

| Work | Why it matters | Required before | Current disposition |
|---|---|---|---|
| Exact caller contract and fixture pack | Adapter correctness, ordering, totals/grouping/facets, null/error behavior and unchanged hydration | Implementing/migrating the affected operation | GeneralData product-search design evidence received as E06; exact types and semantic acceptance remain integration checks. Other GeneralData/Catalog slices remain in plan |
| Catalog/update contract | Product/variant/offer IDs, price units, availability, source ownership, revisions, tombstones, snapshot/replay/checkpoints determine correct storage and freshness | P1 projection/schema implementation | Task 06 frozen as Tapsi source evidence; Task 07 canonical entities, concurrency and durable projection schema frozen after two-source paper validation; executable conformance remains later |
| Canonical search document/index contract | Same-offer constraints, facet/count scope, grouping/pagination, tombstones and generation consistency | Benchmark qualification and index implementation | Task 08 frozen; Task 09 executed the mapping and all 25 cases on OpenSearch 3.8.0, including the hard same-offer gate |
| Primary operation register, payload bounds and SLOs | Each retained primary operation must qualify individually at ≥50 QPS per API pod; results need meaningful latency/error and required-feature gates | Harness freeze and that operation's qualification | Register drafted in benchmark specification; payload/latency/error acceptance remains to be frozen per operation |
| Representative catalog/query and relevance fixtures | Correct Persian retrieval, hard filters, grouping and ranking evaluation cannot be inferred from QPS | Retrieval evaluation and affected rollout | Retain a bounded judged set and catalog snapshot; approved test/staging examples are acceptable initial inputs, with limitations declared |
| Workload and benchmark design | Declared individual/mixed cases, cold/warm caches, updates, fan-out/retries, 1/2/3/5-pod scaling and failure modes expose real bottlenecks | Meaningful benchmark execution | Proceed with explicit production-like scenarios; do not wait for precise production mix ratios |
| Migration switch, rollback, cache/freshness and error acceptance | Safe coexistence behind both independent adapters; traffic-control changes must reach the intended operations | Exposure of each affected production slice | Retain targeted evidence only. Deployed DI/timeout/cache details are needed when a concrete cutover or correctness decision uses them, not for traffic reconstruction |
| Required platform/security/resource foundations | Authenticated access, bounded inputs, source access, deployment isolation and recoverability | Relevant implementation/deployment stage | Retain tenant/source registration, scoped access and isolation from foundation; manual provisioning is sufficient initially; billing/advanced UI are deferred |

P0 authors specifications, records acceptance and resolves foundation contracts. It does not require the new unbuilt platform to pass its load tests before P1. Correctness/benchmark uncertainty remains visible and prevents claiming an affected test or rollout passed; it does not automatically block unrelated architecture work. A partial lexical slice cannot authorize full Searchia retirement while other retained operations remain unmet.

## Deferred work and reopening conditions

| Item | State now | Reopen only for a concrete decision |
|---|---|---|
| Task 04 GeneralData/Catalog production log boundary discovery and route counts | **Deferred / unknown; not a P0 blocker** | A specific deployment/routing/capacity decision depends on it and controlled qualification cannot answer it |
| Exact Searchia egress rate, production fan-out/retry/provider/cache ratios | **Deferred / unknown** | A measured failure/cost/cutover concern requires exact runtime attribution beyond controlled scenario tests |
| Full-week seconds, rolling peaks, burst durations, status splits and complete log-chain audit | **Deferred / unknown** | An explicit SLO/replay/campaign decision cannot be evaluated with declared 50/100/250/500-QPS scenarios and failure tests |
| Original 2M/day provenance | **Unsupported; further pursuit deferred** | New credible evidence would change a named decision; it remains excluded from sizing meanwhile |
| Exhaustive external caller/export discovery | **Deferred enumeration** | Identify the specific callers/pipeline needed for an actual migration slice or catalog/update contract; full retirement still needs its affected callers accounted for |
| Exact Insight-to-Searchia views export | **Deferred / unknown** | Preserving an enabled MostVisited/ranking contract requires the mapping; do not add synchronous Insight serving or block unrelated lexical foundation |
| Billing, self-service tenant UI and advanced placement | **Deferred; not foundation requirements** | Product/operating needs justify them; basic tenant/source provisioning, authorization/isolation and resource protection are already required by R04 |
| Perfect observed-production workload reconstruction | **Not the objective** | Only a named decision that cannot be resolved by qualification/scenario evidence can justify further collection |

Before reopening production logging discovery, record **the decision, how the missing evidence could change it, why qualification/scenario tests cannot resolve it, and the smallest evidence request**. Both conditions from R03 must hold: concrete decision dependence and insufficiency of the qualification model. Unknowns stay unknown; deferral is not confirmation, and is not permission to claim migration safety without necessary evidence.

## Multi-tenant SaaS acceptance

Core uses public canonical search/ingestion/snapshot contracts and tenant-scoped source ownership, with manual initial provisioning allowed. External connectors own customer databases, transports, native schema/event decoding and ordering translation. A second tenant with a different database, REST/webhooks, standalone items and multiple offers must require connector/config changes only. Include unversioned and snapshot-only sources and overlapping raw IDs across tenants in the [acceptance matrix](SAAS_BOUNDARY_REVIEW.md). Billing and elaborate UI remain deferred; tenant correctness does not.

## Current checkpoint

[Task 09](TASK09_EXECUTABLE_QUALIFICATION.md) is complete as a disposable P0 qualification spike with an overall **CONDITIONAL PASS**. The frozen Task 08 mapping and all 25 acceptance cases passed on OpenSearch 3.8.0; the measured product-search profiles sustained their requested rates through 500 QPS with zero request errors and met the current latency SLO. Task 05–08 remained unchanged because execution found no contract contradiction.

This evidence does not qualify the other retained primary operations, production-equivalent scale, replicas/multiple nodes, multi-pod scaling, soak or failure behavior, and it does not establish that the proposed three-node production sizing is sufficient. Legacy total/facet/depth and sort-input uncertainties remain adapter acceptance gates. No P1 or full replacement-readiness claim is made.

Task 10 subsequently freezes the [SaaS control-plane and dynamic-configuration contract](TASK10_SAAS_CONTROL_PLANE.md). Tenant/source configuration, safe ranking and rules, connector mappings, immutable rollout/rollback and rebuild-class changes are now explicit design boundaries. Concrete OpenAPI/configuration schemas, authorization/audit policy, configuration propagation failure tests and measured 1/10-pod scaling remain before implementation or production acceptance. No P1 implementation is claimed.

Task 11 freezes the [Search Runtime architecture and query execution contract](TASK11_SEARCH_RUNTIME.md). It defines one tenant/bundle/generation per request, the generic query stages, private OpenSearch boundary, multi-tenant placement, response and pagination semantics, and a minimum two-million-root-item qualification. Concrete OpenAPI and query-template artifacts, Task 05 legacy decisions, representative dataset/relevance fixtures and fixed-resource distributed qualification remain open. No P1 implementation or production capacity claim is made.

Task 12 freezes the [production data-plane and scaling contract](TASK12_PRODUCTION_DATA_PLANE.md). Accepted canonical state, receipt/journal and outbox commit together; generic projection/index workers build fenced generations, and OpenSearch remains rebuildable. Bulk/snapshot recovery, tenant fairness, shared/dedicated placement and failure handling are specified for a 100-tenant qualification. Platform datastore/topology selection, physical schemas/APIs, numerical visibility/rebuild/RPO/RTO targets and executable distributed recovery evidence remain open. No P1 implementation is claimed.

Task 13 now freezes the [platform storage ADR/logical model](TASK13_STORAGE_ARCHITECTURE.md) and [public canonical API semantics](TASK13_CANONICAL_API.md). PostgreSQL is selected for transactional truth/hot workflow state, object storage for large immutable artifacts/cold journal payloads, and OpenSearch for retrieval only. Single, bulk and snapshot mutations have explicit receipts, retries, fences, errors and isolation. Physical DDL, OpenAPI/JSON Schemas, exact limits, identity/KMS choices and measured storage/API/recovery SLOs remain before implementation. No P1 implementation is claimed.

Task 14 completes the [physical architecture and production qualification design](TASK14_PHYSICAL_ARCHITECTURE.md). It refines Task 13 into regional HA cells, tenant-bucket/shared/dedicated placement, fenced tenant movement, Kubernetes workload boundaries, database/object/search recovery, scaling and observability. The Task 14 readiness register distinguishes P0 design handoff from unexecuted production and legacy-migration gates. Numeric resources, provider/security/retention policies, implementation contracts and qualification acceptance remain open; no P1 implementation or production capacity is claimed.

## Final P0 handoff — Task 15

**Architecture sufficiently defined to begin P1; P0 design complete.** The [solo implementation handoff](TASK15_IMPLEMENTATION_HANDOFF.md) is the final readiness checkpoint. Earlier open physical schemas, machine contracts and limits are bounded implementation deliverables before their consuming paths, not a new theoretical architecture phase. Provider/security choices and measured capacity/recovery remain gates for the environment or release they affect. First code: tenant/source-authorized canonical item creation with one PostgreSQL transaction for state, receipt/journal and outbox. No production readiness, implementation execution or full Searchia retirement is claimed. Earlier role assignments are responsibilities of the single engineer, supported by Codex, rather than assumed team staffing.
