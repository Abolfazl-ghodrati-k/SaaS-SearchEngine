# SaaS boundary correction — R04

Governing requirement: the user's architecture correction in this conversation. TapsiShop is the first customer and evidence source, not the Core domain model. R04 supersedes earlier single-customer/tenant-deferral and customer-bus assumptions where they conflict. Minimal Tapsi backend change, per-operation qualification and deferred traffic discovery remain in force. No P1 implementation is authorized.

## Boundary

Customer source → customer/edge connector → **public authenticated ingestion API** → **canonical platform contract** → Core acceptance/projection/indexing.

Existing GeneralData/Catalog query contracts → Tapsi query compatibility adapters → public search API → Core retrieval. These query adapters and the ingestion connector have different responsibilities; neither makes Tapsi DTOs part of Core.

Core does not query customer databases, hold their database credentials, subscribe to customer topics/queues, parse CAP headers or handle customer event/type names. Connectors may do those things under customer authorization. Canonical ingestion/receipt/snapshot contracts work with REST/webhooks, database exports, event streams and batch files. An internal platform queue is an implementation detail, never a customer prerequisite.

Database-agnostic means independent of customer database technology/schema. The platform may still choose its own PostgreSQL persistence and OpenSearch retrieval implementation. Their private schemas and deployment choices do not become customer integration requirements.

## Decisions audited and revised

| ID | Previous decision / violation | Revised decision | Affected architecture areas |
|---|---|---|---|
| S01 | Core APIs and customer Kafka/RabbitMQ consumers share an acceptance entry point; P1 requires an existing-Kafka adapter | Customer-bus consumers live outside Core and push canonical requests through the public API. Internal work uses durable platform storage, optionally a platform-owned bus. | §§1–4, 6, 8, 22, 24, 27, 32, 33, 36–37 |
| S02 | One retrieval item is necessarily a sellable variant with a parent group | A canonical item is independently addressable; `group_id` is optional. Standalone SKUs and customer-specific ID structures are connector mappings. | §7, API examples and Task 06 |
| S03 | Task 06 source facts determine universal projection identity/cardinality | Task 06 is **FROZEN FOR DESIGN for the Tapsi connector only**. Optional groups and zero-to-many offers/commercial states are Core capabilities. No universal one-pricing/one-inventory constraint. | Task 06, readiness/decision records, §§7–8 |
| S04 | Every source must provide a monotonic domain version/checkpoint | Canonical sources declare an ordering mode. Support native monotonic versions, platform-revision CAS with connector refresh/reconciliation, and scoped snapshot publication. No fabricated source ordering or freshness. | §§8–9, 20, 22, canonical ingestion contract |
| S05 | Bootstrap may require Core access to an upstream export/database or its broker offsets | Connectors read approved sources and push canonical snapshot chunks/manifests and updates. Core rebuilds from its accepted projection/log. Source offsets remain connector-owned opaque coverage metadata. | §§8–9, 32, Task 06 |
| S06 | Tenant registration/management broadly deferred under the internal-consumer horizon | Multi-tenant identity, scoped credentials/source registration, authorization, isolation and resource limits are required from design. Manual provisioning is acceptable; billing/self-service/advanced placement remain deferred. | §§6, 22, 26, 36, R03 notes/readiness |
| S07 | Existing customer Kafka is assumed shared platform infrastructure | No customer broker is required. Platform-owned persistence/work queues are independently deployable. Optional internal Kafka must have platform ownership/security/SLOs and no customer schema semantics. | Stack, failure modes, capacity, diagrams |
| S08 | SQL/CAP/AggregateVersion mappings can leak through a generic event adapter into Core | Only canonical IDs, domains, operations, dedup IDs, declared versions and coverage cross the API. Mapping and source-specific recovery belong to the connector. | Task 06, canonical contract and migration plan |

## Minimum multi-tenant Core contract

Tenant identity comes from authenticated credentials; any payload tenant claim must match. Scope source registrations, item/group/offer/inventory IDs, event IDs, revisions, snapshots, tombstones, receipts, configs, search filters, caches and artifacts by tenant. A source may mutate only its registered entity/domain ownership. Raw source IDs need a stable collision-free mapping within tenant/source; Core does not infer their meaning. Shared databases/indexes require enforced tenant isolation, not merely an alias naming convention.

Provide minimum tenant/source provisioning, credential scope/revocation and bounded admission/storage/job budgets. Begin with manually configured tenants if appropriate; a second tenant must not require a Core code change. Test cross-tenant reads/writes, duplicate identifiers/event IDs, snapshot finalization, deletion, cache and operation-status access. Commercial billing and elaborate tenant UI remain outside this architecture correction.

## Architecture acceptance matrix

| Connector scenario | Canonical representation / protocol | Acceptance expectation |
|---|---|---|
| Tapsi source | Connector maps customer entities/CAP messages into items, optional groups, offers and commercial/inventory updates | Existing backend caller contracts remain intact; no Tapsi type or CAP parser in Core |
| Different customer: PostgreSQL/MySQL + REST/webhooks; standalone SKU with multiple sellers | `group_id=null`; stable `item_id`; distinct `offer_id` per seller/market; canonical HTTP mutations | Same Core schema/routes/workers, only connector mappings/configuration differ; price/stock/seller constraints match one eligible offer |
| Source with no monotonic version | Declared CAS/refresh-reconcile mode; stable dedup IDs, platform revisions and explicit coverage limits | No invented AggregateVersion requirement; stale-order guarantees are not overstated; reconciliation is part of connector operation |
| Snapshot-only source | Scoped canonical snapshot chunks/manifests and explicit complete/publish operation | No source bus, database connection or event consumer in Core; absence deletion only after valid complete publication |
| Two tenants reuse raw item/event IDs | Tenant-scoped identities/credentials and isolated projections, receipts and caches | No collision or cross-tenant effect; registration/mappings suffice without Core edits |

These are architecture/contract acceptance scenarios, not executed software tests. The revised model can express them; future implementation must pass them before claiming SaaS portability. See [canonical ingestion contract](CANONICAL_INGESTION_CONTRACT.md). Do not resume customer logging discovery or start P1 as part of this correction.
