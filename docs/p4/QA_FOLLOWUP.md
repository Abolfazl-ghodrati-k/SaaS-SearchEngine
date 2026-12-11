# P4 independent QA follow-up — 2026-12-10

The owner supplied Antigravity's independent report after Steps 1–3 QA completed.
The [original report](evidence/20261210-antigravity-step3.md) is preserved verbatim
from `~/Documents/Docs/search engine/reports/p4-03-antigravity-qa-20261210.md`.
Its results describe the captured Steps 1–3 implementation, before the test fix
below; they do not qualify the later [Step 4 query SDK](QUERY_RUNTIME.md).

| Independent check | Reported result |
|---|---|
| Step 3, PostgreSQL 17.9 + OpenSearch 3.8.0 / Lucene 10.5.0 | 42 passed, 0 skipped |
| Step 2, PostgreSQL 17.9 with password authentication | 31 passed, 1 failed: CLI subprocess credentials |
| 13-module dependency suite | 473 passed, 1 optional app skip, 1 session teardown error |
| Static/Compose checks; migration round-trip/refusal; forced RLS and grants | Passed |
| Isolated CLI + multilingual-e5-small + native ANN workflow | Passed, including same-offer exclusion, tombstone clearance and pause fence |
| Cleanup | Reported no leaked databases, tenants or indexes; QA containers/volumes removed |

## Credential correction

`test_separate_cli_process_recovers_binding_and_completion` previously selected
the worker username while retaining the admin URL's password. Trust authentication
hid this test defect. The fixture now uses the configured `WORKER_DB_PASSWORD`
when present, falling back to its synthetic password only for an unconfigured
isolated cluster. Migrations deliberately retain existing cluster-wide roles and
passwords. The subprocess receives a worker URL with the correct password and an
explicit synthetic `AUTH_SIGNING_KEY`.

On a pre-provisioned QA cluster, supply its actual `WORKER_DB_PASSWORD` along
with `HYBRID_TEST_ADMIN_URL`. The independent PostgreSQL 17.9 rerun below closes
the Step 2 finding.

## Local verification of the correction

All four hybrid modules (`foundation`, `jobs`, `vectors`, `query`) passed
**184 tests, with 1 optional live-OpenSearch test skipped**, against a fresh
isolated PostgreSQL **16.16** cluster requiring **SCRAM-SHA-256** for every
`search_worker` connection. The admin URL deliberately used a different password;
its local bootstrap connection used trust authentication. No outer signing key
or worker password was provided in this first run.

A second targeted CLI test passed with an already-existing worker role and an
explicitly configured password containing URL-special characters. Direct login
checks confirmed that the original admin-password URL fails SCRAM authentication
and the configured URL authenticates as `search_worker`. This verifies both the
fixture's default bootstrap and existing-role paths; it is not a PostgreSQL 17.9
qualification claim.

Changed-test Ruff lint/format, strict MyPy (**251 source files**) and
`git diff --check` passed. Scratch databases were removed by the fixtures, and
the temporary server was stopped after checking for remaining databases/sessions.
The independent report copy matches the supplied source byte for byte.

## Runner teardown finding

`tests/conftest.py::remaining_worker_children` scans `/proc` beyond the pytest
process tree so the isolated PID-1 container gate can detect orphaned fixture
workers. Running that gate on a shared host also includes unrelated processes.
The resource audit remains intact. The reported SQL/index cleanup passed, but
the combined host run ended with a teardown error. The subsequent isolated
Compose run below passed the audit. The optional `ACCOUNT_TEST_APP_URL`
journey remains skipped without that service.

## Independent Step 2 rerun and Step 4 QA

Antigravity recorded the commands, live SDK observations and cleanup evidence in
`~/Documents/Docs/search engine/reports/p4-04-antigravity-qa-20261210.md`.

| Independent check | Reported result |
|---|---|
| Step 2 on PostgreSQL 17.9 with SCRAM | 32 passed on a fresh cluster. The separate CLI test also passed with an existing worker role and URL-special characters in its password. |
| Combined hybrid suite on PostgreSQL 17.9 and OpenSearch 3.8.0 | 185 passed on rerun after one intermittent metadata timeout test failure on the initial run. |
| Live Step 4 SDK with multilingual-e5-small | Passed native lexical and ANN retrieval, RRF, canonical filtering, fallbacks, deadlines, cancellation, admission limits and authority fences. All 10 audited billing and cursor tables stayed empty. |
| Isolated Compose dependency runner | 523 passed, 34 skipped with a read-only fixture mount and the process/resource audit active. A separate loopback run passed 128 cases, covering all 33 skipped engine cases. The optional account journey remained skipped. |

Two fixes follow that report. The metadata timeout test now triggers the
asyncio deadline after the executor worker starts, then checks that the
canonical proof completes while the metadata worker is still blocked. The
Docker build packages the single Persian starter dataset used by the
foundation test, so the test can load it from the image.

After both fixes, the rebuilt image passed all **185 hybrid tests in 30.91s**
with PostgreSQL 17.9, OpenSearch 3.8.0 and the dependency resource audit
enabled. The run used the fixture shipped in the image. Ruff, MyPy and
`git diff --check` passed, and the isolated Compose resources were removed.

Representative relevance, coverage and freshness, sustained capacity, and
public API integration remain open. The hybrid settings default to off.
