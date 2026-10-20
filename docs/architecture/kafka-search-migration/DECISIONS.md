# Decisions

## Approved by request

- Kafka is transport; PostgreSQL remains canonical.
- Ordinary catalog changes tolerate measured eventual consistency.
- Normal search cannot canonically reverify products/facets/snapshots.
- Security and generation authorization remain immediately authoritative.
- Retain existing durable publication and generation lifecycle.

## Pending audit choices

- Delivery: Debezium versus bounded existing-outbox publisher.
- Snapshot pagination integration and durable replay/tombstone strategy.

## External documentation findings

Pending actual version inspection and specific API questions.

## D01 — Bounded publisher over existing intents

Choose bounded outbox publisher instead of Debezium: source outbox is a mutable leased queue, rich dependencies use catalog_fanout, and generation SQL leases remain authoritative. Add transport evidence atomically to these intents rather than introducing a second canonical publication API. At-least-once broker delivery and idempotent existing handlers are required. No Kafka Connect service is needed for this choice (resource cost is zero, not an unmeasured deployed service).

## D02 — Keep authoritative authorization and generation checks

No control-plane cache until a reliable fail-closed invalidation protocol exists. Preserve tenant-wide authorized catalog semantics and source-bound cursor ownership. Release database connections during engine I/O, then recheck authority before returning.

## Documentation consulted

- Local uv.lock: SQLAlchemy 2.0.52, Psycopg 3.3.5, FastAPI 0.141.1, httpx 0.28.1; OpenSearch image 3.8.0. Kafka client absent initially.
- Context7 `/confluentinc/confluent-kafka-python`: Producer.produce queues asynchronously; callback executes via poll/flush; queue overflow raises BufferError. Broker acknowledgement must precede SQL delivery acknowledgement. Consumer automatic commits must be disabled; processing precedes explicit synchronous offset commit. ShareConsumer examples returned by retrieval do not apply to ordinary Consumer.
- Official Apache Kafka 4.1 Docker docs https://kafka.apache.org/41/getting-started/docker/ currently document official apache/kafka:4.1.2. Use pinned release and KRaft single-node development topology.

## D03 — Transport-gated execution and durable tombstones

In opt-in transport mode `compose.kafka-workers.yaml` replaces the projection worker with `events.publisher`, and `events.worker` consumes shared change events and invokes exact existing SQL work claims for fanout, projection and index intents. The existing indexer retains generation construction/rebuild/catch-up/validation/activation/rollback/cleanup and visibility, but does not claim ordinary index writes in Kafka mode. Those lifecycle operations enqueue index intents captured by the same trigger. This avoids two independent canonical publication or indexing systems.

Consumer offsets advance only after durable completed work or acknowledged DLQ plus retained SQL quarantine. Failed handling seeks the same partition offset; unexpected exceptions close the non-auto-commit consumer and replay on restart. SQL retry leases remain durable and authoritative. Event IDs persist across delivery retries. Kafka offsets never replace canonical/projection revisions or activation boundaries.

## D04 — Experimental snapshot serving contract

`SEARCH_INDEXED_ENABLED` is false by default. The POST path uses signed v3 cursors under 128 characters, PostgreSQL stores PIT ownership/boundaries only, and OpenSearch supplies membership, ranking, totals and exact enumerated facets. Nested facet buckets use reverse_nested root counts. Exact enumeration has explicit bucket/memory/time limits; requested facet presentation may be truncated with `complete=false`, while counts remain exact. Grouped pagination is explicitly unavailable in the experimental path pending its own proved algorithm; existing serving continues to support it. GET title search also has an opt-in directly indexed path. Authoritative registration, admission, generation and bounded operator-only suppression controls are checked before and after engine I/O, with zero database connections held during engine calls.

Context7 official OpenSearch documentation confirms `after_key` must be used for composite pagination and reverse_nested returns nested buckets to root document counts. Retrieval did not establish all parent-aggregation restrictions; real OpenSearch 3.8 execution is required before qualifying nested composite facets.

## 0081 — compact completed transport detail without losing replay identity

Retain a small immutable event seed on the original outbox/fanout/index intent.
It preserves the original event UUID, causal timestamps and timing scope after
completed Kafka detail is collected; reopening supported source work restores
that exact envelope before normal capture resets delivery. This extends source
provenance rather than introducing a second canonical mutation stream.

Collection remains source-first/event-second, tenant-scoped, lease fenced and
watermark guarded. Unresolved/deferred/failed work and unproved current visibility
remain durable. Use fixed UTC seed timestamps across session time zones. A
downgrade may remove redundant seeds only while identical live transport
provenance survives; it must refuse collected provenance loss. Isolated Docker
gates146/21 pass, including all17 new cases. Capacity, automatic maintenance and
noisy-tenant fairness still need separate evidence. Retained upgrade requires
explicit approval following automatic review rejection; source qualification does
not itself authorize that live schema change.

## D05 — Laptop-first SMB deployment and Phase3.5 boundary

The approved initial product serves small and medium businesses on one physical laptop with existing Compose services. Keep two API workers, pool3 each/overflow0 and shared1.5CPU/768MiB while measuring source improvements. PostgreSQL remains canonical and immediately authoritative; Kafka transports durable intents; OpenSearch serves the indexed projection. No additional nodes, cache service, placement system, ML or orchestration is introduced. Phase3.5 uses the three existing eligible5K catalogs plus bounded500-product checks. The five-tenant startup/medium-business fairness workload, controlled50K synthetic eligibility repair and simultaneous live indexing belong to Phase4A. Original400ms p95/800ms p99 engineering gates remain; any500ms pilot objective is separately labeled.

## D06 — Bounded exact facets in the existing durable PIT owner row

Facets represent full filtered fixed-PIT matches, including exact reverse-nested item counts, rather than a page's membership. Store only the bounded public buckets and completeness metadata in the existing immutable owned session. Nullable migration0083 adds a64KiB database bound; application encoding uses conservative room under both database and aggregate limits. Legacy/oversize/empty-facet cursors use existing exact recomputation. No global cache, result catalog or new lifecycle is introduced. Existing RLS, credential owner, generation/config/query/security/PIT/time bindings, both live authority checks, expiry and explicit release apply unchanged. Retention depends on focused correctness and controlled performance/resource evidence; this decision does not itself claim qualification.

D06 allocation refinement: conservatively bound JSON escaping/UTF-8 size before copying facet models or encoding JSON. A public response exceeding the storage bound falls back exactly without building a discarded cache copy. Database cap remains64KiB; conservative representation room and bounded bucket/character work protect request memory. This changes only the optional reuse decision, never response counts/completeness.
