# Task 13B — Public Canonical Ingestion API Contract

**FROZEN FOR DESIGN — 2026-09-13.** This semantic HTTP contract is the only ingestion boundary visible to connectors. It specializes the frozen Task 07 concurrency contract and Task 12 data plane. Route and field names below are normative for the first API major version; wire schemas/OpenAPI remain a final P0 artifact. No endpoint is implemented here.

Base path: `/v1`. JSON uses UTF-8 and snake_case. Large artifacts use platform-authorized object uploads plus canonical metadata APIs. All timestamps are RFC 3339 UTC. Opaque IDs are case-sensitive strings after declared normalization and have platform limits.

## 1. Authentication, authorization and common headers

Connectors use short-lived OAuth 2.0 client credentials or workload identity/mTLS mapped to one tenant principal and allowed sources/scopes. Long-lived customer secrets are held by a platform secret manager or the external connector, never in payloads, logs, runtime bundles or OpenSearch.

Required request context:

| Input | Meaning |
|---|---|
| `Authorization: Bearer …` | Authenticated connector/operator principal. Tenant is derived from claims. |
| `Content-Type: application/json` | Single and metadata APIs. Upload URLs declare their own media type. |
| `X-Request-Id` | Optional trace-safe caller correlation; platform assigns when absent. |
| `Idempotency-Key` | Required for operation creation and single mutation when `event_id` is not the sole operation identity; scoped by tenant, source, endpoint and API major. |

The payload may echo `tenant_id` only for defensive validation; if present it must equal the credential tenant. `source_id` is required and must be registered, active and authorized for the entity/domain/scope. A connector cannot select database partitions, OpenSearch indexes, physical generations or another tenant.

Transport TLS, credential rotation/revocation, IP/network policy and certificate requirements are deployment controls. Authentication failures produce no resource existence disclosure. Authorization decisions and privileged reads are audited.

## 2. Common mutation envelope

```json
{
  "schema_version": "1.0",
  "event_id": "source-stable-event-or-derived-id",
  "source_id": "catalog-source",
  "entity": {
    "type": "item",
    "id": "opaque-item-123",
    "incarnation": "inc-7"
  },
  "domain": "metadata",
  "operation": "patch",
  "authority_generation": 4,
  "scope_epoch": 12,
  "ordering": {
    "mode": "platform_cas",
    "expected_domain_revision": 91
  },
  "field_mask": ["title", "attributes"],
  "payload": {
    "title": "Canonical title",
    "attributes": []
  },
  "observed_at": "2026-09-13T09:00:00Z",
  "trace": {
    "connector_run_id": "opaque-run-42"
  }
}
```

Required semantics:

- `event_id` is stable for retry and unique within `(tenant, source)` for its retention promise. If one native event emits several mutations, the connector derives distinct deterministic IDs.
- entity types and domains come from the canonical registry. Items, groups, offers, inventory and categories are canonical; customer table/type names reject.
- `operation` is `create`, `replace`, `patch`, `set_visibility`, `delete` or `recreate`.
- existing-entity operations require current incarnation. Create requires expected head revision zero/no retained identity. Delete/recreate also supply `expected_head_revision`; recreate creates a new incarnation and starts unpublished.
- `replace` supplies the complete owned domain and removes omitted optional fields. `patch` requires a field mask and expected domain revision; absent means unchanged, null clears only nullable fields and arrays replace as a unit.
- `authority_generation` and `scope_epoch` must equal the registered current fences.
- native ordering supplies registered `source_epoch` and `source_version`; platform CAS supplies expected platform domain/head revision; snapshot publication uses its captured fences. Modes cannot be mixed or invented per request.
- `observed_at` is audit/freshness evidence under source policy, not ordering truth by itself.
- canonical money, typed attributes, references and coverage follow Tasks 07–08. Price and inventory remain separate canonical state connected by an authorized incarnation-pinned reference.

The server normalizes the request using the declared schema before hashing. The normalized hash includes every semantic field and excludes transport-only trace values explicitly declared nonsemantic. The API returns this hash so exact-retry behavior is inspectable.

## 3. Single Mutation API

### `POST /v1/canonical/mutations`

