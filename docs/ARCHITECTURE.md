# Architecture overview

This page describes the existing implementation as a starting point for the upcoming architecture review. It does not select the replacement design.

## What the platform does

The platform receives catalog changes from multiple customers, maintains an authoritative catalog, and provides tenant-scoped search. Customer-specific integration belongs in connectors and adapters; shared search behavior belongs in the platform.

## How data moves

1. A source authenticates and submits catalog changes through a public API or connector.
2. The API validates ownership and concurrency, then records canonical state, receipts and durable work in PostgreSQL.
3. Workers process that work, resolve catalog references and build document projections.
4. Indexing workers publish those projections into managed OpenSearch index generations.
5. Search uses an authorized tenant context, compatible configuration and a serving generation to return results.

Accepting a mutation and making it searchable are separate events. Receipts, visibility tracking and reconciliation make that distinction explicit.

## Main parts

| Part | Responsibility |
|---|---|
| FastAPI application | Authentication, ingestion, catalog, configuration, generation and search APIs |
| PostgreSQL | Canonical catalog, tenant isolation, configuration, receipts and durable work |
| Projection worker | Materialize catalog changes and propagate reference updates |
| Indexing workers | Update searchable documents and process index lifecycle work |
| Reconciler | Detect and repair divergence through the managed workflow |
| Snapshot applier | Apply admitted snapshots with concurrency fences |
| Optional ingestion worker | Process object-backed and bulk ingestion work |
| OpenSearch | Serve rebuildable search indexes |
| Artifact storage | Retain bulk and snapshot objects; local Compose uses a named filesystem volume |

The same application image supplies the API and worker roles. The local Compose stack uses a single PostgreSQL instance and a single OpenSearch node; it is not a production HA deployment.

## Boundaries to review explicitly

PostgreSQL is the current source of truth; OpenSearch is a derived retrieval store. Tenant and source authorization apply throughout ingestion, processing and search. Configuration and index generations have managed activation and rollback lifecycles. Customer-native schemas and event buses remain outside Core.

If the new design changes any of these boundaries, record the decision and its effect on existing contracts, migrations, recovery and customer integration before implementation.

## Detailed references

- [Original architecture and rationale](TAPSI_SEARCH_ARCHITECTURE.md)
- [P0 contracts and design history](p0/README.md)
- [Implemented feature guides](p1/README.md)
- [Current roadmap](ROADMAP.md)
