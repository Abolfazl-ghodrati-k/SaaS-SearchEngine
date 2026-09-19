# P1 Task 5 verification

The automated real-service suite covers two-tenant isolation, analyzed title matching, public response shape, stable equal-score ordering, no-active-generation behavior, authentication rejection, exact visibility evidence, OpenSearch outage handling, retired-generation exclusion, generation switching, and one-generation-per-request pinning.

`scripts/search-restart.ps1` creates an active generation and a search-visible item, restarts PostgreSQL and OpenSearch, waits for the API to recover, and proves the same authenticated query still returns that item.

Verified locally on 2026-09-15 with PostgreSQL 17 and OpenSearch 3.8.0 containers:

- Migration `0008` applied to development and isolated test databases.
- Ruff formatting and lint pass for 51 Python files.
- Strict mypy passes for 32 source files.
- Full real-service suite passes: 67 tests, with two upstream deprecation warnings.
- Live storage restart passed for evidence tenant `search-restart-74bd2ee5-762f-41d2-ab67-021eede56cd7`.
- API, projection worker, indexer, PostgreSQL, and OpenSearch returned healthy after restart.
