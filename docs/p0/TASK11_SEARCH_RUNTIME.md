# Task 11 — Search Runtime Architecture and Query Execution Contract

**FROZEN FOR DESIGN — 2026-09-13.** This contract defines how accepted canonical projections and tenant configuration become a production search response. It uses the frozen Task 07 projection boundary, Task 08 index contract and Task 10 control-plane bundle. It does not implement the Search API or reopen those contracts.

## 1. Runtime boundary and invariants

```text
Client / compatibility adapter
             |
       Search API pod
 authenticate -> admit -> resolve immutable tenant bundle
             |
 normalize -> validate -> compile bounded logical plan
             |
 generation router -> OpenSearch query + aggregations
             |
 validate -> shape -> cache -> response

Canonical durable projection -> fenced index workers -> immutable index generation
Control plane -> validated immutable runtime bundle -> local data-plane cache
```

Search API pods are horizontally scalable and hold no correctness-critical local state. Durable canonical state remains the source of truth; OpenSearch is a rebuildable retrieval projection. Each request pins one tenant, configuration bundle and serving generation. A response cannot combine configuration, index mappings, facets, ranking rules or cursor state from different versions.

Core contains no customer names, native database fields, event names, transport headers or customer DTOs. Compatibility adapters translate existing caller contracts into the public Search API. Connector mappings translate customer sources into canonical ingestion. Neither boundary changes the generic query executor.

The following invariants are mandatory:

- authenticated tenant scope is present in every plan, cache key, cursor, engine query and response audit record;
- only registered logical fields, profiles, filters, facets and sorts can compile;
- price, seller, market, service area, validity and inventory constraints use one correlated nested-offer predicate;
- unpublished, tombstoned or nonsearchable items cannot be promoted into results;
- clients cannot supply raw OpenSearch DSL, scripts, physical indexes, routing or internal field names;
- bounded input, query-cost, timeout and result limits apply before engine execution;
- an engine timeout, partial shard result or stale generation is never reported as a complete successful response.

## 2. Search API contract

The public API is versioned, authenticated and tenant-scoped by credential. Exact HTTP route spelling is deferred to OpenAPI freeze; the semantic request and response are fixed here.

### 2.1 Request

| Field | Contract |
|---|---|
| `request_id` | Optional caller correlation ID; platform assigns one if absent. It is not an idempotency key. |
| `profile` | Required allow-listed tenant search profile or endpoint default. Resolves ranking, fields, facets, sorts and limits. |
| `query` | UTF-8 lexical query with configured normalization; empty-query behavior is profile-defined and bounded. |
| `filters` | Typed logical predicates over registered item, taxonomy, attribute and offer fields. Unknown, unauthorized or type-invalid predicates reject. |
| `facets` | Subset of facets exposed by the profile. Caller can request no facet or an allowed permitted set; arbitrary aggregation definitions reject. |
| `sort` | One named sort exposed by the profile. Default is the profile's relevance recipe. |
| `grouping` | Profile-allowed grouped or ungrouped mode. Caller cannot invent grouping keys. |
| `page` | Either bounded page/size or an opaque cursor, never both. Cursor use must match the original request fingerprint. |
| `context` | Typed allow-listed locale, channel, market, service area, currency and audience/experiment inputs. Values participate in authorization, eligibility and cache identity. |
| `include` | Allow-listed response fields and explanation level. Internal DSL, unrestricted score explanation and dependency manifests are not public. |

Canonical limits exist at the platform level and may be lowered per tenant/profile: query bytes/tokens, filter clauses, values per filter, requested facets and buckets, page size/depth, cursor count/lifetime, business-rule matches, engine timeout and total request deadline. Rejection is deterministic before OpenSearch when possible.

### 2.2 Response

