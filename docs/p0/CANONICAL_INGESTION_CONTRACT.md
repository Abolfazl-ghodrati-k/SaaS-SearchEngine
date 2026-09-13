# Canonical SaaS ingestion contract — frozen design boundary

**FROZEN FOR DESIGN — Task 07, 2026-09-12.** R04 boundary correction validated through the [two-source end-to-end walkthrough](TASK07_CANONICAL_VALIDATION.md). The [durable projection boundary](INGESTION_PROJECTION_BOUNDARY.md) is normative alongside this document. This is a design contract, not implemented OpenAPI or an executed conformance suite. Customer-specific mappings are external connector behavior; [Task 06](CATALOG_UPDATE_CONTRACT.md) freezes only the Tapsi source-side mapping boundary.

## Entry points and responsibilities

Every customer connector pushes canonical HTTPS requests to public, authenticated, versioned platform APIs. Public does not mean anonymous. Core accepts no native customer broker messages or database rows. Tenant/source credentials authorize owned domains; they never contain permission to select arbitrary indexes or other tenants. Core validates schema/ownership, deduplicates, resolves the declared concurrency mode and durably commits accepted state/work before acknowledging acceptance. Accepted does not mean indexed or searchable.

Use canonical item/group/offer/inventory/category/image batch APIs and authorized canonical state/revision reads; snapshot creation/chunk submission/completion; operation/receipt status; and declared coverage/checkpoint submission. Core owns the accepted projection, tombstones, revisions and internal indexing work. Connectors own source reads, credentials, schema/event decoding, mapping, retries, cursor persistence, refresh/reconciliation and source-specific bootstrap coordination.

## Canonical model

| Object | Identity / semantics |
|---|---|
| Item | Opaque `item_id` scoped to tenant; independently searchable unit, with title, identifiers, typed attributes, categories, lifecycle and optional `group_id`. It may represent a standalone SKU, variant or another configured customer unit. No SimpleProduct/ConfigurableProduct type or mandatory hierarchy. |
| Group | Optional opaque `group_id` relating items for presentation/deduplication. Its absence is valid. It does not own offers or impose a customer parent-table schema. |
| Offer / commercial state | Zero or more stable `offer_id` records per item, with optional seller/source-party identity, market/channel, price/currency/unit, eligibility/validity and commercial status. Multiple sellers or offers for the same SKU are supported. A first connector may emit one offer without constraining Core cardinality. |
| Inventory state | Independent opaque inventory_id with availability, optional quantity/unit and coverage. An offer has zero or one incarnation-pinned inventory reference; several offers may share an explicitly authorized pool. Connector aggregates locations when needed; Core does not implicitly sum stock. Missing quantity is unknown, not zero; never cross-match sellers. |
| Source registration | Tenant-scoped `source_id`, stable ID mapping namespace, ownership per entity/domain, ordering mode and supported coverage/snapshot semantics. Multiple sources require declared nonconflicting ownership or connector-side resolution. |
| Mutation | `event_id`, `source_id`, entity type/ID, owned domain, operation, payload hash and optional version/precondition/coverage. ID and version metadata are canonical, not CAP or database metadata. |

Money is explicit currency plus integer amount in a declared currency/unit scale; connector conversion must be deterministic and checked. IRR/toman is a Tapsi connector/tenant policy, not a SaaS global constant. Price, stock and seller filters must select the same eligible offer/state association. Bound offers per indexed document operationally without imposing a universal one-offer domain rule; high fan-out may require a different internal projection without customer contract changes.

Use `group_id` as the canonical field name. The earlier draft's `product_group_id` becomes a connector/legacy translation concern where needed, not a second Core meaning. No mandatory SQL key types; connectors map integers, UUIDs or composite source keys into stable opaque strings without collisions.

## Mutation semantics and sources without versions

Common rules: deduplicate by `(tenant, source_id, event_id)` and payload hash; the same ID with different content is a conflict. One incoming customer event that fans out to multiple canonical mutations needs deterministic derived event IDs, not reuse of one ID with different payloads. A native transport message ID is not a source version. Register logical ownership independently of transport.

| Mode | Input and correctness contract |
|---|---|
| Monotonic source domain | `source_version` with a declared comparable sequence within entity/domain and source epoch. Lower is stale; equal/same content is idempotent; equal/different content conflicts. Full owned-domain replacements may supersede gaps; patches need the expected base. A version from one source aggregate must not order unrelated domains. |
| Platform-revision CAS + connector refresh/reconcile | Native `source_version` may be absent. Use stable event IDs and `expected_revision` returned by the platform for the owned domain. Connector serializes processing/refreshes authoritative current state and retries conflicts after re-reading/reconciling, not blindly replaying old partial payloads. CAS detects competing platform writes, **not** chronological truth of unversioned source events. Late webhook payloads alone cannot establish freshness; use authoritative refresh or a declared weaker ordering/coverage policy with reconciliation and stale-state suppression. |
| Snapshot publication | No per-entity monotonic source sequence is required. Stage a scoped manifest/chunks and atomically activate an internally ordered snapshot generation after verification. Serialize source publication or fence competing generations/streams. Later platform generation does not prove a later source observation; the connector must declare snapshot observation/coverage and serialize capture or refresh before publication. |

