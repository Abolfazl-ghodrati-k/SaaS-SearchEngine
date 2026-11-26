# Phase 2, Step 3 follow-up: protected customer search billing

Verified: 2026-11-17. This continues exact SKU/model protection in Phase 2
(Persian lexical relevance and trustworthy fallback). It does not start Step 4
query aliases or introduce a new billing tariff.

## Developed change

Billing previously fingerprinted decoded JSON before search request validation.
An escaped lone Unicode surrogate in `q` or a protected identifier could therefore
raise `UnicodeEncodeError` and produce an internal failure. Four real customer
requests reproduced this on POST V1 and V2 search. No reservation was created in
that failure path.

`accounts/search_billing.py::_prepare` now rejects that malformed input with
`400 INVALID_REQUEST` before a charge is reserved. The successful request
serialization/hash expression, tariff, agreement, identity matching and cursor
contracts are unchanged. This guard is at the billed route boundary; it does not
claim to harden every operator or standalone quote input path.

The new `tests/test_protected_customer_billing.py` exercises actual customer
signup, agreement acceptance, local mock-payment top-up, canonical catalog changes,
normal projection/indexing/automatic workers and OpenSearch. Mock payments transfer
no real money. It checks:

- Exact protected results, raw identifier persistence, totals and brand facets.
- Quotes, billed headers, wallet balances and per-operation ledger entries.
- V1/V2 hit pages, V2 facet pages/exhaustion and the original frozen page quote.
- Identical retries returning the same response/operation without another debit;
  changed selectors with a reused key returning a conflict.
- Cross-account, altered and released cursor rejection without a final debit.
- Unsupported selectors and injected engine failures refunding any reservation.
- Successful missing/contradictory-identifier searches remaining chargeable empty
  results under the existing agreement; explicit filters retaining their fee.
- Free release and removal of owned sessions, leases and PITs before index cleanup.

The existing real, unprotected endpoint-only customer journey is rerun through an
explicit test wrapper. That wrapper restores the separately supplied local engine
credential because its original fixture uses a disposable-cluster placeholder;
its original assertions and cleanup are unchanged.

## Verification

The final focused gate passed **11 tests, 0 failures, 0 errors, 0 skips** in
121.58 seconds:

| Scope | Cases |
|---|---:|
| Invalid-Unicode rejection through real customer accounts, V1/V2 × query/identifier | 4 |
| Existing real customer signup-to-indexed-search journey | 1 |
| New protected customer pages/facets/replay and failure/refund journeys | 2 |
| Existing password/tariff unit checks | 2 |
| Existing billing retry/overspend and cursor-pricing regressions with mocked search | 2 |

The unsuccessful first run's four failures are retained alongside the final result.
The final run used the unchanged full dependency resource-audit fixture inside an
isolated runner. All 453 recorded source/dependency input hashes match the current
working tree; no application or test source changed during that run. Scoped lint
and format checks passed for the changed files; strict type checking passed for
the billing module.

Before/after physical index UUID inventories were identical, PIT counts were zero,
and owned tenant/account/wallet/billing/cursor/session/lease/generation rows plus
other database connections were zero afterward. The runner and private inputs were
removed. The separate task-owned PostgreSQL database was retained only until final
verification was harvested, then removed with private credentials. Existing running
application databases were not migrated. Schema remains **0091**.

See the [evidence index](evidence/customer-billing-20261117/README.md),
[final JUnit result](evidence/customer-billing-20261117/final-tests.xml) and
[source/resource identity](evidence/customer-billing-20261117/final-tests-evidence.json).

## Remaining scope

This closes the protected prepaid-customer correctness gap from the November 16
Step 3 report. The older ordinary-request SQL-budget failure remains recorded and
was not reclassified or rerun here. This is a focused correctness gate, not a full
regression, latency, customer relevance or production release qualification.

Protected selectors still add no per-filter fee; pricing counts the existing
`filters` array. The rollout pricing decision remains open. Automatic identifier
extraction, ambiguous unit interpretation, reviewed aliases and typo correction
remain future development/investigation work. No customer-panel interface or
automatic query expansion is added by this follow-up.
