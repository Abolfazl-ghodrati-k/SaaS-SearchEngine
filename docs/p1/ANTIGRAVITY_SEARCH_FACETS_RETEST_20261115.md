# Resume independent customer-search happy-path QA

The owner explicitly requested implementation followed by your independent QA.
Implementation is ready. START TESTING NOW; do not merely rewrite a test plan.

Read CUSTOMER_SEARCH_WORKFLOWS.md and
CUSTOMER_SEARCH_DEVELOPER_VERIFICATION_20261115.md beside this file. Then read the
owner-approved detailed assignment at:
/home/babi/Documents/Docs/search engine/prompts/qa-customer-defined-search-facets-20261115.md
Its owner amendments (API-only, larger dataset, retention) remain binding. The
following target information supersedes its old image/schema/environment references.

## Exact current target

Backend working tree: /home/babi/Documents/Codes/SaasSearchEngine-api-keys
Dashboard working tree: /home/babi/Documents/Codes/Saas-SearchEngine-Customer-api-keys
Image: search-platform-customer-workflows:20261115
Immutable ID: sha256:6da4f333555b0c8b5742bcd995a6395a15a53dd9cb1e8a847014ffdf247184a6
Schema: 0092 (already migrated through the normal application migration on the NEW owned environment)
Backend URL: http://127.0.0.1:8003
Customer dashboard: http://127.0.0.1:3001
OpenAPI: http://127.0.0.1:8003/docs
Owned project: jooya-customer-workflows
Private retained configuration, restricted test credentials and service inventory:
/home/babi/.local/share/jooya/customer-workflows-20261115/
Source identities: docs/p1/customer-search-workflows-evidence-20261115/source-manifest.json

The earlier QA environment on ports 8002/5434/9202 and all pilot/admin/retained
benchmark resources remain separate and protected. Do not replace their data,
migrate them, stop them or overwrite their tags. Do not edit application code.

## Non-negotiable execution boundaries

Use existing customer-facing HTTP APIs or dashboard actions for ALL business
operations: signup, mock funding, primary source/key access, taxonomies/categories,
products/attributes/offers/inventories, configuration, weights, facets and rollout.
NO manual database writes, table truncation/reset, role/grant changes, internal
service/SQL function calls, direct OpenSearch seeding or endpoint implementation.
The environment is already bootstrapped: no database provisioning is needed.
Read-only inspection may corroborate results. If a public API is missing or fails,
report BLOCKED with the exact request/response and the customer step it prevents;
continue unaffected checks. Preserve failing attempts instead of wiping them.
Correct fixture mistakes through APIs or create a new synthetic customer through
signup. Disclose the previous TRUNCATE incident and do not reuse its result claims.

Create fresh Customer A/B through APIs, each with 150 phones +150 clothing products,
plus two ranking probes each (604 products total). Preserve existing developer and
prior QA customers. Reproduce the golden records and exact independently computed
large-corpus results, random generic attribute and cross-tenant cases from the
owner-approved assignment. Save private login details separately for the owner.

## Test the implemented workflow

- Preview/save registry revisions, define generic attribute keys/types/units,
  category profiles/facets, and publish through POST /v1/search-configuration/rollouts.
  Poll GET /v1/search-configuration/rollouts/latest; verify actual active identities
  through GET /v1/search-configuration. Saving alone must not alter serving.
- New-customer empty-index publication is supported. A reliable sequence is create
  category references, save/publish custom configuration, wait ready, then import
  products. Also test a configuration/weight change after products exist. If you
  import first, wait for initial automatic setup before requesting a new rollout.
- Exercise the dashboard's attribute editor, category facet controls, Publish
  changes/status, product/category/brand/offer/inventory forms, bulk import and
  v2 playground. Explicitly verify button actions, API proxy calls, billing quotes,
  selecting a facet, clearing filters, ranges, sorting, pagination and facet-more.
- Attribute fields shared across categories require distinct facet IDs. The panel
  generates these; logical field IDs and facet IDs may differ. Counts/filters must
  follow the configured mapping rather than a hardcoded attribute name.
- Check exact product sets/counts, all-selected-filter facet counts, duplicate
  offers, same-offer predicates, missing/multi-valued attributes, bounded facet
  enumeration, controlled weight changes after activation and tenant isolation.
- Inspect Persian/English desktop/mobile behavior. Report missing customer actions
  separately from API-only acceptance. Use real public HTTP and running workers;
  TestClient or internal function invocation does not replace the customer flow.

The developer's 51 focused backend tests, 57 panel tests and small live API/browser
checks are evidence to review, not your independent acceptance. Your report must
link fresh raw assertions/output. Do not mark ranking/facets PASS from script source
or unexecuted assertion text. Record NOT TESTED or BLOCKED honestly.

## Retain the environment for the owner

DO NOT tear down or delete customers, datasets, indexes, volumes, networks, API,
dashboard or required workers. Leave all test data and services running even if a
feature is BLOCKED, whenever safe. No destructive cleanup and no full-size load
benchmark. Preserve sanitized evidence and failed runs. Supply verified URLs,
private credential-file path, dataset counts and exact ready-to-copy example
queries/filters plus a manual UI walkthrough. Verify login and service health
before saying the owner can test. Start execution and acknowledge this assignment.
