# Protected customer billing verification — 2026-11-17

Phase 2 Step 3 follow-up: real prepaid customer use of exact identifier protection,
plus a malformed-Unicode billing-input fix. See the
[feature and verification report](../../CUSTOMER_BILLING_VERIFICATION.md).

| Evidence | Outcome |
|---|---|
| `initial-failures.log`, `initial-failures.xml` | Four V1/V2 query/identifier requests failed with `UnicodeEncodeError` before normal validation. Preserved pre-fix result. |
| `final-tests.log`, `final-tests.xml` | **11 passed, 0 failures, 0 errors, 0 skips** in 121.58 seconds on the fixed source. |
| `*-collection-source.json` | Test-file hash captured immediately before pytest collection for each run. |
| `*-evidence.json` | Exact pytest nodes, source/input hashes, runner image identity, before/after DB/index/PIT inventory and unchanged resource-audit status. |
| `static-checks.json` | Scoped lint/format, strict billing-module typing, whitespace and owned-container inventory checks passed. |
| `database-cleanup.json` | Exact owned PostgreSQL container removed and verified absent; final 0091 validator matched; zero retained workload rows or other connections; private configuration deleted. |
| `redaction-check.json` | Known database/engine credentials, credential URLs and JWT patterns scanned/redacted in the copied run artifacts. |
| `verification.json` | Current-source hash comparison and bounded verification summary. |

The seven-case new file contains four malformed-input cases, the existing real
unprotected customer journey wrapper and two new protected customer journeys.
The additional four cases are existing password/tariff units and two billing
regressions using mocked search. The new protected journeys use actual workers,
OpenSearch, customer accounts and wallet/ledger operations. The only simulated
search failure is an explicit adapter fault injection to prove refund behavior.

Both runs retained the full unchanged dependency resource audit. The runner and
private inputs were removed; post-run PIT count and owned DB workload counts were
zero, and physical index UUID inventories were unchanged. The task-owned database
was removed only after all results were harvested. Existing application services
and their databases were not modified.

This gate does not rerun or resolve the older ordinary-request SQL-budget failure,
certify the entire working tree, measure performance or establish overall P2 release
readiness. It does not implement reviewed aliases, automatic correction, a new
tariff or a customer-panel interface. Earlier dated evidence remains unchanged.
