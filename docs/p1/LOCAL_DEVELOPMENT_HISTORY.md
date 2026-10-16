# Local development bootstrap history

This is the original foundation bootstrap, preserved on 2026-10-16. Use the [local development guide](LOCAL_DEVELOPMENT.md) for the implemented stack.

---

# P1 local development bootstrap

Historical slice record. For the current services, indexing and startup instructions, see [P1.1 generation indexing](GENERATION_INDEXING.md).

This records the P1.0 foundation. The current [durable worker and isolated-test setup](DURABLE_PROJECTION.md) is documented separately. For the current authenticated item-create API, credential setup and request example, see [P1.1 item acceptance](ITEM_ACCEPTANCE.md).

P0 Tasks 05–14 remain frozen. This bootstrap prepares the Task 15 first acceptance slice; it does not implement a canonical mutation endpoint or claim the P1.1 vertical slice is complete.

## Stack and rationale

Python 3.12 follows the handoff direction. FastAPI and Pydantic provide explicit validated request types; strict mypy catches typing mistakes. SQLAlchemy Core with Psycopg supplies explicit PostgreSQL transactions without implicit ORM persistence. Alembic versions DDL; pytest uses real PostgreSQL, while Ruff checks code. uv.lock pins the entire dependency graph; Docker builds use frozen resolution. One package runs as API and worker roles, keeping deployment flexibility without microservices. PostgreSQL remains canonical truth; future OpenSearch indexes are rebuildable projections.

Upstream references: [FastAPI](https://pypi.org/project/fastapi/), [Psycopg](https://www.psycopg.org/), [Alembic](https://alembic.sqlalchemy.org/en/latest/front.html).

## Prerequisites and startup

Install Git and Docker Desktop with Linux containers (or Docker Engine plus Compose on Linux). No host Python, PostgreSQL, package manager, or infrastructure installation is needed. Docker must be running. The first build needs registry/PyPI internet access. Reserve approximately 2 GB RAM for this bootstrap; this is not a production sizing estimate.

After cloning and entering the repository:

```powershell
Copy-Item .env.example .env
# POSIX equivalent: cp .env.example .env
docker compose up --build -d --wait
```

Check [readiness](http://localhost:8000/health/ready) and [API documentation](http://localhost:8000/docs). Only health endpoints exist. API binds to loopback; PostgreSQL is private to the Compose network.

```sh
docker compose --profile test run --rm tests
docker compose ps -a
docker compose logs api worker migrate postgres
docker compose down
```

`down` retains canonical storage in the named volume. Restart with the same startup command. After code/dependency changes, rebuild with that command. This uses image-based source snapshots rather than requiring a host Python environment.

## Services and migrations

- `postgres`: official PostgreSQL 17 image, named data volume, readiness probe. Initialization creates a runtime role without superuser or RLS bypass privileges. Admin credentials belong only to initialization, migrations, and test fixture provisioning.
- `migrate`: same application image, runs `alembic upgrade head` after PostgreSQL is healthy. An advisory lock serializes migration runners. API/worker wait for successful completion. Schema revision mismatch makes readiness fail closed.
- `api`: FastAPI host with independent liveness and database/schema readiness checks.
- `worker`: same package in a separate process; graceful shutdown and a heartbeat refreshed only after database readiness succeeds. No work is claimed or acknowledged yet.
- `tests`: opt-in profile running Ruff, strict mypy and PostgreSQL integration tests. Uses temporary uniquely named tenant fixtures and removes them afterward. Run only against local development data.

Migration `0001` introduces tenant placement metadata and forced RLS. Runtime can only read its transaction-local tenant; provisioning stays privileged. No HTTP endpoint accepts arbitrary tenant context. The internal context helper is not authentication: P1.1 must derive it from verified credentials and enforce source/domain permissions. Runtime receives no tenant-table write permission.

Placement buckets are persisted allocation metadata, not a Python hash. The bootstrap's 0–255 allocation range is a local implementation bound, not a production partition-count decision. P1.1 must enforce a single mapping through composite foreign keys and hash-partition high-volume tables by the stable bucket. Tenant IDs remain in every logical key.

To author the next migration, add an explicitly reviewed revision under `migrations/versions`, then update the expected schema revision in the database adapter with that slice. Apply with `docker compose run --rm migrate`; rebuild first when source changes. Never run migrations separately in each API process. Destructive downgrades are development-only and require explicit operator intent.

## Module boundaries

```text
src/search_platform/
  contracts/             Public canonical DTOs/errors (P1.1)
  tenancy/               Verified tenant/source context; authorization next
  canonical_acceptance/  Atomic acceptance service (P1.1)
  configuration/         Validated process settings; versioned bundles later
  projection/            Worker host; durable projection handlers later
  search/                Future search runtime
  infrastructure/        PostgreSQL transaction adapter; engine/object adapters later
  connectors/            External integration boundary; no customer code
  main.py                API composition and health
migrations/versions/     Reviewed, versioned PostgreSQL DDL
infrastructure/postgres/ Local role initialization
tests/                  Real database and health checks
compose.yaml
Dockerfile
pyproject.toml
uv.lock
docs/p0/                 Frozen contracts, unchanged
qualification/task09/    Historical qualification assets, unchanged
```

Empty packages deliberately reserve boundaries without speculative interfaces. Connectors may call public canonical contracts; customer-native DTOs do not enter Core. Projection will consume PostgreSQL durable intents, and search will use a private OpenSearch adapter. Neither may write canonical truth directly outside its authorized transaction service.

## Disabled extension points

`OPENSEARCH_URL`, `OBJECT_STORAGE_ENDPOINT`, and `OBJECT_STORAGE_BUCKET` reserve environment settings. There are no active clients or containers for these features. Enable separately pinned trusted images, persistent volumes, credentials, and probes in their consuming slice. OpenSearch must not join the canonical commit path. Object storage is for bulk/snapshot artifacts and cold journal payloads, not mutation concurrency decisions. No broker is required for the PostgreSQL outbox polling design.

## Troubleshooting

- Daemon/pipe permission errors: start Docker Desktop, select Linux containers, and ensure your account can access Docker.
- Image/pip download failure: check proxy, registry and PyPI access; rerun startup after fixing connectivity.
- Port conflict: change `API_PORT` in `.env`, then rerun startup.
- Migration failure: inspect `docker compose logs migrate`; API/worker remain blocked. Correct the migration/configuration and rerun startup.
- Changed passwords with an existing volume: initialization runs only on a fresh database. Restore the previous `.env` credentials or deliberately rotate the database role password with privileged SQL. Editing `.env` alone does not rotate stored credentials. Use URL-safe local password values.
- Unhealthy worker/API: inspect PostgreSQL and migration logs; readiness requires the expected migration revision. Worker does not acknowledge work during dependency failure.
- To intentionally erase all local database data: `docker compose down --volumes`. This is destructive; ordinary shutdown should omit `--volumes`.

Local single-node storage is not production HA, backup, or capacity qualification.

## Next P1.1 task

Implement one authenticated canonical item-create endpoint from Task 13. Add exact request/receipt/error schemas, tenant/source/authority provisioning, stable bucket constraints and partitioned canonical head/domain, receipt, journal, and outbox migrations together. In one transaction authorize, deduplicate normalized content, check authority/scope/head guards, persist state plus receipt/journal/outbox, and acknowledge only after commit. Exact retries return original outcomes; changed-body reuse conflicts. Prove concurrent duplicate delivery, rollback at each write boundary, cross-tenant/source denial, and committed receipt/work survival after restart. Keep OpenSearch writes out of that change.
