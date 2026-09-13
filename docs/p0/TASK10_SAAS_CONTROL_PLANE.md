# Task 10 — SaaS Control Plane and Dynamic Configuration Contract

**FROZEN FOR DESIGN — 2026-09-13.** This contract defines the tenant-neutral control plane for the Search Platform. It builds on the frozen canonical ingestion/projection and search-index contracts without changing them. It is a P0 design artifact, not an admin application or P1 implementation.

## 1. Decision and boundary

The platform can onboard an ecommerce customer with different storage, transport, identifiers, offer cardinality and ranking policy through tenant configuration plus an external connector. Search Core contains no customer-name branch, source table/event parser or customer DTO.

```text
Customer admin / platform operator
              |
      Control Plane API
              |
 validate -> version -> approve -> publish -> audit
              |
 Immutable runtime bundle + generation intent
              |
 Search API / projection workers / ingestion admission

Customer sources -> external connector -> canonical ingestion API -> Core
```

The control plane owns desired configuration, validation, immutable versions, publication, rollback pointers, audit records, connector-facing mapping documents, rebuild requests and operational status. The data plane consumes signed or integrity-checked immutable runtime bundles and reports the active version. Search requests and canonical mutations never synchronously depend on the control-plane database.

Customer connectors own source credentials, database/broker clients, raw schema interpretation, source-to-canonical transforms and source-specific recovery. Core accepts only canonical contracts. The platform may host a connector runtime later, but that runtime remains outside Search Core and receives least-privilege tenant/source configuration.

## 2. Tenant configuration boundaries

Every configuration identity is scoped by `tenant_id`; source mappings are additionally scoped by `source_id`. Authentication establishes tenant and role. A payload tenant claim, when present, must match the credential. Runtime bundles, caches, audit rows, rollout state, synonyms, rules, cursors and rebuild operations carry tenant and configuration version.

| Object | Owner and scope | Key rules |
|---|---|---|
| Tenant | Platform operator; one tenant | Stable opaque ID, lifecycle, placement class, quotas and allowed capabilities. Display name never drives behavior. |
| Source registration | Tenant admin within granted limits | Source ID, canonical domain ownership, ordering/coverage mode, credentials reference and connector type. No raw secret appears in a runtime bundle. |
| Search configuration | Tenant search admin | Search profiles, exposed fields, facets, sorts, pagination and rules. References registered canonical fields only. |
| Catalog mapping | Tenant/source integration admin | Source-path to canonical-field transforms for a connector. It cannot add Core entity types or bypass canonical validation. |
| Ingestion policy | Tenant/source integration admin within platform ceilings | Batch/rate limits, allowed mutation modes, freshness declarations, reconciliation schedule and snapshot scopes. |
| Runtime bundle | Control plane compiler | Immutable normalized artifact consumed by data-plane components; includes hashes and all referenced versions. |

Overlapping raw IDs in two tenants or sources cannot collide. Authorization is checked at the service boundary and storage access layer. Tenant routing or an index alias is an optimization, not authorization. Platform ceilings always bound customer settings: configuration cannot disable tenant isolation, durability, idempotency, same-offer correlation, input limits or resource protection.

## 3. Configuration lifecycle

Configuration uses immutable positive revisions. A draft is edited against an explicit base revision. Validation compiles the complete effective configuration, resolves references, estimates impact and returns errors/warnings without publication. Publishing uses compare-and-set on the active pointer, records the actor/reason, and emits an idempotent internal activation intent.

States are `draft`, `validated`, `scheduled`, `activating`, `active`, `superseded`, `failed` and `revoked`. One revision is active per tenant/environment. Activation is atomic at the bundle pointer; requests pin the resolved bundle version at admission. A request never combines ranking from one revision with facets or limits from another.

Changes fall into three rollout classes:

| Class | Examples | Activation |
|---|---|---|
| Query-time | Weights, boosts, pins, facet order, page defaults within ceilings, enabled precompiled sorts | Compile and validate, warm caches, atomically switch the runtime pointer. No index rebuild. |
| Projection-compatible | A ranking signal already present but newly enabled; a stored field newly returned | Verify the active generation contains the required field and backfill state is complete before pointer switch. |
| Generation-breaking | Analyzer/tokenizer, indexed field type/scale, searchable/filterable/sortable capability, normalizer, taxonomy/grouping recipe | Build a new index generation from the durable canonical projection, validate and replay, then atomically switch the serving manifest. |

