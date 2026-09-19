# Canonical mutation verification

P1.2 Task 2 adds migration `0010`, the discriminated create/replace/patch/delete/recreate request contract, constrained PostgreSQL transition functions, tombstone materialization, and stale-incarnation work supersession.

Verification uses the Compose test profile with real PostgreSQL 17 and OpenSearch 3.8:

```powershell
docker compose --profile test run --rm tests
```

The command runs Ruff formatting, Ruff lint, strict mypy, and the complete integration suite. The verified result is **85 passed**. Lifecycle-specific coverage includes CAS and incarnation conflicts, exact retry, malformed field masks, delete rollback, retained tombstones, explicit recreation, tenant isolation, stale outbox supersession, tombstone index document conversion, immediate search exclusion, and asynchronous tombstone propagation. Existing acceptance, publication, projection, indexing, visibility, search, authentication, RLS, outage, and restart tests remain green.

The live persistence proof is:

```powershell
.\scripts\mutation-lifecycle-restart.ps1
```

It commits create/delete/recreate, restarts PostgreSQL, verifies the new incarnation and retained deletion floor, retries recreation idempotently, and drains durable projection work after restart.
