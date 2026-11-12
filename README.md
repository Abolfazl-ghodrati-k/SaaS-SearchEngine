# Search Platform

A multi-tenant search service for ecommerce catalogs. Customers submit catalog data through authenticated APIs and connectors, then search it using tenant-specific configuration.

PostgreSQL stores canonical catalog data and durable work. Background workers build searchable projections in OpenSearch. The application uses Python and FastAPI.

## Current direction

**Architecture review is next. Migration qualification is active; normal serving remains gated. Historical testing was paused.** The previous local development and qualification containers have been removed; data volumes are retained. No replacement architecture has been selected yet.

The search foundation is implemented, but production readiness remains unqualified. Earlier test results describe specific historical runs, not the current working tree. Read the [project status](docs/STATUS.md) for the boundaries.

## Start here

| What you need | Where to go |
|---|---|
| Understand the project and its current state | [Project status](docs/STATUS.md) |
| Understand how the existing system works | [Architecture overview](docs/ARCHITECTURE.md) |
| Find a guide or technical contract | [Documentation index](docs/README.md) |
| Review the next steps | [Roadmap](docs/ROADMAP.md) |
| Complete signup, wallet funding and search through APIs | [Account and prepaid IRR flow](docs/p1/ACCOUNT_BILLING.md) |
| Start a local environment when development resumes | [Local development](docs/p1/LOCAL_DEVELOPMENT.md) |
| Operate the existing implementation | [Operations](docs/p1/OPERATIONS.md) |

## Repository layout

- `src/search_platform/`: API, catalog, search, configuration, workers and infrastructure adapters.
- `migrations/`: versioned PostgreSQL schema changes.
- `infrastructure/`: local infrastructure initialization.
- `qualification/`: retained qualification tools and fixtures.
- `tests/`: automated checks for the implementation.
- `docs/`: current guides, design contracts and historical evidence.

The [earlier project narrative](docs/PROJECT_HISTORY.md) is retained for traceability. Detailed design documents remain available from the documentation index.