Rollback activates a previously validated compatible revision through the same process. If its mapping generation no longer exists, rollback first rebuilds or restores a compatible generation. Rollback is a new audited activation event; history is never rewritten. Failed rollout leaves the prior pointer active. Optional staged rollout uses deterministic request or audience allocation and records both bundle versions; stateful cursors remain pinned to their original bundle and generation.

Data-plane nodes watch an ordered activation stream and periodically poll the authoritative pointer. Cache keys include tenant, environment, bundle version, index generation and relevant request dimensions. Publication sends best-effort invalidation, but correctness does not rely on deletion: versioned keys and request pinning prevent stale/new mixtures. Nodes expose loaded version and reject a request if its required bundle cannot be loaded or verified; they do not silently fall back to another tenant or partial configuration.

Audit records contain actor/service identity, timestamp, tenant/environment, base/new revision, normalized diff, reason/ticket, validation result, approval, rollout/rollback events and artifact hashes. Secrets are referenced and redacted. Audit retention and export are platform policy.

## 4. Dynamic search configuration

### 4.1 Profiles and fields

A named search profile selects a query-field set, ranking expression, filters/facets, sorts, pagination policy, typo/synonym policy and business-rule set. An endpoint exposes only an allow-listed profile. The caller cannot submit OpenSearch DSL, physical fields, scripts, index names or arbitrary formulas.

Logical fields come from a platform registry. Built-ins include title, description, brand, category, identifiers, attributes and registered ranking signals. Tenant custom fields use namespaced keys and one declared type. Each field declares allowed capabilities: `searchable`, `filterable`, `facetable`, `sortable`, `returnable`; language/analyzer profile; multiplicity; null behavior; numeric scale/unit; and ingestion source. Capability changes that alter mappings are generation-breaking.

Analyzer configuration selects a platform-supported, versioned analyzer profile. Synonyms are tenant-scoped versioned sets with validation for cycles, size and expansion cost. Typo tolerance exposes bounded presets for edit distance, prefix length and expansion count. Arbitrary tokenizer/plugin installation is a platform release decision.

### 4.2 Ranking and business rules

Ranking is a bounded declarative expression compiled from an allow-listed grammar. Inputs are lexical score and registered numeric/boolean signals such as sales, freshness, margin, price and inventory confidence. Each signal defines direction, missing-value behavior, normalization, cap and provenance. Weights are finite bounded decimals; the compiler normalizes them when the profile declares percentage semantics.

Supported operators are weighted sum, field/query boost, bounded decay, saturation, conditional constant boost and deterministic tie-break. No uploaded code, regex script, native engine script or unrestricted expression is accepted. The compiled query has a cost estimate and clause ceiling.

Pins and promotions specify stable canonical item/group IDs, query matcher, audience/context constraints, position or bounded boost, validity interval, conflict priority and fallback when an item is unavailable. Hard tenant, lifecycle, authorization and same-offer eligibility filters still apply. A business rule cannot make an unpublished, tombstoned or ineligible item visible. Popularity and sales signals are asynchronous versioned inputs with defined age and missing behavior; Core never calls a customer system synchronously to obtain them.

### 4.3 Facets, sorts and pagination

Facet definitions reference registered facetable fields and declare type, display order, value/range ordering, size, missing bucket, conjunctive/disjunctive behavior and exact/approximate response contract. Nested offer facets reuse the same eligible-offer predicate as root filtering and price sorting. Configuration cannot request cross-offer combinations.

Sort definitions are named compiled recipes. Standard recipes include relevance, same-offer price ascending/descending, newest and registered best-selling signals. A custom recipe uses the bounded ranking grammar and a stable item ID tie-break. Missing values and offer selection are explicit. Arbitrary field names or scripts are rejected.

Pagination policy declares enabled modes, default/max page size, maximum offset depth, cursor lifetime and maximum active cursor budget. Cursor pagination pins tenant, profile revision, runtime bundle and index generation. Grouped pagination retains the frozen bounded-collapse constraints; configuration cannot promise unsupported deep grouped traversal or silently approximate exact totals.

## 5. Catalog mapping contract

A mapping document is connector-facing configuration, not a Core schema extension. It identifies connector schema version and maps source paths to canonical item/group/offer/inventory/category/image fields. Transform functions come from a versioned allow-list: rename, constant/default, type parse, enum lookup, unit/currency scale conversion, concatenate, split, conditional selection and stable ID composition. Complex customer logic uses a connector extension outside Core.

Each mapping declares required/optional source fields, target type/cardinality, null/absence behavior, unknown-enum handling, validation policy and sample fixtures. Custom attributes must first be registered with key, type, unit/scale, multiplicity and search capabilities. Unknown source fields are ignored or quarantined according to explicit connector policy; they never become dynamic OpenSearch fields. Unknown canonical fields reject.

