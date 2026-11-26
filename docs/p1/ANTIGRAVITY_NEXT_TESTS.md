# Antigravity — start current-source QA

You are the independent QA engineer. Start executing this assignment; do not
rewrite application code. Read this developer report first:

`/home/babi/Documents/Codes/SaasSearchEngine-api-keys/docs/p1/CURRENT_APPLICATION_READINESS_20261114.md`

Also read `API_KEYS.md`, `API_KEYS_QA_HANDOFF.md`, the relevant repository rules
and the Implementation 09 architect review. The developer owns implementation;
report defects with evidence for that developer.

## Exact target

- Backend: `/home/babi/Documents/Codes/SaasSearchEngine-api-keys` (working files,
  not bare HEAD). Customer panel:
  `/home/babi/Documents/Codes/Saas-SearchEngine-Customer-api-keys`.
- Candidate: `search-platform-api-keys-instrumented:20261114`, immutable image ID
  `sha256:443d839e44d7eaf32d39021a99ace7ff6b5a5f314a0654b4732e2d0f64a30c1b`.
- Expected schema: **0091**. Diagnostics default OFF; enable only on the owned
  diagnostic API. Verify the actual source, image, settings and schema identities.
- The source manifest beside this file records the working inputs. The existing
  benchmark image/schema 0086 and ordinary pilot image/schema 0087 are different
  targets and cannot certify this candidate.

## Execute

1. Record the initial container/service state and protected resource identities.
   Create only a new, isolated and clearly owned QA environment using unique
   names, storage and private ports/network. Do not replace mutable development
   image tags or reuse a retained database. Upgrade the owned database normally
   through 0091. Never change alembic_version manually or bypass readiness.
2. Run the API-key acceptance checklist from `API_KEYS_QA_HANDOFF.md`. The
   developer has since passed the disposable PostgreSQL tests and production
   build described above; verify independently rather than treating older
   skipped cases as successes. Include browser checks in Persian/English,
   permissions, one-time display, tenant isolation, revocation/expiry, source
   disablement and unchanged billing/cursor behavior. Check that account switching
   cannot display another tenant's cached key metadata or revealed secret.
3. Prepare a **fresh small2-shaped fixture**, 3 tenants × 100 roots × 8 offers,
   using the selected supported preparation schedule. Reuse its semantics, not
   hardcoded historical resource names, expired validity, image locks or schema
   assertions. Use a new namespace and current supported APIs/services. Preserve
   all canonical receipt/outbox/version/activation fences. Fully verify data,
   materialization, physical index coverage and zero backlog. Counts alone are
   insufficient; retain digests and generation/policy identities.
4. For this bounded instrumentation run, use operator-provisioned non-customer
   tenants via the existing legitimate unbilled contract. Separately test a
   customer account funded through the mock-payment APIs. There is no new billing
   bypass; never weaken billing or create a free customer search path.
5. Freeze a concrete deadline/cleanup reserve before starting: one small fixture
   cycle up to 20 minutes including cleanup, one 15-second unloaded driver check
   with maximum lag ≤20 ms, then at most two bounded smoke invocations (one
   diagnostics ON and one matched OFF). If the preconditions fail or the budget
   cannot cover safe preparation/cleanup, stop with the precise blocker instead
   of extending a deadline in place. Do not start the full-size campaign.
6. If competing development services defeat observation/timing, you may temporarily
   stop only the previously authorized swagger-pilot services and
   jooya-admin-development for a recorded window. Restore exactly their original
   states in a finally path, including on failure. Do not delete their volumes or
   tenant data, and do not change the retained benchmark stack.
7. Require live v2 search/facet-more/release request-ID ↔ container-worker ↔
   PostgreSQL-backend correlation. Inspect dispatch versus execution, billing and
   authentication timing where applicable, bounded timelines, zero drops, wall
   reconciliation ≤0.001 ms and residual ≤max(1 ms, 1% total). Distinguish external
   CALL wall and observed framework wall from request CPU. Keep cold/warm data
   separate. Check real search semantics and independent default-OFF behavior.
   Historical smoke logs are reference material, not fresh evidence.
8. Preserve sanitized raw evidence and failure results. Clean up only owned QA
   resources and audit all restored services/protected data. Main search readiness
   at port 8000 and admin backend readiness at port 8001 should both return 200
   after restoration. Report per-gate results and actionable defects; do not
   collapse API-key acceptance, small-fixture instrumentation and full-size
   benchmark readiness into one READY label.

Do not commit, merge, deploy, run campaign.py execute, qualify 5K-per-tenant
performance, infer a language migration or claim Phase 1 complete. If an app
change is needed, report it to the developer and stop the dependent test.