Accepts one common mutation envelope. Default maximum body, field, attribute, reference and payload sizes are platform ceilings with lower tenant limits; exact numeric ceilings are a remaining P0 decision. Oversize rejects before durable acceptance.

Successful new acceptance:

```json
{
  "request_id": "req_01",
  "receipt_id": "rcpt_01",
  "status": "accepted",
  "duplicate": false,
  "normalized_hash": "sha256:...",
  "entity": {"type": "item", "id": "opaque-item-123", "incarnation": "inc-7"},
  "result": {
    "head_revision": 105,
    "domain_revision": 92,
    "projection_revision": null,
    "scope_epoch": 12
  },
  "progress_url": "/v1/receipts/rcpt_01",
  "accepted_at": "2026-09-13T09:00:00Z"
}
```

HTTP `202 Accepted` means canonical state, receipt/journal and durable projection work committed. It does not mean projected, indexed or visible. A semantically valid operation that produces no change still returns an auditable terminal receipt with explicit `no_change`; it does not allocate work unnecessarily.

Validation occurs in this order: transport/schema bounds; authentication; tenant/source/authority; canonical type and field semantics; idempotency lookup; incarnation/scope fence; concurrency mode and revisions; references/invariants; transactional commit. A known event ID is checked before re-evaluating current revision so an exact retry returns its original result.

### Retry outcomes

| Case | HTTP and body |
|---|---|
| New mutation accepted | `202`, new receipt, `duplicate=false`. |
| Exact retry after accepted result | `200`, original receipt/result, `duplicate=true`; no revision or work side effect. |
| Exact retry while original is durably processing | `202`, same receipt and status, `duplicate=true`; caller polls. |
| Same key/event ID, different normalized content | `409 IDEMPOTENCY_CONFLICT`; original receipt/hash reference plus received hash; never apply second body. |
| Older registered native version | `409 STALE_SOURCE_VERSION`; current version/epoch where authorized, nonretryable without source refresh/newer state. |
| Equal native version, same normalized resulting state | Original/no-change idempotent result according to receipt/state proof. |
| Equal native version, different state | `409 SOURCE_VERSION_CONFLICT`; operator-visible invariant failure. |
| CAS expected revision mismatch | `409 REVISION_CONFLICT`; current platform revision and refresh guidance. |
| Tombstoned identity ordinary update | `409 ENTITY_TOMBSTONED`; explicit recreate workflow required. |

Retries after transport uncertainty reuse the same event/idempotency key and identical body. A corrected or rebased mutation gets a new event ID/key. Client-generated retries must respect `Retry-After`, exponential backoff and jitter for retryable failures. The server never advises blind retry for concurrency conflicts.

## 4. Receipt lifecycle

### `GET /v1/receipts/{receipt_id}`

Returns a tenant/source-authorized receipt:

```json
{
  "receipt_id": "rcpt_01",
  "event_id": "source-event-9",
  "source_id": "catalog-source",
  "normalized_hash": "sha256:...",
  "acceptance": "accepted",
  "projection": {"status": "complete", "revision": 140, "completed_at": "..."},
  "indexing": {
    "status": "visible",
    "required_generations": ["gen-18"],
    "completed_generations": ["gen-18"],
    "visible_at": "..."
  },
  "result": {"head_revision": 105, "domain_revision": 92, "incarnation": "inc-7"},
  "error": null
}
```

Acceptance states are `accepted`, `rejected` and `conflicted`. Post-acceptance projection/indexing states are `pending`, `processing`, `retry_wait`, `complete`, `visible`, `quarantined` and `superseded`. An accepted receipt never changes to rejected. Later projection/index failure appears in its progress, preserving the accepted canonical mutation.

Receipts are immutable in identity/request/outcome and append status transitions with actor/time/reason. Current summarized progress may update conditionally. Reads are tenant-scoped and retained at least through the promised retry/idempotency period; required compact identity and hash outcome may outlive detailed payload.

Bulk/snapshot operation status links aggregate receipts but never replaces them as mutation evidence.

## 5. Bulk Mutation API

Bulk mutation is an asynchronous resumable operation for independent canonical mutations. It is not an atomic catalog replacement and absence has no delete meaning.