| Field | Contract |
|---|---|
| `request_id` | Platform correlation ID. |
| `results` | Ordered canonical item summaries with stable item/group identity, selected eligible offer when requested, display fields and optional bounded score/rule metadata. |
| `page` | Returned count and either next cursor or page metadata according to the selected mode. |
| `totals` | Explicit `item_total` and, for grouped mode, `group_total`, each labeled exact or approximate. Raw Lucene hits never silently stand in for groups. |
| `facets` | Typed configured facet results with scope, ordering, missing behavior and exactness metadata. |
| `applied` | Search profile, configuration revision, index generation, query contract version, locale and experiment revision. |
| `timing` | Total server time and optional coarse stage timings suitable for operations, without leaking engine topology. |
| `warnings` | Machine-readable bounded notices such as approximate total or omitted optional facet. Required semantics cannot be silently omitted. |

Success requires all mandatory shards and response components under the profile's consistency policy. Errors distinguish invalid input, unauthorized scope, unsupported capability, cursor mismatch/expiry, admission limit, deadline, engine unavailable, partial engine response and internal failure. Compatibility adapters map these deliberately to legacy envelopes; Core does not imitate customer-specific error formats.

## 3. Query execution pipeline

1. **Authenticate and authorize.** Resolve tenant and permitted profiles/context. Reject tenant claims that disagree with credentials.
2. **Admission control.** Apply request-size, rate, concurrency and complexity ceilings before expensive work. Reserve tenant and global budgets.
3. **Resolve runtime bundle.** Read the active immutable bundle from the local versioned cache backed by the authoritative control-plane pointer. Pin its revision for the request.
4. **Normalize request.** Apply the bundle's versioned locale, identifier, query and synonym policy. Preserve the original query for audit under privacy rules.
5. **Validate logical semantics.** Type-check filters, facet/sort/grouping combinations, currency/scale, pagination mode and required context against the selected profile.
6. **Apply rules.** Resolve eligible pins, promotions, exclusions and experiment allocation using the bounded Task 10 rule grammar. Hard authorization, lifecycle and offer eligibility remain stronger than rules.
7. **Compile logical plan.** Produce a canonical plan with lexical clauses, hard filters, one eligible-offer predicate, aggregation scopes, ranking recipe, grouping and pagination. Compute a stable request/plan fingerprint.
8. **Resolve serving generation.** Atomically resolve the tenant placement manifest compatible with the pinned bundle. Verify mapping, analyzer, normalizer, grouping and ranking-input revisions.
9. **Cache lookup.** Use only a versioned key containing tenant, profile/bundle, generation, normalized request/context, rule/experiment revision and pagination identity. Cache is an optimization; misses do not change semantics.
10. **Execute OpenSearch request.** Translate the canonical plan through the engine adapter, apply deadlines/cancellation and collect engine response metadata. The API owns query semantics; OpenSearch receives no customer-native field names.
11. **Validate result.** Require expected generation and shard policy, check selected offer eligibility, total/facet contract and engine timeout/failure flags. A configurable promotion cannot bypass validation.
12. **Shape response.** Convert engine documents to the canonical response, merge valid pinned positions deterministically, emit applied revisions and create the next signed cursor when allowed.
13. **Observe and release.** Record bounded tenant/profile/plan metrics, result count, zero-result marker, latency and failure class; release budgets. Query text logging follows tenant privacy policy.

Every stage honors the overall deadline. The engine timeout is shorter than the API deadline so validation and serialization retain a bounded budget. Cancellation propagates to the engine client. Retries are disabled by default for nontrivial searches; any retry policy must fit the same deadline, retry only demonstrably safe transient failures and expose attempt counts. A timeout must not create unbounded overlapping engine work.

## 4. Ranking execution model

Ranking is lexical-first. The tenant profile compiles the Task 10 bounded declarative expression into an allow-listed engine plan. Initial candidates are produced by registered lexical fields using fixed analyzer versions. Structured filters and lifecycle constraints apply before scoring.

The base score may combine multi-field lexical relevance with bounded query/field boosts. Registered numeric signals use explicit missing behavior, normalization, saturation/decay and caps before weighted combination. Popularity, sales, freshness and margin are versioned asynchronous projection fields; the query path never calls a customer's database or service. Stable deterministic tie-break is always canonical `item_id` after the declared sort keys.