Core assigns its own monotonically increasing entity/domain revision and assembled item `projection_revision`; those versions protect internal writes in every mode. Source versions remain optional metadata under their registered mode. Do not turn receive timestamps, random epoch strings, CAP message IDs or a platform acceptance sequence into a claimed source order.

Deletes and publication state are explicit canonical operations. Unpublish normally changes visibility, not necessarily physical deletion. Retain tombstones/epoch fencing through the declared retry/replay window. Re-creation needs an explicit later accepted revision/incarnation policy; old snapshots or webhooks cannot silently resurrect a deleted entity. A partial update may mutate only an owned domain with a valid precondition. Metadata/price/stock sources with independent sequences cannot overwrite one another by comparing their unrelated versions.

## Bootstrap and freshness

1. Connector reads an authorized source database, API, export or file and maps it outside Core.
2. Create a tenant/source/domain-scoped snapshot operation with coverage/observation, expected manifest and explicit full-versus-partial semantics.
3. Push idempotent canonical chunks with hashes/counts. Stage until the declared manifest is complete; failed/interrupted uploads do not remove existing live data.
4. Complete and validate, then publish using a fenced platform snapshot generation. Absence may delete only within an explicitly complete authoritative scope; a filtered/partial export never implies global deletion.
5. Connector bridges concurrent updates using its native checkpoint where available, or serialized snapshot/refresh/reconciliation when not. It sends canonical operations and coverage claims through the API. Core does not read source offsets or call source storage to fill gaps.

Core reindexing uses its accepted projection and internal work history, independently of source database/broker availability. Platform snapshots are not automatically customer backups. No generic heartbeat proves complete source coverage: declared observation age/coverage controls freshness. A source unable to establish strict stock/price freshness can still ingest, but stale/unknown commercial claims must be labeled or suppressed according to the endpoint contract. No Core customer-database fallback is allowed.

## Customer-independence acceptance

Onboard a second tenant whose standalone SKU has at least two seller offers and whose PostgreSQL/MySQL-backed service supplies REST/webhooks, including an unversioned source variant. Its connector must use the same public APIs, canonical schema, mode handling and Core workers as Tapsi. Also exercise snapshot-only import, retry/conflict/removal and cross-tenant same-ID cases. Differences are connector/configuration only, not Core branches keyed on customer name, database or event bus. These checks are specified, not claimed passed.

## Task 07 frozen protocol details

Entity keys are `(tenant_id, entity_type, entity_id)`; source is an authority, not an implicit foreign-key namespace. Connectors map raw keys into collision-free canonical IDs. One lifecycle owner and one owner per writable domain are registered. References pin target incarnation. Offers reference one item; groups are optional; commercial and inventory state are separate domains on separate entities. Seller/market identity and item association cannot silently change within an offer incarnation.

An ordinary immutable mutation envelope includes schema version, event ID, source ID, entity type/ID, domain, operation, authority generation and scope epoch; tenant comes from authentication (a supplied tenant claim must match). Existing-entity writes carry incarnation. Native mode additionally supplies the registered source epoch/version. CAS writes and all patches supply expected domain revision; delete/recreate additionally require the current head revision. Creation requires expected head revision zero and no retained identity. A corrected or rebased request gets a new event ID. Receipts expose resulting head/domain revisions, incarnation, scope fences and accepted position; status distinguishes accepted state from indexed/visible state. These fields are canonical guards, never CAP or database headers.

Canonical mutation operations are `create`, `replace`, `patch`, `set_visibility`, `delete` and `recreate`. The earlier term upsert means create-if-never-seen or replace-current-incarnation subject to these explicit guards; it is not permission to resurrect. Full replacement removes omitted optional owned-domain fields. Patch uses a field mask: absent means unchanged, null clears only nullable fields, arrays replace as a unit, and foreign-domain/unknown fields reject. Duplicate receipts compare canonical request hashes; equal native versions compare normalized resulting domain state. Patches validate their base before semantic equality can be established; known receipt retries return their original result first.

Recreate allocates a new platform incarnation, begins unpublished and inherits neither payload nor references. Compact identity/version floors persist after content cleanup; head/domain/projection revisions do not reset. Domain creation in a new incarnation uses the returned revision floor, not an assumed zero. Ordinary updates to tombstones reject; unpublish does not delete. Item deletion suppresses dependent offers without destroying foreign-owned domains. Old item/offer/inventory references cannot attach to a recreated identity automatically.

Snapshot create captures scope epochs and mutation revisions. Complete/publish verifies manifests/references and atomically compares those tokens with live state; a concurrent accepted mutation causes conflict and requires connector refresh/rebase. Valid publication advances scope epochs, fencing pre-publication buffered writes. Absence removes only explicitly complete, owned lifecycle/domain scope; never another source's state. Publication is atomic durable acceptance within bounded admitted scopes, with eventual index visibility reported separately. Multiple scopes used for large catalogs do not imply atomic whole-catalog search visibility. See the projection boundary for transaction, fan-out, retention and recovery rules.

Source epochs change only through a controlled registered authority transition with fencing and reconciled baseline; an arbitrary new epoch string cannot bypass a tombstone or source-version floor. Unversioned sources still require authoritative refresh or explicit weaker observation guarantees. Core cannot deduce chronological truth from request arrival, CAS success or a later snapshot upload.

Task 07 freezes these semantics and the logical projection relations. Physical DDL, route spelling, concrete response schemas, payload limits and executable acceptance fixtures remain later specifications; no P1 implementation is authorized by this freeze.