### Lifecycle

1. `POST /v1/canonical/bulk-operations` creates an operation with source, schema/mapping revision, expected counts/bytes when known, compression/content format and optional declared atomic groups. Returns `201`, operation ID, limits and scoped upload/chunk instructions.
2. `PUT /v1/canonical/bulk-operations/{id}/chunks/{ordinal}` registers or uploads a bounded chunk with checksum, record count and byte count. Direct object upload may use a short-lived URL; the API must confirm metadata/checksum afterward.
3. `POST /v1/canonical/bulk-operations/{id}:validate` seals the submitted manifest and starts validation. Missing ordinals/checksum mismatches reject validation without processing records.
4. `POST /v1/canonical/bulk-operations/{id}:commit` starts canonical acceptance of valid records after validation. Repeating with the same operation revision is idempotent.
5. `GET /v1/canonical/bulk-operations/{id}` returns lifecycle, per-stage counts, checkpoint, error artifact and retryable partitions.
6. `POST /v1/canonical/bulk-operations/{id}:abort` aborts only before commit; accepted records are never rolled back by abort.

States: `created`, `uploading`, `uploaded`, `validating`, `validation_failed`, `validated`, `committing`, `completed`, `completed_with_errors`, `failed`, `aborted`, `expired`.

Chunks are immutable by `(operation, ordinal, checksum)`. Exact resend returns existing state; different bytes for the ordinal conflict. The server records record-level deterministic IDs and offsets. Validation errors are bounded inline and fully available through a protected error artifact.

During commit, every record follows single-mutation idempotency/concurrency rules and commits independently or within an explicitly bounded atomic group. Outcomes are accepted, exact duplicate, rejected or conflicted. One bad record does not roll back unrelated records. Checkpoints identify the highest completely processed chunk plus exceptional record offsets; resume reprocesses safely using stable event IDs.

HTTP acceptance of create/chunk/validate/commit means the requested workflow transition is durable, not that all records are visible. Quota/overload can pause work with progress intact. The connector must not generate new IDs merely because a poll or upload response was lost.

## 6. Snapshot API

Snapshot ingestion stages a declared authoritative view and applies absence only within an explicitly complete owned scope.

### Lifecycle

1. `POST /v1/canonical/snapshots` supplies source, canonical entity/domain scopes, complete/partial coverage, mapping/schema revision, observation metadata, expected manifest and ordering mode. The service captures scope epochs/mutation revisions and returns `201` with snapshot ID and fences.
2. `PUT /v1/canonical/snapshots/{id}/chunks/{ordinal}` uploads immutable hashed chunks as for bulk.
3. `POST /v1/canonical/snapshots/{id}:validate` seals the manifest and validates counts, checksums, ownership, IDs, references, versions/incarnations and coverage. No live mutation occurs.
4. `POST /v1/canonical/snapshots/{id}:publish` compares captured fences atomically and publishes one admitted scope. Complete owned-scope absence creates canonical clears/tombstones; partial scope never deletes absent state.
5. `GET /v1/canonical/snapshots/{id}` reports upload, validation, publication, projection/indexing and visible progress by scope.
6. `POST /v1/canonical/snapshots/{id}:abort` discards unpublished staging. Published state cannot be undone by abort; use later canonical mutations or a new snapshot.

States: `created`, `uploading`, `uploaded`, `validating`, `validation_failed`, `validated`, `publishing`, `published`, `projecting`, `indexed`, `visible`, `publication_conflict`, `failed`, `aborted`, `expired`.

Publication is atomic in durable accepted state only within each bounded admitted scope. If any captured scope epoch/mutation revision changed, publication returns `409 SNAPSHOT_FENCE_CONFLICT` with affected scopes and no partial live activation for that scope. The connector refreshes/rebases or creates a new snapshot; it does not force overwrite.

After publication the scope epoch advances. Buffered incremental writes carrying the old epoch reject until the connector completes handoff and rebases. Published canonical changes then project/index asynchronously; cross-scope search visibility is not advertised as an atomic whole-catalog switch unless a separately qualified serving-generation workflow provides it.