Business pins/promotions are evaluated under the same hard filters. Position conflicts resolve by explicit priority and rule ID. An unavailable result is removed rather than replaced with data from another offer. Pinned results count toward page size and cannot appear twice. Facet counts and totals describe the configured organic filtered set unless a profile explicitly labels a different promotion-count policy.

Same-offer price sort uses the minimum or maximum price of an offer satisfying the complete eligible-offer predicate. The identical predicate scopes item eligibility and eligible-offer facets. Separate nested queries that allow price from one offer and stock from another are forbidden and remain a hard qualification failure.

Arbitrary scripts, user expressions and customer code do not execute in OpenSearch. The compiler emits only versioned templates and bounded parameters. Later semantic/vector retrieval requires a separately versioned generation and qualification; it can add candidate production/fusion without weakening tenant, lifecycle, filter, offer, pagination or response contracts. Lexical fallback remains defined.

## 5. OpenSearch boundary

The OpenSearch adapter is a private port behind the canonical plan. It owns physical field names, index aliases, routing, query templates, PIT creation/closure, `search_after`, aggregation translation, timeout settings and response parsing. Public contracts expose none of these.

Index workers write complete Task 08 documents using external platform projection revisions. Writes target explicitly fenced generations, never an unverified wildcard alias. Serving manifests point to generations only after mapping/config compatibility, rebuild completeness, replay catch-up and acceptance checks pass. Old workers cannot publish or advance a newer generation.

The adapter rejects unexpected mappings or generation metadata at startup/load. Dynamic mappings are disabled. Only platform-approved plugins and analyzer profiles are allowed. Engine credentials grant the minimum tenant placement/index operations needed by the service role; customers receive no engine credentials.

The API treats OpenSearch as eventually consistent with the durable projection. Ingestion receipts distinguish accepted, indexed and visible. Search responses report the serving generation, not a false guarantee that every just-accepted mutation is visible. Strong read-after-write, if later offered, is a separate bounded API behavior backed by receipt/revision checks rather than an assumption about refresh timing.

Circuit breaking and bulkheads exist at API, engine-client and tenant levels. Connection pools have bounded total/per-route connections, acquisition timeout and metrics. Search and indexing budgets are separated where the topology permits. Engine overload produces admission/backpressure or explicit failure; the runtime does not build an unbounded in-memory queue.

## 6. Multi-tenant index and placement strategy

The logical contract supports two placement classes without changing Search Core:

| Placement | Use | Isolation and routing |
|---|---|---|
| Shared generation | Small/medium tenants with compatible mapping/analyzer profile | Every root query includes an authenticated tenant filter; deterministic tenant routing may reduce shard fan-out. `_id`, caches and cursors include tenant. Resource quotas and query admission prevent noisy-neighbor domination. |
| Dedicated generation | Large, regulated or high-load tenant | Separate index/data stream and optional node tier according to placement policy. The same document schema, query compiler and API apply; placement is control-plane metadata, not a customer code branch. |

One physical generation contains only tenants compatible with its schema/analyzer template. A tenant's generation change can migrate between placement classes through rebuild, validation and atomic manifest switch. Index names are platform-generated and never derived directly from untrusted tenant names.

Shard count, replica count, routing partitions and node allocation are operational outputs based on measured document/nested-offer size, query fan-out, update load, recovery objective and failure domains. Task 09's one-shard 100,000-item result does not select production topology. Avoid many tiny per-tenant shards; avoid placing a large tenant in a shared shard when its load or recovery time violates other tenants' budgets.

Tenant isolation must hold in shared and dedicated modes. Tests attempt cross-tenant filters, IDs, cursors, cache keys, facets, rule references, aliases and engine failures. Dedicated placement improves resource isolation but does not replace authorization.

## 7. Pagination, totals, grouping and facet semantics

### Ungrouped retrieval

Use PIT plus `search_after` for stable cursor traversal. The opaque signed cursor binds tenant, request fingerprint, profile/bundle revision, generation/PIT, sort values and expiry. Changing query, filters, facets, sort, grouping, context or tenant invalidates it. Cursors are bounded by lifetime and per-tenant/global budgets and are not transferable between generations.

