# Implementation guides

[Documentation home](../README.md) · [Project status](../STATUS.md)

P1 is the implemented search foundation. These guides describe its contracts and operation; dated reports describe the revisions they measured. Testing is paused while the architecture is reviewed.

For a first read, start with [local development](LOCAL_DEVELOPMENT.md), [public search](PUBLIC_SEARCH.md), [rich catalog](RICH_CATALOG.md) and [operations](OPERATIONS.md).

Customer integrations use [API keys](API_KEYS.md); the [QA handoff](API_KEYS_QA_HANDOFF.md)
records the new feature's remaining independent verification gates.

## Catalog and ingestion

- [authenticated item acceptance](ITEM_ACCEPTANCE.md)
- [Canonical item lifecycle](CANONICAL_ITEM_LIFECYCLE.md)
- [Canonical CAS recovery reads](CANONICAL_RECOVERY.md)
- [Canonical catalog, references and asynchronous convergence](RICH_CATALOG.md)
- [Durable snapshot ingestion](SNAPSHOT_INGESTION.md)
- [Fenced snapshot apply](SNAPSHOT_APPLY.md)
- [Resumable bulk and object imports](BULK_OBJECT_IMPORTS.md)
- [File/export and distinct REST/webhook catalog connectors](FULL_SHAPE_CONNECTORS.md)
- [Unversioned authoritative REST connector fixture](UNVERSIONED_REST_CONNECTOR.md)
- [atomic bounded-scope publication](ATOMIC_PUBLICATION.md)
- [generic publication visibility lifecycle](VISIBILITY_LIFECYCLE.md)

## Processing and search

- [Automatic first-index setup and incremental updates](AUTOMATIC_INDEXING.md)
- [Automatic indexing verification — 2026-11-12](AUTOMATIC_INDEXING_VERIFICATION.md)
- [Durable projection and materialization](DURABLE_PROJECTION.md)
- [Canonical projection reconciliation and repair](RECONCILIATION.md)
- [Generation-bound indexing](GENERATION_INDEXING.md)
- [Generation-bound search visibility acknowledgement](SEARCH_VISIBILITY.md)
- [public lexical search](PUBLIC_SEARCH.md)
- [Configuration-driven lexical registry contract](LEXICAL_REGISTRY.md)

## Index generation lifecycle

- [Durable generation planning](GENERATION_PLANNING.md)
- [Durable generation construction](GENERATION_CONSTRUCTION.md)
- [Compiled OpenSearch index construction](COMPILED_INDEX_CONSTRUCTION.md)
- [Plan-bound generation rebuild and initial catalog population](PLAN_BOUND_GENERATION_REBUILD.md)
- [Plan-bound bounded generation catch-up](PLAN_BOUND_GENERATION_CATCHUP.md)
- [Plan-bound serving-readiness validation](PLAN_BOUND_GENERATION_VALIDATION.md)
- [Plan-bound generation activation](PLAN_BOUND_GENERATION_ACTIVATION.md)
- [Durable retained-generation rollback](DURABLE_GENERATION_ROLLBACK.md)
- [Durable generation retirement](DURABLE_GENERATION_RETIREMENT.md)
- [Durable physical index garbage collection](DURABLE_PHYSICAL_INDEX_GARBAGE_COLLECTION.md)
- [Durable generation recovery and abandonment](DURABLE_GENERATION_RECOVERY_AND_ABANDONMENT.md)
- [Canonical-only generation rebuild](GENERATION_REBUILD.md)
- [safe fenced generation activation](GENERATION_ACTIVATION.md)

## Operations and retained pilot tools

- [Local development](LOCAL_DEVELOPMENT.md)
- [Operating the implemented P1 foundation](OPERATIONS.md)
- [Synthetic three-customer API pilot](API_FIRST_PILOT.md)
- [Fixed-resource local pilot profile](PILOT_DOCKER_SIZING.md)
- [Chosen-customer P1 pilot](CUSTOMER_PILOT.md)

## Qualification and verification records

- [Search, catalog and ingestion capability parity](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md)
- [final release qualification](P1_RELEASE_QUALIFICATION.md)
- [Synthetic customer pilot qualification — 2026-10-09](PILOT_QUALIFICATION.md)
- [performance, recovery and deployment qualification](PERFORMANCE_RESTORE_HA.md)
- [Task 16B — Docker/OpenSearch transport qualification](DOCKER_TRANSPORT_QUALIFICATION.md)
- [dependency and fixture stabilization](FULL_SUITE_STABILIZATION.md)
- [Bootstrap verification — 2026-09-13](BOOTSTRAP_VERIFICATION.md)
- [Item acceptance verification — 2026-09-13](ITEM_ACCEPTANCE_VERIFICATION.md)
- [Canonical mutation verification](CANONICAL_MUTATION_VERIFICATION.md)
- [Durable projection verification — 2026-09-13](PROJECTION_VERIFICATION.md)
- [verification](INDEXING_VERIFICATION.md)
- [verification](VISIBILITY_VERIFICATION.md)
- [atomic publication verification](ATOMIC_PUBLICATION_VERIFICATION.md)
- [verification](PUBLIC_SEARCH_VERIFICATION.md)

## History

- [Local development bootstrap history](LOCAL_DEVELOPMENT_HISTORY.md)

## Evidence folders

Raw logs, measurements and report attachments remain in their original locations so existing references continue to work. Start with the report above, then follow its evidence links. Folder names identify campaigns, not current environments.

| Folder | Contents |
|---|---|
| `pilot-evidence/` | Synthetic customer pilot records |
| `performance-evidence/` | Performance experiments and diagnostics |
| `release-evidence/` | Release qualification attachments |
| `task16-evidence/`, `task16b-evidence/` | Earlier qualification and environment audits |
| `task16c-evidence/`, `task16c-vpn-upgrade-evidence/` | Supported-environment and upgrade qualification |
| `task17-evidence/`, `task18-evidence/` | Recovery and capability qualification |
| `expanded-resource-evidence/` | Expanded Docker resource runs |
| `reduced-contention-evidence/`, `lightweight-test-evidence/` | Alternative qualification conditions |