Interrupted upload/validation resumes by manifest/chunk status. Interrupted publication has one durable operation ID and terminal receipt: polling reveals whether it committed. Retrying publish with the same state is idempotent. Failed validation or missing/corrupt artifacts leave live state unchanged.

## 7. Read and reconciliation APIs

Connectors need authorized canonical reads to perform CAS refresh/reconciliation without database access:

- `GET /v1/canonical/entities/{type}/{id}` returns current head/incarnation and only domains the source may read, with platform/native revisions and references;
- `POST /v1/canonical/entities:batch-get` provides a bounded equivalent;
- `GET /v1/canonical/scopes/{scope_id}/checkpoint` returns current scope epoch/mutation revision, declared coverage and accepted/projected/indexed watermarks;
- operation/receipt list APIs support bounded time/cursor filters for the caller's tenant/source;
- reconciliation report creation compares an uploaded scoped manifest of IDs/hashes/revisions to current authorized canonical state without exporting another source's domains.

Reads are paginated, rate-limited and audit logged. They expose canonical state and revisions, never internal database rows, journal global sequences, object keys, OpenSearch documents or another source's protected fields.

## 8. Error envelope and taxonomy

All non-success responses use:

```json
{
  "request_id": "req_01",
  "error": {
    "code": "REVISION_CONFLICT",
    "message": "Mutation precondition did not match current canonical revision.",
    "retryable": false,
    "retry_after_ms": null,
    "field_errors": [],
    "details": {"expected_revision": 91, "current_revision": 92},
    "operation_id": null,
    "receipt_id": null
  }
}
```

Messages/details are safe and bounded. Stack traces, SQL, index names, secrets and cross-tenant existence never appear. Field errors use canonical JSON pointers and codes.

| HTTP | Code | Retry | Meaning / operator visibility |
|---:|---|---|---|
| 400 | `INVALID_REQUEST` | No | Malformed JSON, conflicting pagination/workflow fields or invalid envelope. Sampled tenant audit. |
| 400 | `SCHEMA_VALIDATION_FAILED` | No after unchanged body | Canonical type/field/scale/reference syntax invalid; bounded field errors and bulk artifact. |
| 401 | `AUTHENTICATION_FAILED` | Only after credential refresh | Missing/invalid/expired identity; security audit without resource disclosure. |
| 403 | `AUTHORIZATION_FAILED` | No until permissions change | Tenant/source/domain/scope denied; mandatory security audit and alert on suspicious repetition. |
| 404 | `RESOURCE_NOT_FOUND` | No | Authorized resource absent; unauthorized resources remain indistinguishable according to policy. |
| 409 | `IDEMPOTENCY_CONFLICT` | No with same key | Same key/event ID, different normalized content; high-severity connector audit. |
| 409 | `STALE_SOURCE_VERSION` | No; send newer refreshed state | Native version older than accepted floor. Operational metric. |
| 409 | `SOURCE_VERSION_CONFLICT` | No | Equal native version with different state. Connector invariant alert. |
| 409 | `REVISION_CONFLICT` | After authoritative refresh/rebase with new event ID | Platform CAS/head mismatch. Expected operational conflict metric. |
| 409 | `INCARNATION_CONFLICT` | After refresh/rebind | Reference/update targets wrong incarnation. |
| 409 | `ENTITY_TOMBSTONED` | Only explicit recreate | Ordinary update cannot resurrect. |
| 409 | `SCOPE_FENCE_CONFLICT` | After checkpoint refresh | Incremental mutation carries obsolete scope epoch. |
| 409 | `SNAPSHOT_FENCE_CONFLICT` | Create/rebase new snapshot | Concurrent accepted changes invalidate captured publication boundary. |
| 409 | `INVALID_OPERATION_STATE` | Poll/refresh workflow | Requested bulk/snapshot transition is not valid from current state. |
| 413 | `PAYLOAD_TOO_LARGE` | Split according to returned limits | Request/chunk/document exceeds hard ceiling. Metric and bounded audit. |
| 422 | `CANONICAL_INVARIANT_FAILED` | Correct data/mapping | Cross-entity/domain invariant failed. Quarantine/operator visibility when asynchronous. |
| 429 | `QUOTA_EXCEEDED` | When quota window resets | Tenant/source contractual rate/storage/concurrency budget. `Retry-After` if temporal. |
| 429 | `TEMPORARY_OVERLOAD` | Yes with backoff/jitter | Platform admission protects durable dependencies before acceptance. `Retry-After` required. |
| 500 | `INTERNAL_FAILURE` | Yes only with identical ID/body after backoff | Unknown pre-commit result; poll receipt/operation first when ID known. Incident telemetry. |
| 503 | `DURABILITY_UNAVAILABLE` | Yes with backoff | Transactional truth cannot guarantee acknowledgement; fail closed. Critical alert. |
| 503 | `DEPENDENCY_UNAVAILABLE` | Yes according to operation | Object/work dependency unavailable; live canonical state remains protected. |