Schema evolution creates a new mapping revision. Backward-compatible source additions can publish without rebuild when their targets already exist. Type, analyzer, scale, identity composition, hierarchy or capability changes require impact analysis and often a new generation or connector migration. Stable canonical identity mappings cannot be changed in place; use an explicit migration/reconciliation plan to avoid duplicates or resurrection.

Tapsi mappings such as `Product.Id`, CAP headers or `AggregateVersion` live only in its connector configuration/code. Another customer's `product_name`, REST webhook and multiple offers use the same canonical API and Core.

## 6. Ingestion configuration and API requirements

The public API surface is versioned and authenticated. Exact route spelling remains an implementation specification, but it must provide:

| Capability | Contract requirement |
|---|---|
| Canonical mutation/bulk API | Items, groups, offers, inventory and taxonomy; idempotency/event ID, domain ownership, incarnation and native-version or CAS preconditions; per-record results and durable receipt. |
| Snapshot API | Create scoped upload, submit hashed chunks/manifests, validate, complete/publish, abort and read status; explicit complete/partial coverage and generation fences. |
| Receipt/status API | Accepted/rejected/conflicted/indexed/visible state, canonical revisions, retry guidance and correlation IDs. |
| Configuration API | Draft/read/validate/diff/publish/schedule/rollback versions; retrieve runtime and connector mapping revisions according to role. |
| Search API | Select an allowed profile and named sort/facets; return applied configuration and generation versions; enforce tenant quotas and frozen offer correctness. |
| Operations API | Sync/reconciliation status, bounded error samples, dead-letter remediation, rebuild request/status/cancel where safe, health and freshness coverage. |
| Analytics API | Aggregated popular/zero-result queries, latency/result metrics and rule/ranking experiment outcomes with privacy, retention and minimum-volume controls. |

Push updates, bulk updates, snapshot-only sources and optional Kafka/RabbitMQ/webhook/database connectors all terminate at the same canonical mutation/snapshot APIs. Configuration declares one of the frozen source ordering modes: native monotonic domain version, platform-revision CAS with authoritative refresh/reconciliation, or fenced snapshot publication. It cannot claim ordering or freshness the source cannot establish.

Admission enforces platform and tenant ceilings for payload bytes, records/batch, offers/item, custom fields, query clauses, rates, concurrent snapshots/rebuilds and retained history. Responses distinguish synchronous validation from durable acceptance and later search visibility. Idempotency is tenant/source scoped. API evolution is additive within a major version; incompatible canonical or configuration changes use a new version with an overlap and migration policy.

## 7. Concurrency and horizontal scaling contract

API pods are stateless with respect to correctness. Durable receipts, entity/domain revisions, ownership, snapshot fences, work queues, configuration pointers and rollout state live in shared durable platform stores. Requests may reach any pod. Duplicate and out-of-order behavior follows Task 07; index writes use external platform projection revisions; rebuild workers are fenced by generation and job lease.

The requirement `one API pod >= 50 QPS` is an individual-operation qualification floor under declared pod resources. `10 pods >= 500 QPS` is a separate measured system acceptance target, not arithmetic proof. Qualification must distribute traffic, hold shared dependencies constant, measure load balance and connection budgets, and detect bottlenecks in OpenSearch, durable storage, queues, control-plane watchers and tenant admission. It must test pod loss, retries, concurrent writes, concurrent rebuilds and configuration rollout without double work, lost updates, stale activation or cross-tenant effects.

One logical mutation is accepted once using its idempotency key and preconditions. Workers claim durable jobs with leases and commit effects conditionally. Concurrent assemblers compare dependency revisions. Only the active fenced generation can advance serving readiness; an older rebuild cannot switch the alias or manifest. Control-plane publish uses optimistic concurrency, and every data-plane response reports the actually applied bundle.

Fairness uses tenant token buckets, concurrency limits, bounded queues and per-tenant storage/job budgets. A noisy tenant cannot consume another tenant's reserved capacity. Backpressure returns explicit retryable responses; it does not drop accepted durable work.

## 8. Admin panel capability map