Page-number/offset mode is allowed only to the profile's maximum depth. It provides the frozen snapshot semantics of its request, not live continuity across independent requests. Deep traversal uses cursor mode. Page size is capped globally and may be lowered by the tenant profile.

### Grouped retrieval

Groups use the Task 08 stable `group_key`, with singleton fallback for ungrouped items. Bounded collapse/offset is permitted for configured shallow pages. Exact `group_total` requires the qualified complete-key mechanism; an approximate cardinality must be labeled and cannot populate a legacy field that promises exactness. Arbitrary deep grouped `search_after` is unsupported until an executable design qualifies it.

### Facets and totals

Default item totals count root items matching lexical query and all hard filters before grouping. Facets use the configured conjunctive or disjunctive scope. A disjunctive facet removes only its own selected filter while retaining tenant, lifecycle, lexical and all other hard predicates. Nested offer facets count distinct eligible root items or explicitly labeled offer counts as configured; their predicate is the same correlated offer predicate.

Facet ordering, maximum buckets, missing bucket and exactness are declared by profile. Required facets fail the request when they cannot be computed under policy; optional facets may be omitted only with a machine-readable warning. Engine relations such as lower-bound totals and approximate cardinality are surfaced explicitly.

PIT consistency covers indexed state. Current commercial validation may remove stale/unavailable hits after retrieval; if enabled, the response must distinguish returned count from indexed total and cannot claim fresh global price ordering. The initial lexical contract prefers index-time bounded freshness rules and explicit snapshot semantics over an unbounded query-time customer lookup.

## 8. Caching and consistency

Eligible caches are normalized plan/result cache, small facet dictionary cache and resolved runtime-bundle cache. Keys include all semantic versions and tenant context. Cursor pages are normally not shared unless the full signed cursor identity is part of the key. Negative and zero-result caches use short bounded TTLs.

Configuration or generation publication changes the key namespace, so stale cache entries become unreachable without relying on deletion. Data changes use bounded TTL and optional tenant/generation revision invalidation according to the freshness contract. A cache hit undergoes the same tenant and bundle/generation checks as a miss. Local caches are disposable; a distributed cache cannot become the source of truth.

## 9. Horizontal scaling and failure behavior

Search API pods are identical and stateless. A load balancer may send any request to any healthy pod. Runtime bundles and serving manifests converge through ordered notification plus authoritative polling. Readiness requires access to the active bundle and compatible generation; a pod with stale or unverifiable state leaves rotation rather than serving mixed semantics.

Scaling pods does not imply proportional system throughput. Shared constraints include OpenSearch search coordination/data nodes, shard fan-out, connection limits, cache behavior, control-plane distribution, network and admission budgets. Autoscaling signals include admitted QPS, CPU, event-loop/runtime saturation, in-flight requests, queue/admission rejection, P95/P99 deadline margin and engine pool/heap/GC pressure. Tenant fairness applies before global saturation.

On OpenSearch partial failure, the request follows its profile's explicit partial-result policy; primary product search defaults to fail closed for required shards/facets. Pod loss can retry at the load balancer only within caller deadline and retry budget. Cursors remain valid if their PIT/generation is available; otherwise return explicit cursor expiry/unavailability. No pod-local session state is required.

## 10. Minimum two-million-product qualification contract

Production qualification must use **at least 2,000,000 root product/item documents**, plus representative nested offers, attributes, categories, groups and tombstones. Two million is a qualification floor supplied for this task, not a claim about measured Tapsi production size. Report both root and total Lucene documents and on-disk bytes.

Dataset parameters must include tenant count and skew, items/tenant, group ratio/size, offers/item distribution including multi-offer tails, inventory availability/freshness, attributes/item and cardinality, category depth, text language/length, popularity skew, tombstone ratio, index/update rates and source seed. Include at least one large dedicated tenant and many shared tenants with overlapping raw IDs.