An exact duplicate is a successful response, not an error. A no-change mutation is successful and explicit. For asynchronous failure after acceptance, the receipt/operation remains accepted and exposes `quarantined` or `failed` progress with a safe error code; the original HTTP response is not rewritten.

## 9. Concurrency and lifecycle state machine

```mermaid
stateDiagram-v2
    [*] --> NeverSeen
    NeverSeen --> Active: create with head=0
    Active --> Active: replace/patch/domain update
    Active --> Unpublished: set_visibility false
    Unpublished --> Active: set_visibility true
    Active --> Tombstoned: delete with current head/incarnation
    Unpublished --> Tombstoned: delete with current head/incarnation
    Tombstoned --> NewIncarnationUnpublished: recreate with current head floor
    NewIncarnationUnpublished --> Active: populate domains and publish
```

Platform head/domain/projection revisions are positive monotonic 64-bit values with controlled rollover before exhaustion. They never reset on deletion or recreate. References pin target incarnation. Domain sources have independent revision/version comparisons; a price version cannot order inventory or metadata.

### Correctness rules

1. A unique receipt insert plus conditional state update prevents duplicate side effects.
2. Known exact receipt retries return original results before current-state preconditions are re-evaluated.
3. Native version comparison is only within registered `(tenant, source, authority generation, entity incarnation, domain, source epoch)`.
4. CAS patches compare expected platform domain revision; lifecycle and recreate compare expected head revision.
5. Scope epoch fences reject buffered writes crossing snapshot publication.
6. Every accepted change allocates its platform revision and outbox work in the same transaction.
7. Projection reads compare dependency revisions before committing a full document; OpenSearch external revisioning prevents stale index overwrite.
8. Tombstone and native/platform floors persist for the retry/replay period. Ordinary update cannot recreate.
9. A connector resolving conflict refreshes canonical/source truth and sends corrected normalized content with a new event ID. Reusing the old ID with changed content is always an idempotency conflict.
10. Receive timestamp, HTTP arrival order, broker offset from another domain and random epoch are never used as universal ordering.

Two concurrent valid writers to the same owned domain cannot both apply against one expected revision: one commits and the other receives `REVISION_CONFLICT`. Two sources cannot own the same domain/scope unless a registered resolution policy assigns a single canonical authority before Core; Core does not implement customer-specific merge logic.

## 10. Limits and API evolution

The API advertises effective tenant limits on operation creation and through a read-only capabilities endpoint. Platform hard ceilings cannot be raised by tenant configuration. Limits cover request/chunk bytes, records, attributes, references, offers/item, field depth/string length, outstanding operations, upload retention, concurrent validation/publication/rebuild work and rates.

Major API/schema versions coexist for a declared migration window. Minor evolution is additive: connectors ignore documented unknown response fields but unknown mutation fields reject under the selected schema to prevent silent loss. Mapping/configuration revisions are immutable and recorded on bulk/snapshot operations. A schema version cannot change after upload begins.

Deprecation includes discovery, telemetry, deadline and explicit tenant/source migration state. Core canonical meaning cannot change based on customer identity. A new customer model must map into existing canonical types or drive a deliberate platform-wide versioned contract extension.

## 11. Executable acceptance preparation

### Lifecycle scenarios

