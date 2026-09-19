# P1 Task 4 verification

Verified locally on 2026-09-15 with real PostgreSQL 17 and OpenSearch 3.8.0 containers.

- Migration `0007` applied to development and isolated test databases.
- Ruff formatting and lint pass for 45 Python files.
- Strict mypy passes for 29 source files.
- Full suite passes: 61 tests, with two upstream FastAPI/Starlette deprecation warnings.
- Six focused visibility tests use real PostgreSQL and OpenSearch.
- Live PostgreSQL/OpenSearch restart proof passed for outstanding visibility work.
- API, projection worker, indexer, PostgreSQL and OpenSearch health checks pass.
- No P0 file changed and no public search endpoint was added.

The live restart evidence tenant is `visibility-restart-7e29a62d-8dbd-4f35-bb76-73d4da70c6dc`. It proves retry-wait visibility work and the unrefreshed indexed document survived both storage container restarts, then advanced only after a search-path match.

Commands:

```powershell
docker compose up -d --wait
docker compose --profile test run --rm tests
./scripts/visibility-restart.ps1
docker compose ps -a
git diff --check
```

See [design and operation details](SEARCH_VISIBILITY.md).