Qualification uses the exact production-intended mapping, analyzers, runtime compiler, API serialization, security middleware and bounded pod resources. Lexical search is the critical path. Each primary operation/profile must sustain **at least 50 QPS on one API pod** while meeting its frozen latency and error SLO. Product-search profiles include lexical relevance, structured/nested offer filtering, same-offer price sort, facets, grouping and pagination. Also run mixed system load at 100, 250 and 500 QPS. Ten API pods must separately demonstrate at least 500 QPS under the same correctness/SLO gates; do not infer this from the one-pod run. Optional 1,000 QPS locates headroom/break point.

At minimum execute:

- cold process/page-cache declared separately from warmed steady state;
- cache disabled and realistic cache policy;
- shallow page, bounded offset and PIT/cursor continuation;
- common and rare terms, empty query, zero results, high/low-cardinality filters and worst permitted facets;
- grouped/ungrouped totals and exact/approximate labels;
- multi-tenant noisy-neighbor and fairness tests;
- concurrent canonical updates, tombstones, refresh, rebuild/catch-up and configuration activation/rollback;
- pod loss, node loss, replica recovery, shard relocation, connection pressure and controlled latency/fault injection;
- sustained soak long enough to expose heap/GC, cache and connection leaks.

Measure achieved/offered throughput, coordinated-omission-safe P50/P95/P99/max latency, timeout/error/partial-result rate, late launches, API CPU/RSS/runtime/GC, in-flight/admission queues, connection-pool acquisition/wait and network bytes, OpenSearch node CPU/RAM/heap/GC, query/request cache, search thread-pool active/queue/rejections, shard-level latency/fan-out/imbalance, indexing/merge/refresh pressure, disk I/O, segment count, replica/recovery behavior and per-tenant fairness.

Before load, rerun all Task 08 correctness cases and add cross-tenant, configuration-version, cursor-generation and promotion/eligibility cases. Any price/stock/seller cross-offer match is an immediate failure. Any tenant leak, mixed configuration response, lost/duplicated accepted update or obsolete-generation activation is an immediate failure.

A capacity verdict records hardware, pod limits, topology, shard/replica layout, dataset, workload mix, configuration hashes, raw results and saturation point. Passing 50 QPS on one pod does not declare a topology sufficient for availability, recovery or 500 QPS. Task 09 remains evidence for its 100,000-item local setup only.

## 11. Observability contract

Metrics carry tenant class/profile and bounded result labels, never unbounded query text or raw customer IDs. Required signals include stage latency, admission decisions, compiled-plan family, cache result, engine attempts/timeout/partial response, result/facet counts, zero results, bundle/generation revision, rule application, cursor errors and response size.

Distributed traces join API, engine request and optional cache using platform request ID. Audit logs record configuration/rule revision and privileged explanation access. Query analytics obey tenant retention, redaction and minimum-volume policies. Health distinguishes control-plane reachability, cached-bundle usability, engine readiness and degraded optional analytics.

## 12. Remaining P0 gates

1. Freeze concrete OpenAPI schemas, error taxonomy, limits, compatibility adapter mapping and privacy/redaction fields.
2. Resolve Task 05 grouped-total, facet, deep-page, sort-input and empty-envelope expectations for the affected legacy adapter.
3. Freeze the bounded ranking/query grammar, engine templates, cost model and supported analyzer registry as executable artifacts.
4. Select initial shared/dedicated placement criteria and candidate shard/replica topologies for measurement, without declaring them sufficient.
5. Build the two-million-item representative fixture specification and judged Persian relevance set.
6. Execute configuration-rollout, cross-tenant, failure/recovery and 1/10-pod qualification with fixed resources.
7. Define executable contracts and 50-QPS evidence for suggestion, store, recommendation and Catalog matching before claiming full replacement readiness.

## 13. Acceptance answer

Canonical data becomes a response through one generic, bounded pipeline driven by an immutable tenant runtime bundle and a compatible serving generation. Different customers vary configuration, connector mappings and placement metadata; they do not add Core branches. API pods can scale horizontally because correctness state, configuration publication and index generations are shared and fenced.

This is a frozen production-runtime design. The two-million-item and horizontal-scaling requirements are qualification gates, not results. No P1 implementation has started.
