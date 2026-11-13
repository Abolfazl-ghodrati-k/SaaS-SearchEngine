# Account and prepaid billing verification — 12 November 2026

This records focused verification of schema 0088 and the account-to-search feature.
It is not production, load-test or real-payment qualification.

## Passing checks

A fresh isolated PostgreSQL database migrated through all revisions to 0088. Empty
0088 downgrade to 0087 and upgrade back to 0088 also succeeded. Application-role
requests, not administrator connections, exercised authentication and finances.

An isolated container ran this selection against real PostgreSQL and OpenSearch:

```text
pytest -q tests/test_customer_accounts.py tests/test_acceptance.py \
  tests/test_search.py tests/test_api_roles.py tests/test_profile_search.py \
  tests/test_http_telemetry.py --disable-warnings --maxfail=1

100 passed, 3 warnings in 354.14s
```

The selection includes 14 account/billing checks and 86 existing regression cases.
Coverage includes account provisioning, credential rotation/reuse, password
recovery and revocation, agreement gating, repeated/concurrent payment
confirmation, refund idempotency, row-level tenant isolation, financial write
permissions, search debit/replay/failure compensation, concurrent overspend
prevention, expired reservation recovery, v1/v2 page pricing, facet continuation,
and prevention of billing bypass through an additional source. Existing cursor
crash, release, quota and engine-corruption tests also passed. The dependency
resource audit passed in the isolated process/container environment.

The account-to-published-search test launches the ordinary projection, indexing
and automatic-indexing worker processes. Customer state is created through HTTP;
no administrator mutation provisions or advances the customer's business flow.
Fixture cleanup uses administrative credentials only after the workers stop.

The standalone `scripts/account_to_search.py` also passed over real HTTP against
Uvicorn and those same ordinary worker roles, with local email/payment mocks:

- Signup, email verification and login succeeded.
- Current Persian prepaid agreement was accepted through the contract endpoint.
- A 1,000-IRR payment was confirmed twice and returned the same paid mock receipt.
- An item was ingested and published through canonical mutation endpoints.
- Automatic setup reached ready without per-customer database changes.
- Search returned the published Saffron tea item and cost 32 IRR.
- The wallet balance was 968 IRR after both the search and its identical retry.

Ruff lint/format, strict mypy for the new account code and changed search boundary,
`git diff --check`, Compose configuration validation and documentation link checks
passed. OpenAPI exposes `Idempotency-Key` on all four billable search operations.

Temporary services and their test data were removed. Existing pilot/development
services and databases were not migrated or redeployed by this verification.

## Scope

See the [API guide](ACCOUNT_BILLING.md) for introductory rates, legacy workload
compatibility and recovery behavior. Real SMTP delivery, a real payment gateway,
tax invoices and production capacity were not qualified. Mock payments move no
real money. Existing production and rollout gates remain unchanged.
