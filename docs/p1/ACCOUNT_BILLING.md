# Accounts, agreements and prepaid IRR billing

Implemented at schema 0088. See [verification evidence](ACCOUNT_BILLING_VERIFICATION.md). New customer accounts can complete signup, verification,
login, agreement acceptance, wallet funding, catalog publication and search through
HTTP. Normal background workers perform projection and automatic index setup. No
per-customer database edits or local provisioning command is required.

## Run the local journey

Use the repository's ordinary Compose environment and workers. `.env.example`
explicitly enables local mock email delivery and payments; both defaults are false
when not configured. Apply migrations and rebuild the API/workers together: schema
readiness in the API-key worktree expects 0091. See [API keys](API_KEYS.md), [local development](LOCAL_DEVELOPMENT.md) and
[automatic indexing](AUTOMATIC_INDEXING.md) for service startup.

```bash
.venv/bin/python scripts/account_to_search.py --base-url http://127.0.0.1:8000
```

The walkthrough calls only public HTTP endpoints. It creates a fresh account,
verifies its mock email token, logs in, accepts the current agreement, confirms a
1,000-rial mock top-up twice, ingests and publishes an item, waits for automatic
index setup, obtains a price quote, searches and retries the same request. It
checks that exactly one search charge was deducted and prints the mock receipt,
results and balance. Supply `ACCOUNT_FLOW_PASSWORD` if you want to choose the demo
account's password. The script does not print access or refresh tokens or passwords.

## Account endpoints

| Method and path | Behavior |
|---|---|
| `POST /v1/auth/signup` | Email, password (12–128 characters), display_name; atomically allocates tenant, owner source `primary`, ownership scope and empty IRR wallet. Returns verification instructions. |
| `POST /v1/auth/email/verification-request` | Resend verification for an email. |
| `POST /v1/auth/email/verify` | Consume a one-time `token`; then log in. |
| `POST /v1/auth/login` | Email/password; returns 15-minute bearer access token, refresh token and account identifiers. Requires verified email. |
| `POST /v1/auth/refresh` | Rotate `refresh_token`; refresh lifetime is 30 days from login and does not slide. Serialize client refreshes. Reusing a revoked/rotated token invalidates the account's sessions and access tokens. |
| `POST /v1/auth/logout` | Revoke all account refresh and access credentials. |
| `POST /v1/auth/sessions/revoke` | Same account-wide revocation. |
| `POST /v1/auth/password/forgot` | Email; generic recovery response. |
| `POST /v1/auth/password/reset` | One-time token and new password; revokes existing credentials. |
| `POST /v1/auth/password/change` | Authenticated current_password/new_password; revokes existing credentials and requires login again. |
| `GET /v1/auth/me` | Authenticated account details. |
| `GET /v1/onboarding` | Agreement, available balance, generation and suggested next action. |

Send `Authorization: Bearer <access_token>` on authenticated endpoints. Tenant and
principal identities come from the credential, never request-body selection.
Signup/forgot/resend responses do not reveal account existence in SMTP mode. Local
mock delivery returns a `mock_token`; this deliberately exposes delivery only when
`AUTH_MOCK_DELIVERY_ENABLED=true`. Verification expires after 24 hours and password
reset after 30 minutes. Both are single-use. Auth attempts are limited in PostgreSQL
per source IP (200) and email (20) per 15-minute window; forwarded IP headers are
not trusted. Passwords use PBKDF2-SHA256 with 600,000 iterations and independent
random salts. Refresh and challenge tokens are stored as SHA-256 hashes.

For email delivery, disable mock mode and configure `AUTH_SMTP_HOST`,
`AUTH_SMTP_PORT`, `AUTH_SMTP_FROM` and optional username/password. STARTTLS defaults
to true. Without SMTP or explicit mock delivery, email operations return 503.
If delivery fails after signup, request verification again. Responses containing
account data or credentials use `Cache-Control: no-store`.

## Prepaid agreement and prices

`GET /v1/agreements/current` returns the complete Persian agreement, version,
SHA-256 digest and tariff. `POST /v1/contracts` requires `version`, `digest`,
`legal_name`, and `accepted: true`. It records the exact text, account principal,
request ID, remote address and acceptance time. Repeating the same acceptance
returns the original contract; a changed legal name conflicts. `GET /v1/contracts`
and `GET /v1/contracts/{contract_id}` retrieve the evidence.

The agreement explicitly states **prepaid IRR wallet**, no postpaid usage or debt,
no negative balance, and insufficient-balance rejection. It records electronic
acceptance; it does not issue a certificate-backed digital signature.

The introductory tariff `irr-intro-v1` is:

```text
cost in Iranian rials = 10
                     + requested page size
                     + 2 × nonempty query word count
                     + 5 × number of filter conditions
                     + 2 × explicitly requested facets
```

