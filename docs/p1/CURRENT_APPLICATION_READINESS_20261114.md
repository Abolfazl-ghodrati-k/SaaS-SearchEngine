# Current application: developer readiness repairs

2026-11-14, Asia/Tehran. Independent QA is pending. This report does not establish
small-fixture, full-size benchmark, performance or product Phase 1 acceptance.

## Delivered changes

The unified backend worktree is
`/home/babi/Documents/Codes/SaasSearchEngine-api-keys`; the customer panel is
`/home/babi/Documents/Codes/Saas-SearchEngine-Customer-api-keys`. Both retain the
uncommitted API-key feature. Do not test bare HEAD as though it contains these changes.

The v2 diagnostic primitives were reviewed from the preserved
`10-benchmark-readiness-20261107-cleanup-integration/final-source.tar.gz` archive
and adapted to this source. No historical archive or retained benchmark fixture
was modified. Delivered instrumentation includes:

- Bounded per-request timelines, worker/thread/backend correlation, non-overlapping
  wall partitions, explicit dropped-event/residual accounting and thread CPU.
- Search/facet-more/context-release coverage, synchronous dispatch and execution,
  lazy imports, response work, SQL/connection acquisition and engine transport.
- Explicit current billing authentication, preparation and settlement spans,
  including denial and idempotent replay. The current BilledSearchRoute, billable
  page-size defaults and API-key authentication remain in place.
- Loop-lag collection when diagnostics are enabled, with trace emission disabled
  by default and payload/credential-free fields.

The contextual search body was independently compared with the base revision's
AST after removing only the new timing decorators/contexts/import. It matches;
historical transaction, policy or response changes were not silently copied.

There is **no billing bypass**. Fresh benchmark infrastructure must be migrated
to **0091**. An operator-provisioned fixture with no customer account can use the
existing unbilled contract; a self-service customer fixture must accept the test
agreement and receive mock wallet funds through supported APIs. Never point this
application at retained schema 0086 or mutate that database to make it compatible.

API-key creation now also receives the standard 16 KiB streamed body bound and
no-store headers, including rejection paths. Stored secrets remain hashed.

## Separate admin readiness repair

The development admin backend on port 8001 expected schema 0088 while its database
was already 0090. Its bind-mounted main checkout now expects 0090, matching that
checkout's migration head. Only `jooya-admin-development` was restarted. Its
readiness changed from HTTP 503 to HTTP 200. No existing database was migrated.
The unified API-key worktree separately and correctly expects 0091.

## Developer verification

- FastAPI OpenAPI construction: 113 routes.
- Dependency-free diagnostic/key tests: 48 passed before the additional HTTP
  bound case; the diagnostic module including that case then passed all 10 tests.
- Ruff and strict mypy: passed; mypy checked all 173 source files.
- Built the unified image under its own tag:
  `search-platform-api-keys-instrumented:20261114`.
  Final image ID:
  `sha256:443d839e44d7eaf32d39021a99ace7ff6b5a5f314a0654b4732e2d0f64a30c1b`.
- A new private Docker network and resource-bounded disposable PostgreSQL 17.9
  instance were used, without public ports, retained volumes or shared image tags.
  Fresh upgrade to 0091 and empty 0091 → 0090 → 0091 round trip succeeded.
- Current accounts/billing, API-key and diagnostic suites on that database:
  **68 passed, 1 skipped**. The skipped case requires a live OpenSearch/worker
  fixture; this result does not prove actual indexed search.
- Two additional targeted cases passed in the final image: a non-empty downgrade
  preserves key history, and an oversized unauthenticated key-create request is
  rejected with 413/no-store before application work.
- The customer panel's prior source checks passed 44 tests, formatting,
  architecture, typecheck and ESLint. A production build initially exposed the
  worktree's external node_modules symlink. It was replaced by a local `npm ci`
  installation using the existing lockfile; the original dashboard dependencies
  were untouched. The normal Node 24 `npm run build` then passed with Turbopack.
- Disposable database final audit: schema 0091, zero tenants/accounts/API keys.
  The owned database/network and private credential files were removed. The
  candidate image is intentionally retained for QA.

The earlier pasted report's counts alone cannot establish byte-consistent corpus
integrity, and its references to historical smoke-14/15 do not prove a fresh
small2/ON-OFF run on today's application. Its READY label is not accepted as a
current-source readiness gate.

## External provider and computer-control limits

The pasted DNS timeout/EOF/502 errors concern Antigravity's upstream generation
service. A local check now resolved its hostname and reached HTTPS (unauthenticated
root returned 404); authenticated generation availability was not verified, and no
system DNS/security settings were changed.

The available computer-control inventory exposed no native apps/windows, and the
native window-list API was unavailable. Antigravity has not been given a new test
assignment through this connection. The exact execution handoff is
[ANTIGRAVITY_NEXT_TESTS.md](ANTIGRAVITY_NEXT_TESTS.md). No claim is made that QA
was started or completed. Do not wait for a QA response as part of developer work.
