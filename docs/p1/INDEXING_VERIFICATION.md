# P1.1 Task 3 verification

Verified locally on 2026-09-15 using real PostgreSQL 17 and OpenSearch 3.8.0 containers. P0 documents were not modified.

## Results

- Ruff format and lint pass: 41 Python files.
- Strict mypy passes: 28 source files.
- Complete integration suite: 55 passing tests. Two upstream FastAPI/Starlette deprecation warnings remain.
- Development and isolated test databases migrated through `0006`.
- API, materialization worker, private indexer, PostgreSQL and OpenSearch started successfully with Compose health checks.
- Real OpenSearch outage, recovery and PostgreSQL/OpenSearch container restart passed. The retained evidence tenant is `index-outage-21a48167-3be5-4092-81a1-c82f8fb227e9`.

The nine new integration cases cover indexed receipt progress and duplicates; revision 2 followed by revision 1; equal-version content conflict; isolated generations and rebuild activation; two tenants sharing an index; concurrent claiming and retired leases; abrupt process death after the engine write; deferred PostgreSQL COMMIT failure after the engine write; missing-index quarantine; and database permission checks. Related assertions are grouped within nine tests.

The live outage probe stops the actual engine container, records recoverable retry state with no false progress, accepts another canonical item through the running API while the engine is down, recovers indexing after restart, and then restarts both storage services. The original document remains at revision 1 and matches durable PostgreSQL indexed progress. Canonical items and indexing intent survive.

## Commands executed

```powershell
docker pull opensearchproject/opensearch:3.8.0
docker compose build api
docker compose up -d --wait
docker compose --profile test run --rm tests
./scripts/index-outage.ps1
docker compose ps -a
git diff --check
```

The `tests` service runs:

```sh
ruff format --check src tests migrations
ruff check src tests migrations
mypy
pytest -q -p no:cacheprovider
```

During implementation, the container toolchain also ran `uv lock`, Ruff automatic formatting, and OpenAPI schema regeneration. The migration's initial PL/pgSQL expression failed transactionally, was corrected, and then applied successfully to both databases. The final suite includes the narrowed worker privileges and activation guards.

## Workstation storage recovery

With user authorization, Docker's existing data disk was relocated to `D:\DockerDesktop\wsl\disk\docker_data.vhdx`. Docker's original `%LOCALAPPDATA%\Docker\wsl\disk` path is an NTFS junction to that directory. Direct file-lock checks verified that Docker uses the D: disk, and the existing development/test PostgreSQL volumes were preserved.

An earlier SHA-256-verified copy remains at `D:\DockerDesktop\disk\docker_data.vhdx`, with the pre-move settings backup alongside it. This is a point-in-time recovery copy, not a running backup system. Failed attempts to configure Docker's internal WSL settings were removed; the effective migration uses the filesystem junction.

Docker Desktop on this workstation also encountered recurring inaccessible runtime sockets after shutdown. Preserving its failed runtime socket directories under backup names allowed startup without modifying volume contents. That workstation issue is separate from application health and may recur on a later Desktop restart.

## Limits

This qualifies the local title-only ingestion-to-index path, not production throughput, HA, backups or search visibility. OpenSearch uses local demo TLS/admin credentials. Missing/corrupt established indexes require operator investigation and a fresh generation. Public search, query compilation, ranking, connectors, object storage and visibility acknowledgments remain unimplemented.

See [operation and design details](GENERATION_INDEXING.md). The next smallest task is generation-bound visibility acknowledgment with real refresh/read verification and durable receipt progress.
