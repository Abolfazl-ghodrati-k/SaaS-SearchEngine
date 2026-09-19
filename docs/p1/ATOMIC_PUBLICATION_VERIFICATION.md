# P1.2 atomic publication verification

The real PostgreSQL/OpenSearch tests cover unpublished search exclusion, canonical activation, visibility delay, stale indexed revision rejection, successful visibility, atomic multi-item publication, injected rollback, exact and conflicting retries, authority and scope fences, disabled sources, wrong principals, tenant isolation, forced RLS, abrupt process exit after commit, and normal worker recovery.

The live restart probe stops workers, commits a publication, restarts PostgreSQL, retries the publication, and verifies that the single publication record, active canonical revision, and durable projection work remain intact.

Verified locally on 2026-09-16 with PostgreSQL 17 and OpenSearch 3.8.0 containers:

- Migration `0009` applied from scratch to the isolated test database and incrementally to development.
- Ruff formatting and lint pass for 58 Python files.
- Strict mypy passes for 36 source files.
- The complete real-service suite passes: 75 tests, with two upstream deprecation warnings.
- The live PostgreSQL restart proof passed for tenant `publication-restart-7b100308-2e13-48a0-954d-934a89118a86`.
- API, projection worker, indexer, PostgreSQL, and OpenSearch recovered healthy.
