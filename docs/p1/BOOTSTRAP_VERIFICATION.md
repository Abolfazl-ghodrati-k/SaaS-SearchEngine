# Bootstrap verification — 2026-09-13

Executed on Windows Docker Desktop 4.77.0, Linux engine 29.5.3, Compose 5.1.4.

- Fresh `docker compose up --build -d --wait`: passed. PostgreSQL, API and worker healthy; Alembic migration exited 0.
- Repeated build/start against retained named volume: passed; existing migration applied idempotently.
- `docker compose --profile test run --rm tests`: Ruff passed; strict mypy passed for 14 source files; pytest 4 passed.
- Tests cover actual PostgreSQL role restrictions, tenant-scoped reads, context cleanup on pooled connection reuse and rollback, transaction rollback, expected schema revision, HTTP liveness/readiness and safe dependency-failure responses.
- Two upstream TestClient deprecation warnings remain (httpx transport and AnyIO portal alias); tests pass. Revisit with a tested dependency update.

Python, uv and PostgreSQL image digests and the complete Python dependency lock are recorded in the repository. No host database or Python dependencies were installed.

This evidence covers the bootstrap only. Canonical acceptance atomicity, durable receipt/journal/outbox behavior, source authentication, partitioned canonical tables, projection recovery and search remain P1.1 work. The current worker is an idle host and does not consume work.
