# Antigravity QA — customer integration API keys

Updated: 2026-11-14, Asia/Tehran. Developer delivery for independent QA.
The latest unified-source result and execution scope are in
[CURRENT_APPLICATION_READINESS_20261114.md](CURRENT_APPLICATION_READINESS_20261114.md)
and [ANTIGRAVITY_NEXT_TESTS.md](ANTIGRAVITY_NEXT_TESTS.md).

Finish and seal the existing instrumentation campaign before starting this work.
Do not switch its source, migrate its database, restart its services or alter its
fixtures to test this feature.

## Source and scope

- Backend worktree: `/home/babi/Documents/Codes/SaasSearchEngine-api-keys`, branch `codex/customer-api-keys`, based
  on `9a7ad15b2ce63bfb6a5b6a3ba1e6017b8bfb9af7`.
- Customer panel worktree: `/home/babi/Documents/Codes/Saas-SearchEngine-Customer-api-keys`, branch
  `codex/customer-api-keys`, based on `a12b8ed`.
- Changes are uncommitted. Test the working files, not bare HEAD or an older
  image. Record a manifest of the source actually used.
- Contract: [API_KEYS.md](API_KEYS.md). Migration: 0090 → 0091. The new application
  requires exactly schema 0091. Existing worker/internal JWT format is unchanged.

## Developer checks already performed

- Backend key/diagnostic/account suites on a new disposable PostgreSQL database:
  **68 passed, 1 live-engine case skipped**. Two subsequent guard regressions
  passed in the final image. Independent QA must still verify the live engine.
- Backend strict mypy: **173 source files passed**.
- Customer panel: **44 tests passed**, typecheck, ESLint and architecture checks
  passed. Final formatting/check status is recorded in the delivery conversation.
- FastAPI OpenAPI construction succeeded with the new routes.
- No application services, databases, containers, migrations or benchmark fixtures
  were changed by this feature implementation.

The production build and developer database migration/integration checks now pass.
Independent acceptance, browser checks and live indexed search remain required.
Developer evidence does not establish independent QA or performance qualification.

## Required verification

1. Create a new disposable PostgreSQL service/database with separate ports,
   credentials and owned storage. Use the repository's normal app-role bootstrap
   and migrations; do not modify global development image tags. No benchmark or
   customer database may be used. Avoid `TEST_ADMIN_URL`: it activates a separate
   session-wide OpenSearch audit; use the customer-specific variables below.
2. With the backend worktree on `PYTHONPATH=src`, apply `alembic upgrade head`
   using the disposable administrator URL as `DATABASE_URL`. Provide
   `WORKER_DB_PASSWORD` for role provisioning and a valid test signing key.
   Confirm 0091 and readiness. Before creating any keys, prove empty 0091 → 0090
   → 0091 migration recovery. After creating one, prove downgrade refuses to
   discard key history.
3. Set `ACCOUNT_TEST_APP_URL` and `ACCOUNT_TEST_ADMIN_URL` to the disposable
   database's restricted app and admin URLs, respectively. Run:

   ```sh
   PYTHONPATH=src /home/babi/Documents/Codes/SaasSearchEngine/.venv/bin/python -m pytest -q tests/test_api_key_security.py tests/test_customer_api_keys.py tests/test_customer_accounts.py
   ```

   The existing customer fixture clears the test database's rate-limit table and
   creates/deletes tenants; this is why retained databases are prohibited. The
   existing live OpenSearch test may skip unless separate owned worker and engine
   URLs are configured. A skipped live search is not engine-path verification.
4. Verify catalog reads/writes and actual v1/v2 searches on a new owned local
   stack running this exact source and schema, including ON/OFF indexed paths
   where supported. Verify billing, idempotent replay, cursor/context release,
   source fencing, bulk import and publication with the required key scopes.
5. Check that expired, revoked, wrong-secret and inactive-source credentials fail
   before engine execution or billing replay. Confirm a valid API key cannot
   access account/auth, wallet/payment/agreements, configuration/generations,
   administrator or key-management routes, even with all integration scopes.
6. Verify tenant isolation through both HTTP and restricted-role SQL/RLS without
   relying only on API WHERE clauses. Hashes must be unreadable by app/worker
   roles, and direct key writes forbidden. Test concurrent creation at the cap,
   independent revocation, password/logout independence, metadata pagination,
   unknown-route denial and cleanup after failures.
7. In the panel worktree use Node 24+, and run formatting, architecture,
   typecheck, ESLint, all tests and the production build. The temporary dependency
   link, if present, points to the existing customer repository's node_modules;
   do not modify or reinstall dependencies in the repository under active QA.
8. Browser-check the Developers page in Persian RTL and English, on desktop and
   mobile. Verify name/expiry/permission controls, one-time secret display/copy,
   rejection of another creation until dismissal, no secret after navigation,
   revoke confirmation and errors/retry. No secret may enter localStorage,
   sessionStorage, URL, metadata responses or durable query caches. Demo mode
   must not issue operational keys. Cross-origin mutations must fail.
9. Preserve evidence without credentials, clean up only newly owned QA resources,
   verify original services/data remain intact, and report feature acceptance or
   actionable defects. Do not merge, commit, deploy or migrate existing stacks.

## Deliberate behavior

- API keys represent the tenant's registered owner source for existing RLS and
  billing, with an additional explicit HTTP capability boundary. They do not
  create new sources or bypass paid search.
- Integration keys survive dashboard logout/password changes. Per-key revocation,
  expiration, principal changes and source disablement govern their validity.
- An accepted in-flight request may finish after revocation; new requests fail.
- There is an additional database lookup for API-key requests. Old performance
  evidence cannot qualify its overhead or certify the new source.
- Creation is not retried automatically. If its response is lost, revoke the
  named metadata entry and create a replacement; secret retrieval is impossible.
