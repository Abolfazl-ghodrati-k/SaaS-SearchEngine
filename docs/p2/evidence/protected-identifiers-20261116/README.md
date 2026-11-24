# Protected identifier verification — 2026-11-16

This directory records bounded correctness evidence for Phase 2 Step 3. The
[implementation guide](../../EXACT_IDENTIFIERS.md) defines the opt-in API contract;
the [investigation log](../../INVESTIGATIONS.md) records unresolved product and
qualification questions. Existing running application databases were not upgraded.

| Record | Scope and outcome |
|---|---|
| `protected-tests-verification.json` | Reconstructed metadata from the original successful tool result, **not a raw pytest log**: 64 tests passed, including five real OpenSearch cases. A later expansion of the ASCII-control test passed separately. |
| `migration-tests.log` | 90 PostgreSQL checks passed, covering populated-state preservation, authority validation, privileges and exact rollback. |
| `api-journeys.log` | Isolated runner: all four new API journeys passed; one existing ordinary-request budget test failed. Full unchanged dependency resource audit completed without teardown errors. |
| `facet-more.log`, `facet-more.xml` | Extended final V2 journey passed separately: protected facet continuation, replay, exhaustion and rejection after release. The original four-case log predates this test extension. |
| `api-cleanup.json` | Runner/private inputs removed; owned database tenant, generation, session and lease counts returned to zero. |
| `database-cleanup.json` | Task-owned PostgreSQL container verified at final 0091, then removed; private credentials deleted. |
| `facet-more-cleanup.json`, `facet-database-cleanup.json` | Second isolated runner and database removed after the extended V2 case; unchanged full resource audit passed and retained row counts were zero. |
| `initial-facet-policy-rejection.log`, `.xml`, `initial-facet-policy-cleanup.json` | Preserved failed test setup: a global identifier facet was correctly rejected by the existing policy. The final fixture uses allowed brands; no policy restriction was changed. |
| `host-api-initial.log` | Earlier host run retained with its process-audit teardown failures. New journey assertions passed, but this was not a successful qualification run. |
| `host-resource-audit.json` | Independent host before/after inventories were identical, including physical index UUIDs. |
| `redaction-check.json` | Additional credential-URL redaction and known engine credential scan of agent-sanitized records. No private configuration file is included. |
| `verification.json` | Final source/input hashes, commands, reconstructed regression summary, static checks and scope limits. |

The existing budget failure is preserved. The test expects 3 SQL statements and
2 transactions, while the route now records 7 and 3. The committed billing wrapper
adds exactly 4 statements and 1 transaction before the contextual operation,
including for operator-provisioned credentials. The wrapper arrived in `04eee77`;
the older assertion originated in `bb800a4`. Neither is changed by Step 3. Search
and PIT request counts matched 1 and 1. This is not a wholly green combined API gate
and does not establish latency or throughput.

A separate focused normalization/evaluator/contextual-unit run recorded 123 passed
and 28 optional normalization engine cases skipped. Its summary is retained in
verification metadata rather than an invented raw log. Step 2's earlier live
normalization evidence remains historical and was not resealed against this source.

The new API journeys exercise operator credentials. They do not qualify prepaid
customer reservation/settlement for protected requests. Automatic extraction,
ambiguous units, duplicate-identifier policy, pricing of protected selectors and
representative Persian relevance remain separate work.
