# Customer integration API keys

API keys are installed by migration **0100**. Use `alembic upgrade head` to
prepare the database for the current application. The
[customer workflows guide](CUSTOMER_SEARCH_WORKFLOWS.md) covers databases already
running the original API-key migrations.

Customers use the customer dashboard's **Developers → Integration API keys** to
create a named key, select permissions and choose 30, 90 or 365 days of validity.
The API also supports any whole number of days between 1 and 365; the default is
90. Up to 20 unexpired, unrevoked keys may exist per tenant. Rotate by creating
and deploying a replacement before revoking the previous key.

The complete key is returned once, by `POST /v1/api-keys`. Copy it into the
customer application's server-side secret store. The dashboard does not retain
the full key after dismissal/navigation, place it in browser storage, or include
it in its React Query metadata cache. Use HTTPS outside local development.

```sh
curl -X POST "$SEARCH_API_URL/v1/search" \
  -H "Authorization: Bearer $SEARCH_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: unique-request-id' \
  -d '{"q":"running shoes","size":20,"filters":[]}'
```

Search retains normal agreement, prepaid wallet, idempotency, admission and
tenant-isolation requirements. An API key never provides free search.

| Permission | Allowed operations |
| --- | --- |
| `search:read` | GET/POST v1 search, POST v2 search/facet-more, cursor/context release, billing quote |
| `catalog:read` | Indexing status, owned item scope, item/entity and catalog reads, canonical checkpoint, bulk status/outcomes |
| `catalog:write` | Canonical/catalog mutations, object upload, bulk creation/chunks/records/validate/commit/abort, publication |

Scopes are independent. For example, an importer that also polls its progress
needs both catalog scopes. Unknown routes and methods are denied. Keys cannot
log in, refresh sessions, create/manage other keys, access account data, accept
agreements, view or fund wallets, manage configuration/generations, or administer
the platform. They are private server credentials, not public storefront keys.

## Management API

Management requires the verified customer's account bearer token. API keys are
explicitly denied access even when all integration permissions are present.

- `POST /v1/api-keys`: `{ "name": "Storefront", "scopes": ["search:read"],
  "expires_in_days": 90 }`; returns 201 with metadata and the one-time `secret`.
- `GET /v1/api-keys?page=1&page_size=20`: returns newest-first metadata only;
  pages are bounded to 100 entries. No secret or hash is exposed.
- `POST /v1/api-keys/{key_id}/revoke`: returns revoked metadata; repeated
  revocation is idempotent. Another tenant's key returns 404.

Responses use `Cache-Control: no-store`. No secret-retrieval endpoint exists.
If the creation response is lost, revoke the named entry and create another.
Demo dashboard sessions cannot create operational keys.

## Verification and revocation

The opaque `jya_…` credential contains a random identifier and a separate
256-bit random secret. Only its SHA-256 digest is stored. A restricted database
function resolves a valid, unexpired, unrevoked key to its registered tenant,
source, principal and permissions; it also verifies the account and active
source registration. RLS and the existing authenticated transactions remain in
force. Application and worker roles cannot select stored hashes or write key
records directly. An API key has no token-issuing capability.

Resolution occurs once at each HTTP request's start, including before prepaid
reservation or replay. Revocation/expiry prevents subsequent requests; a request
already admitted may finish. No positive authentication result is cached across
requests. The additional key lookup is a real database operation and has not
been performance-qualified.

Keys are independent of dashboard sessions: logout, password change and refresh
rotation do not revoke them. Disable the source registration to block every
credential for that source, or revoke individual keys explicitly. Source/principal
changes also invalidate mismatching keys. Existing account JWT verification and
workers' internal JWTs retain their existing format.

## Validation and rollout

Unit tests cover format/entropy separation, fail-closed capabilities, request
caching boundaries and unchanged JWT verification. PostgreSQL integration tests
in `tests/test_customer_api_keys.py` cover create/use, secret non-disclosure,
tenant fencing, expiry, source disablement, session independence, idempotent
revocation, stored-hash access denial and prepaid billing preservation.

Those database tests require a separate disposable database migrated to head.
Never point them at retained benchmark or customer databases: their shared
fixture clears test rate-limit state. Do not deploy or migrate while the current
Antigravity campaign is running. The developer's database checks and production
build now pass; independent QA and live engine acceptance remain rollout gates.
See [the current delivery](CURRENT_APPLICATION_READINESS_20261114.md). A downgrade
refuses to discard key history.
