# Task 06 — TapsiShop source-side integration contract

**FROZEN FOR DESIGN — Tapsi connector only.** Scope corrected under R04 at the user's direction. This is not the canonical SaaS domain contract. The source-specific entities/cardinality/mappings below are supplied by the user's architecture correction; this workspace does not claim an independent SQL schema/event implementation audit or invent missing source guarantees. Keep unresolved mechanics explicit without reopening traffic discovery.

## External connector boundary

Tapsi SQL Server tables, `Product`, `SimpleProduct`, `ConfigurableProduct`, `ProductPricing`, `InventoryItem`, CAP headers, `AggregateVersion` and concrete Catalog event names terminate in the Tapsi connector. That connector may read approved source APIs/exports/database snapshots or consume existing CAP/broker events, then push public canonical ingestion/snapshot APIs. Core has no source database credentials, SQL queries, CAP handlers or customer event-bus dependency.

| Tapsi input / behavior | Canonical output | Connector obligation |
|---|---|---|
| `Product.Id` | Opaque `item_id` | Stable, collision-free tenant/source mapping; no universal Core SQL-key type |
| `SimpleProduct.ParentProductId` | Optional `group_id` | Map when meaningful; other items/customers may have no group |
| `VendorId` | Canonical seller/source-party identity | Scope and map identity; preserve the correct offer/market relationship |
| `ProductPricing` | Pricing/commercial state associated with a canonical offer/item scope | Explicit currency/amount/unit conversion, validity and stable commercial identity; no table-shaped Core entity |
| `InventoryItem` | Scoped canonical inventory state | Map availability/quantity and correct item/offer/pool association; never borrow another seller's inventory |
| `AggregateVersion` | Optional canonical `source_version` when its scope supports the declared monotonic mode | Verify entity/domain/epoch semantics; do not compare unrelated aggregate versions or assume a version covers pricing/inventory if it does not |
| `cap-msg-id` | Canonical `event_id` | Preserve retry identity; derive stable per-entity/domain operation suffixes for fan-out. A dedup ID is not a source ordering sequence |
| Publish/unpublish/update/remove events | Canonical upsert, visibility-state update, domain update or deletion | Decode concrete events externally; distinguish unpublication from removal and enforce source/domain ownership |
| Approved source snapshot/export/API/database read | Canonical snapshot manifests/chunks/completion and subsequent updates | Own source reads, checkpoint persistence, mapping, catch-up and reconciliation outside Core |

The Tapsi constraint **one Product → at most one ProductPricing + one InventoryItem** is a source-side V1 mapping fact supplied by the user, not a SaaS cardinality rule. The connector may emit one offer/commercial state in that case. Core still supports optional groups, standalone items, multiple seller offers and alternative inventory identity models without modifications.

## Frozen scope and unresolved mechanics

Freeze this mapping boundary for connector design. Exact source version coverage, partial/full update details, money/stock units, CAP redelivery behavior, deletion/recreation and snapshot/change handoff must be checked during connector implementation/acceptance where material. None is converted into a fabricated canonical guarantee. If native monotonic versions or a replayable handoff are unavailable, select the canonical CAS/refresh-reconcile or snapshot-publication mode and expose its coverage limits.

Source-side corrections remain local to the connector wherever practical. Existing GeneralData/Catalog query abstractions and hydration remain independently preserved by their query compatibility adapters. Those query contracts do not dictate ingestion schema or Core entity types.

## Core acceptance boundary

The [canonical ingestion contract](CANONICAL_INGESTION_CONTRACT.md) governs tenant/source identity, optional groups, offers/inventory, version modes, deduplication, tombstones and snapshots. A different customer with PostgreSQL/MySQL, REST/webhooks and multiple sellers per standalone SKU must integrate by connector/mapping changes only. The [boundary review](SAAS_BOUNDARY_REVIEW.md) records decisions corrected before advancing P0.

Task 06 remains frozen as Tapsi integration evidence; no P1 implementation or customer-schema redesign is started. Canonical API conformance is a separate platform design concern, not an extension of Tapsi tables.
