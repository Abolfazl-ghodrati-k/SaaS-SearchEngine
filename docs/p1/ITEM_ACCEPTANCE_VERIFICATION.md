# Item acceptance verification — 2026-09-13

Executed against the real Compose PostgreSQL 17 instance with migration `0002`, using the restricted application role for requests and administrator access only for provisioning/cleanup and test failure injection.

- `docker compose up --build -d --wait`: passed, migration completed and API/worker/PostgreSQL healthy.
- `docker compose --profile test run --rm tests`: passed from the final built image. 27 Python files pass format checks; Ruff passes; strict mypy passes on 21 source files; pytest reports **28 passed**.
- `./scripts/restart-persistence.ps1`: passed. Accepted through HTTP before restart; PostgreSQL, API and worker restarted; all four database records verified before retry; original receipt returned; outbox remains pending. See `restart-persistence-result.json` for the same receipt ID before/after restart. Fixture cleaned after success.
- `item-acceptance.openapi.json`: exported from the final application. Bearer security is declared and validation errors use the documented error envelope.

Tests include five concurrent identical deliveries, normalized exact retry after fence changes, conflicting duplicate, distinct-event existing-item conflict, two tenants reusing item/event/source IDs, same-tenant wrong source, cross-tenant SQL reads/inserts/updates, bucket FK enforcement, no runtime delete permissions for evidence, credential failure/revocation, schema/body limits, rollback after canonical/receipt/journal/outbox staging, and a real PostgreSQL deferred constraint trigger rejecting COMMIT. The latter returns 503 with zero committed records, proving response construction cannot bypass commit failure.

Two existing upstream TestClient deprecation warnings remain (httpx transport and AnyIO portal alias). No database mocks, search engine writes, projection consumption or production capacity claims.