1. Create standalone item with no group/offers, then add metadata.
2. Add two seller offers and separate inventory; update price and inventory independently.
3. Update metadata while price update races; both owned domains survive.
4. Unpublish and verify later accepted state is not searchable after visibility completion.
5. Delete and prove ordinary retries/old references cannot resurrect.
6. Recreate with a new incarnation, explicitly rebind dependencies and publish.

### Reliability scenarios

1. Exact retry before/after response loss returns one receipt/revision/work item.
2. Same key with changed body returns `IDEMPOTENCY_CONFLICT`.
3. Lower/equal-conflicting native versions reject; equal-identical is idempotent.
4. Two CAS writers race; exactly one commits and the loser receives current revision.
5. Old-incarnation update and reference reject after recreate.
6. Interrupt bulk during upload, validation and commit; resume without lost/duplicate side effects and retain per-record outcomes.
7. Corrupt/miss snapshot chunk; validation fails with live state unchanged.
8. Mutate a scope during snapshot staging; publish conflicts atomically and applies no absence deletion.
9. Lose HTTP response during publish; repeated publish/poll proves exactly one committed publication.
10. Fail dispatcher/broker, projection worker and indexer in turn; outbox/leases recover and receipt progresses without duplicate canonical change.
11. Reuse raw entity/event IDs across tenants; no read, receipt, dedup, scope or artifact collision.
12. Attempt cross-tenant/source/domain API and object-upload access; deny without information leakage and audit it.

### Performance and scaling measurements

Use Task 12's minimum two-million-root-item, 100-tenant dataset and one-million-record operation. Capture:

- mutation accepted throughput and P50/P95/P99 commit latency by operation/domain, payload size and hot-key skew;
- idempotency lookup/conflict rate, database lock wait/deadlock/transaction retry, connections, WAL bytes, replication lag, CPU, memory, I/O and vacuum/index growth;
- upload bandwidth, chunk validation throughput/latency, error-artifact size, snapshot publish transaction time and scope limits;
- journal/receipt/outbox rows and bytes per mutation, archive throughput/compression ratio, object request/byte cost and retention growth;
- projection documents/second, CPU/RSS, canonical reads, fan-out, oldest/P50/P95 lag and retry/dead-letter rate;
- index documents/bytes per second, bulk latency/rejections, accepted-to-indexed/visible lag, merges/refresh/segments and search impact;
- full rebuild scan/index/catch-up time, checkpoint recovery, additional storage, concurrent-update correctness and rollback retention cost;
- writer/database failover, PITR/restore, archive replay and complete OpenSearch rebuild RPO/RTO evidence;
- per-tenant fairness under noisy-neighbor ingestion and concurrent snapshots.

Test bounded single-node/store capacity, HA failover and tenant-placement sharding separately. Do not infer linear API/worker/database/OpenSearch scaling. Freeze numerical ingestion, visibility, rebuild, RPO/RTO and retention objectives only after results and business tiers are approved.

## 12. Remaining P0 gates

1. Publish machine-valid OpenAPI and JSON Schemas with exact primitive formats, enum registry, examples and compatibility tests.
2. Freeze physical PostgreSQL DDL/migrations and validate constraints/index plans with representative data.
3. Set measured payload/chunk/scope/rate/concurrency ceilings and receipt/artifact retention.
4. Select identity provider, OAuth/mTLS claims, roles/scopes, KMS/secret ownership and audit retention.
5. Select object-storage upload/checksum/encryption/versioning conventions and test orphan/lifecycle reconciliation.
6. Set numerical commit, accepted-to-visible, rebuild, availability, RPO/RTO and fairness SLOs.
7. Execute the lifecycle, reliability, isolation, two-million-item/100-tenant performance and disaster-recovery scenarios.

## Acceptance answer

**Yes at the frozen contract level.** A customer with any database, API style, event mechanism, catalog structure or supported scale profile can integrate by running/configuring a connector that emits these canonical mutations and snapshots. PostgreSQL, object storage, projection workers and OpenSearch are private platform choices. No customer-native semantics enter Core.

Predictable performance and recovery depend on enforcing advertised limits, tenant placement and service-tier SLOs, then passing the qualification plan. Those numerical claims are not yet proven. No P1 implementation has started.