| Area | Tenant admin capabilities | Guardrails / platform-only controls |
|---|---|---|
| Search | Manage profiles, field weights, boosts, synonym sets, typo presets and query rules; preview and compare draft results | Analyzer/plugin registry, clause/cost ceilings, hard eligibility/security filters |
| Fields | Map logical searchable/filterable/facetable/sortable/returnable capabilities and custom typed attributes | Canonical entity model, physical field names, safe types/scales and generation classification |
| Facets/sorts | Enable, order and configure declared facets and named sorts | Exactness contract, nested same-offer compiler, maximum buckets/depth |
| Pagination | Default/max page size, allowed offset/cursor modes within quota | Absolute ceilings, cursor integrity/lifetime and grouped-search limitations |
| Business rules | Time-bound pins, promotions, demotions and audience conditions; conflict preview | Lifecycle/availability enforcement, bounded grammar and audit approval |
| Catalog | Source mappings, enum/category lookups, optional fields, custom attributes and fixture validation | Identity migration controls, canonical validation and connector boundary |
| Ingestion | Select supported ordering mode, snapshot scopes, reconciliation schedule and view receipts/status | Ownership, idempotency, durability, rate/payload ceilings and secret management |
| Operations | Inspect freshness, sync history, failures and bounded samples; retry eligible failures; request/cancel rebuilds | Destructive recovery, placement, retention and emergency controls require platform role |
| Analytics | Popular searches, zero-result queries, latency/result trends and experiment reports | Privacy/redaction, retention, aggregation thresholds and raw-log access |
| Governance | Draft, validate, diff, schedule, publish and roll back; view audit history | Role separation, approval policy, immutable audit and platform ceilings |

Recommended roles are tenant viewer, search editor, integration editor, operator and tenant administrator, plus platform operator. Sensitive publish, identity mapping and complete-snapshot permissions can require separation of duties. The API, not the UI, enforces permissions and invariants.

## 9. Validation and acceptance matrix

Before a revision can activate, validation checks schema, references, permissions, cycles, unsupported fields/operators, finite ranges, query cost, mapping compatibility, required rebuild/backfill, fixture results and quota impact. A dry run compiles the exact runtime bundle. Search preview runs against a named nonproduction or shadow generation and returns an explanation of applied rules without exposing unsafe engine internals.

| Scenario | Required proof |
|---|---|
| Tapsi connector | Native schema/events remain outside Core; its mapping emits canonical entities and its query adapter selects tenant profiles without Tapsi conditions in Core. |
| Different REST/PostgreSQL customer | Standalone items, multiple seller offers, custom attributes and different ranking activate through source registration, mapping and search configuration only. |
| Same IDs across tenants | Search, receipts, mappings, caches, rules and rebuilds remain isolated. |
| Ranking-only rollout | In-flight requests stay on their pinned revision; new requests atomically receive the new bundle; rollback restores the prior behavior. |
| Analyzer/type change | Activation is blocked until a compatible generation is rebuilt, verified and switched; stale cursors cannot cross it. |
| Duplicate/out-of-order updates | Idempotency, native version/CAS rules and reconciliation behave identically through any API pod. |
| Concurrent rebuild/config publish | Fences prevent an obsolete worker or configuration from becoming active. |
| Ten-pod load | At least 500 QPS is measured with declared resources and shared-dependency saturation, correctness and fairness evidence; no linear assumption. |

## 10. Remaining P0 risks before implementation

1. Freeze concrete configuration and search OpenAPI schemas, error codes, payload/complexity ceilings and compatibility policy.
2. Select and benchmark the control-plane durable store, activation propagation mechanism and behavior during control-plane outage.
3. Define the allow-listed ranking DSL, normalization math, missing values and deterministic score/version explanation; build adversarial cost validation.
4. Pin analyzer/normalizer profiles, Persian synonym governance and which changes require rebuild versus reload.
5. Define connector mapping schema, secret delivery boundary, connector deployment/upgrade model and fixture-based conformance suite.
6. Freeze roles, approval policy, audit retention, privacy/redaction and regional placement requirements.
7. Specify quotas/fairness, noisy-neighbor tests, rebuild scheduling and configuration/artifact retention limits.
8. Execute configuration rollout/rollback, stale-node, cache, cursor, cross-tenant and concurrent rebuild tests.
9. Execute bounded-pod 1/10-pod scaling and shared-dependency qualification; Task 09's one-node local spike does not meet this gate.
10. Resolve the remaining operation contracts and Task 05 compatibility uncertainties before claiming complete replacement readiness.

## Final acceptance answer

**Yes at the frozen design boundary.** A new ecommerce customer with a different database and event system, standalone or grouped items, multiple sellers per SKU and different ranking requirements can onboard by registering a tenant/source, configuring canonical mappings and search behavior, and operating a connector that calls the public canonical APIs. Search Core requires no customer-specific modification.

That answer is an architecture acceptance result, not an implemented capability. The P0 risks above must be closed or explicitly accepted at their implementation gate before production onboarding. No P1 work starts with this freeze.
