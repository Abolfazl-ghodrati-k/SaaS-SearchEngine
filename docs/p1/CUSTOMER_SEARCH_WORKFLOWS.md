# Customer-owned search configuration and catalog workflows

Implemented 2026-11-15 against the API-key backend/customer-panel working trees.
The backend requires schema **0101**. Apply `alembic upgrade head` to the intended
application database. For databases already migrated by the original customer
branch to **0091** or **0092**, run
`alembic upgrade head --tag legacy-customer-workflows`. This applies the missing
main migrations and keeps existing API keys and rollout records. Databases on
main's migration history use the standard upgrade command.

## Public customer APIs

- `GET /v1/search-configuration`: active immutable configuration, compilation,
  generation and contextual facet policy. An unconfigured customer receives
  `{"active":null}`.
- `POST /v1/search-configuration/rollouts`: enqueue a deployment with `rollout_id`
  (UUID), saved `registry_id`/`registry_revision`, and a `facets` policy template.
  The server binds compilation/digest/revision; the customer supplies taxonomy,
  category scopes, attribute filters, facet definitions and defaults.
- `GET /v1/search-configuration/rollouts/latest`: recover phase and error status.
- `GET /v1/catalog-collections/{kind}?after=...&limit=50`: source-owned item,
  brand, model, taxonomy, category, group, offer or inventory records. Results are
  ordered by ID; `next_after` is the continuation. Limits are 1–100.

These endpoints require a customer account. Integration keys retain their existing
search/catalog capabilities and cannot deploy configurations or manage accounts.
Publication of a lexical registry revision remains separate from deployment.
Existing catalog/canonical mutation and v2 search APIs are reused unchanged.

## Deployment behavior

The existing automatic-index coordinator also processes persisted customer rollout
jobs. One deployment is admitted per tenant. Exact UUID/body retries recover the
same job; changed inputs conflict. Invalid facet configuration is rejected before
queueing. Each stage reuses the existing compilation, serving-baseline, planning,
construction, rebuild, catch-up, validation and activation fences. The current
search generation stays active until activation succeeds. Source revocation or
serving changes fail closed. A failed job exposes `needs_attention` and its error.
The coordinator can restart and resume persisted work; no customer token is saved.

The new table has forced tenant RLS, source/registry foreign keys, a unique running
job index and leased worker updates. A nonempty history prevents downgrade.
Empty-index validation now expects empty aggregation maps, while unexpected or
foreign documents still fail. This allows configuration publication before the
first product without fabricating a document to pass validation.

## Customer panel

Configuration supports custom categorical/numeric/boolean/text attributes, catalog
fields, weights, capability toggles, per-category attribute selection, facet defaults,
priority and page limits. Shared fields receive distinct scoped facet identities.
Publish changes starts the recoverable workflow and displays draft/active revisions
and current phase/errors.

Catalog management provides paginated product browsing, typed attribute editing,
category/brand/model/group references, and structured entity management for brands,
taxonomies, categories, models, groups, inventories and offers. Existing bulk JSON/
Excel imports continue to accept catalog data. Supported mutation APIs preserve
receipts, ownership, CAS revisions and uncertain-response replay behavior.

The playground uses v2 contextual search, configured category scopes, dynamic facet
values/counts, multi-select filters, range and typed filters, sorting, facet-more,
result pagination and context release. Both languages and existing billing quotes
are retained. Facet counts use all selected filters, not drill-sideways counts.
The existing maximum groups, fields, scopes and candidate limits are enforced.

## Verification and retained local environment

`qualification/customer_workflows/verify.py` verifies the API-only onboarding,
configuration, empty-index activation, generic attribute ingestion/filtering,
facet-more, pagination, tenant isolation and reconfiguration lifecycle. It uses
synthetic identities and preserves its data. `verify_restart.py` additionally
restarts only the owned development coordinator and verifies the same job resumes.
Neither script directly writes SQL or OpenSearch documents.

Local development API: http://127.0.0.1:8003
Customer panel: http://127.0.0.1:3001
Owned Compose project: `jooya-customer-workflows`
Private Compose, credentials and verification results:
`/home/babi/.local/share/jooya/customer-workflows-20261115/` (restricted directory).
Database/search storage uses named Docker volumes. Preserve this environment for
independent QA and owner inspection. Earlier QA resources remain separate.

Developer verification is not independent acceptance of the 604-product happy
flow. Antigravity must test current working files/image/schema and preserve raw
results, including API or UI blockers, without database workarounds or teardown.
