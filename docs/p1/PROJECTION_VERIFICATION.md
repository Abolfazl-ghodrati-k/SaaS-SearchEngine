# Durable projection verification — 2026-09-13

Final container image, PostgreSQL 17, migrations `0001` through `0004`.

| Check | Result |
|---|---|
| `docker compose up --build -d --wait` | Passed; new worker role and migrations applied to retained development database; API/worker/PostgreSQL healthy |
| `docker compose --profile test run --rm tests` | Passed against isolated PostgreSQL; 31 files formatted, Ruff clean, strict mypy clean on 22 source files, **46 tests passed** |
| `./scripts/restart-persistence.ps1` | Passed through running HTTP API and worker; materialization completed before restart and survived PostgreSQL/API/worker restart; same receipt and projection revision 1 returned afterward |
| OpenAPI receipt contract export | Updated with processing/retry_wait/complete/superseded progress and safe last-error code |

The process test launched four separate OS processes with independent PostgreSQL pools against one event: one successful logical result, three no-work results, one claim attempt/materialization. Crash recovery killed a child with `os._exit` after its claim committed; another process reclaimed after real database-clock expiry and completed attempt 2. No database mocks were used.

Revision tests processed newer canonical revision 2 before an older notification and rejected a stale revision-1 captured snapshot after revision 2 materialized. Duplicate delivery did not increment the materialization revision. Rollback tests covered both post-materialization and pre-commit boundaries, expiry during assembly, and a PostgreSQL deferred constraint that failed at COMMIT. Those failures left no partial materialization or false completion and remained recoverable.

Additional cases verify source revocation does not cancel accepted work, placement epoch changes fail closed, tenant/role isolation, protected canonical content, and append-only transition actor/attempt/state history.

The non-secret before/after restart evidence is in `projection-restart-result.json`. The probe verified persisted records before exact retry and cleaned only its own fixture afterward. Existing Task 1 verification records remain historical.

Two existing upstream TestClient deprecation warnings remain. No OpenSearch calls, full index document/configuration generation, broker, terminal quarantine, fan-out, HA or capacity qualification is claimed.