The default page size is 20, maximum 100. An `in` or `range` condition counts as
one filter. Default v2 facets have no extra fee; explicitly requested `facets` or
`facet_groups` do. Price depends on the requested page size even when fewer items
match. A successful zero-result search costs the quoted amount. A one-word query
with 20 results per page costs **32 IRR (3.2 tomans)**. A 50-result, two-word query
with two filters and three explicit facets costs **80 IRR (8 tomans)**. Monetary
API values are integers in rials; the API never accepts tomans or floats.

Each hit continuation page uses the first page's frozen quote; the API inherits
the billed size if omitted on v1 continuation. Facet-value continuation uses a
flat 62 IRR tariff (50-result capacity, one facet, no added query/filter charge).
Cursor/context release is free. Failed/invalid requests have no final usage cost.

`GET /v1/billing/tariff` is public. `POST /v1/billing/quote` is authenticated and
accepts `route` (for example `POST /v1/search`) and `request` (the exact search
body). It returns components and total before executing a search. For GET lexical
search, quote `GET /v1/search` with `request: {"q":"..."}`. Cursor quotes require a
cursor previously issued for that account.

Searchia's public Iranian site did not provide a verifiable numeric tariff during
this implementation. This is our chosen introductory price, not a verified claim
to undercut Searchia. Reference: [Searchia](https://searchia.ir/fa).

## Financial endpoints

| Method and path | Behavior |
|---|---|
| `GET /v1/wallet` | Available `balance_rial` and in-flight `reserved_rial`. |
| `POST /v1/payments` | `amount_rial` (1,000–1,000,000,000), `idempotency_key`; requires current agreement. Creates a pending mock intent. |
| `POST /v1/payments/{payment_id}/mock-confirm` | Returns paid status, credits once and creates one immutable mock receipt. Safe to repeat. |
| `GET /v1/payments` | Paginated payment history. |
| `GET /v1/payments/{payment_id}` | Payment and refund status. |
| `POST /v1/payments/{payment_id}/mock-refunds` | Positive amount_rial and idempotency_key. Refunds only up to remaining original payment and available wallet funds; emits an adjustment receipt. |
| `GET /v1/wallet/transactions` | Paginated immutable top-up, search, search-refund and payment-refund entries. Amounts are signed integer rials. |
| `GET /v1/financial/receipts` | Paginated payment/refund receipt records. |
| `GET /v1/financial/receipts/{receipt_id}` | Exact receipt document. |
| `GET /v1/financial/summary` | Balance and totals by transaction kind. |

History endpoints accept `page` (1–10,000) and `page_size` (1–100). Mock payment
creation, confirmation and refund require `MOCK_PAYMENTS_ENABLED=true`. They
transfer no real money, receipts are marked `is_mock: true`, and `tax_invoice:
false`. No real gateway, tax invoicing, bank reconciliation or cash payout is
claimed. Payment confirmation is the explicit development substitute for a real
gateway's verified settlement notification.

Agreement and financial mutation entry points enforce customer ownership.
Application credentials have no direct balance, ledger or receipt write privilege.
Every customer table uses forced row-level isolation. Contracts and financial
history cannot be rewritten by the application role.

## Search charging and recovery

All four billable operations are covered: GET and POST `/v1/search`, POST
`/v2/search`, and POST `/v2/search/facets/more`. Send an `Idempotency-Key` header
(8–128 ASCII letters, digits, `.`, `_`, `:`, `-`) for each new paid request. Reuse it
only for an exact retry of that method, path, query and body. Different requests
with the same key return 409. A pending duplicate returns 409 without executing.
Completed duplicates replay the stored response without another debit. A
refunded request requires a new key. Clients should retain keys through transient
network or database failures; do not generate a new key for an uncertain result.

Before executing a search, PostgreSQL locks the wallet briefly, subtracts the
quoted amount and appends the debit atomically. It releases the lock before engine
I/O, so searches do not hold wallet locks during retrieval. Success stores the
response and cursor quotes before returning it. Errors append a compensating
credit. A process crash leaves a durable reservation. After its 120-second
expiry, the reconciliation worker credits it exactly once, even if the customer
never makes another request. Wallet reads and new searches also recover expired
reservations. This worker behavior requires migration 0099.

Retry a lost settlement response with the original key to recover the stored
result. Successful replays retain the original cursor expiry. If an initial V2
request fails after creating a context and the result cannot be replayed, the
API attempts to release that context immediately. The expiry worker handles
cleanup if the immediate release fails.

Successful responses include `X-Search-Cost-Rial`, `X-Billing-Operation-Id`,
`X-Idempotent-Replay`, and `Cache-Control: no-store`. Insufficient balance returns
402 `INSUFFICIENT_FUNDS` before retrieval. Current-agreement acceptance is required
for new charges.

Existing operator-provisioned workload tenants retain their preexisting unbilled
contract. Every tenant created through public signup is billed, and additional
operator-created sources inside a customer tenant cannot bypass its owner billing
boundary. Migrating existing commercial tenants into customer billing remains an
explicit operator migration, not an automatic reinterpretation of old workloads.

The feature is a functional local mock-payment flow. It does not change the
project's existing production, performance or rollout qualification status.
