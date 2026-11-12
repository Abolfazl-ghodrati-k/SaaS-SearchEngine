# Search feature checkpoint — 12 November 2026

Latest update: self-service accounts, prepaid IRR wallets, agreements, mock payments
and billed search are implemented at schema 0088. See the [API flow](p1/ACCOUNT_BILLING.md)
and [focused verification](p1/ACCOUNT_BILLING_VERIFICATION.md).

Later update: automatic first-index setup and a default search configuration are
implemented at schema 0087. See [behavior](p1/AUTOMATIC_INDEXING.md) and
[focused live verification](p1/AUTOMATIC_INDEXING_VERIFICATION.md). The earlier
checkpoint evidence below is preserved with its original scope.

This checkpoint preserves the local application feature work and the [account-to-search walkthrough](user-catalog-search-flow.html). It does not certify benchmark readiness or authorize a campaign.

The changes cover indexed request authority and generation pins (migration 0084), compact indexed hits and offer retrieval, contextual facet policy/search/continuation state (0085), and contextual request preparation (0086). Source ownership, authenticated release, bounded state and transaction completion have corresponding tests. Indexed serving and Kafka remain disabled by default in Settings; deployment configuration controls their use.

Benchmark-only instrumentation was removed before this checkpoint. Local benchmark evidence, private fixture state, rollback backups and temporary helpers are excluded from publication. Account signup and tenant-ID allocation remain external provisioning responsibilities; the HTML walkthrough distinguishes these from implemented backend behavior.

Verification performed for this checkpoint:

- Ruff lint and format checks passed for all 47 changed Python source, migration and test files.
- Newly added test modules plus `test_indexed_budget_transactions.py`: 136 passed, 74 skipped, 2 dependency deprecation warnings. Tests requiring live services were skipped by their existing guards.
- A broader selection also ran: 148 passed, 91 skipped, 77 setup errors because database/auth settings were absent. This was not a passing integration run, and no assertion was weakened to hide those errors.
- HTML section anchors and all 20 navigation/source links resolved locally. Browser visual preview was unavailable under the browser file-URL policy.
- `git diff --check` passed. No new live dependency validation, deployment, benchmark campaign or readiness claim is included.
