# Phase 2, Step 3: protected identifiers and exact constraints

Recorded: 2026-11-16. The owner assigned the next development step after Persian
normalization. This is an explicit API contract for caller-declared identity values,
not automatic interpretation of arbitrary search text.

## Resulting behavior

POST `/v1/search` and first-page POST `/v2/search` accept optional
`protected_identifiers`. Each supplied identity is a mandatory exact condition.
Missing or contradictory identities return a successful empty result, even if the
title or description contains a similar model or parts of the SKU. Protection never
widens an absent code into another product.

**When identifiers are supplied, `q` affects ranking within the protected set.**
The supplied identities and existing structured filters determine which products
qualify. Put required colors, capacities, sizes, prices and stock conditions in
filters; words in `q` do not become additional hard constraints. A nonblank `q`
remains required by the existing request contract.

Omitting protection, or sending an empty list, retains the old lexical behavior,
serialized request shape and query fingerprints. Legacy GET `/v1/search` remains
the existing title-only lexical endpoint. No customer-panel UI is changed here.

## Request example

The names below must already exist in the tenant's immutable compiled registry:

```json
{
  "q": "گوشی سامسونگ",
  "protected_identifiers": [
    {"field": "sku", "value": "SAM-A15-128-BLK"}
  ],
  "filters": [
    {"field": "capacity_gb", "operator": "equals", "value": 128}
  ],
  "size": 20
}
```

`sku` must map to the keyword `identifiers` array. In this example, `capacity_gb`
must be a registered numeric attribute selector for the capacity key, unit `GB`
and scale `0`. A value of 128 under another key, unit or scale does not satisfy it.
The existing numeric contract uses scaled integers, not approximate floating point.

To constrain a known canonical model reference as well as a SKU:

```json
{
  "q": "مدل مورد نظر",
  "protected_identifiers": [
    {"field": "model", "value": "canonical-model-reference-a15"},
    {"field": "sku", "value": "SAM-A15-128-BLK"}
  ]
}
```

Both conditions must hold on the same product. `model` must map to keyword
`model_id`, which contains the canonical reference ID. It is not the human label
`Galaxy A15`. Human-readable model codes may instead be supplied as catalog
`identifiers` if that is the customer's declared data convention.

## Closed protection contract

- At most eight selectors; each logical field may appear once.
- Each selector contains only `field` and `value`.
- Field names resolve against the pinned compiled registry, never a raw engine path.
- Allowed identity paths are only `item_id`, `identifiers` and `model_id`.
- The field must be a keyword with exact or disabled lexical mode and must be
  searchable or filterable. Filter-only keywords are valid; wholly disabled fields
  are rejected. Text, brand/category, offer and attribute selectors are rejected.
- Values are strings of 1–128 characters with valid Unicode and no C0/DEL controls.
  They retain case, punctuation, digit/letter script, leading zeros, significant
  whitespace and Unicode composition. They are not trimmed, NFC-folded or corrected.
- Unconfigured or unsupported selectors return `400 INVALID_PROTECTED_IDENTIFIER`.
  Invalid shape, duplicate fields and invalid values fail request validation.

Exact equality does not establish uniqueness: several products may share a catalog
identifier. Normal pagination and counts apply to all qualifying matches. Tenant,
lifecycle, publication, suppression, source authority, offer eligibility and explicit
filters remain in force; no protected value bypasses them.

Categorical sizes continue to use registered `attributes.value_ids` filters. Numeric
dimensions/capacities use the existing key/kind/unit/scale-correlated attribute
filters. Offer constraints remain in their existing correlated offer predicate.
This delivery does not guess sizes from bare numbers, expand model labels or convert
GB/GiB, storage/memory, shoe/clothing sizes or price units.

## Pagination, facets and persistence

Protected constraints enter the compiled query body and its fingerprint. V1
continuations must repeat the same request and protection with their cursor; removing
or changing protection produces a cursor mismatch. Query text, filters, grouping,
sort and other existing bindings retain their original rules.

V2 retains the raw selectors in the saved contextual request and restores them for
hit and facet continuations. A V2 continuation contains only its opaque cursor;
clients cannot supply replacement selectors alongside it. Facets, totals and selected
offers use the restricted candidate set.

No additional lookup request or engine query is introduced. The feature builds
bounded term predicates from caller declarations; it does not enumerate the catalog
or claim that fewer calls or different predicates improve latency.

The existing billing quote counts entries in `filters`; protected selectors do
not add a per-filter charge. This task changes no tariff or accepted agreement.
Whether protection should incur that fee remains a product decision before customer
rollout. The November 16 route journeys use operator credentials. A
[November 17 follow-up](CUSTOMER_BILLING_VERIFICATION.md) verifies protected
prepaid-customer searches, wallet settlement, retries, cursor pages and refunds.

## Schema and compatibility

The source now requires schema **0091**. The additive migration extends the closed
contextual authority validator for the optional field and checks it against the
same immutable compilation used by the saved policy and generation. It preserves
older normalized requests and existing authority grants, SECURITY INVOKER behavior
and fixed search path. Historical migration 0085 is unchanged.

Upgrade matching development/deployment databases through the normal migration
process before starting this source. This task uses a separate temporary database
for verification; existing running application databases are not upgraded here.
No new analyzer, index mapping, compilation or physical index generation is required.

Downgrade to 0090 refuses while any retained contextual session or lease contains
protected selectors, including expired retained records. Drain/release them through
the supported lifecycle before rollback. The original validator definition and ACL
are restored exactly. Reverting application code also removes this new request
contract; protected profile requests cannot be continued through the older API.

## Verification and remaining evidence

Focused tests cover exact-value spelling, unsupported selectors, omitted/default
compatibility, mandatory tenant/lifecycle conditions, missing/contradictory codes,
model variants, typed size/unit correlation and real engine queries. Real PostgreSQL
tests exercise populated migration preservation, authority validation and rollback.
Route journeys additionally check protected results, cursors, replay, saved contextual
requests and resource cleanup. Results are 64 protected-identifier checks (including
five real-engine checks), 90 PostgreSQL migration checks and four new API journeys
passed. The contextual journey was then extended with facet-value continuation,
replay, exhaustion and release checks and passed again separately. An existing
ordinary-request budget test failed: the committed billing
wrapper adds four SQL statements and one transaction beyond its older expectation.
Its expectation is unchanged and the failure is retained; the combined API run
is not wholly green. Another focused regression run passed 123 tests with 28 optional
live normalization cases skipped. Details and remaining investigation are in the
[investigation log](INVESTIGATIONS.md) and [evidence index](evidence/protected-identifiers-20261116/README.md).

The [customer billing follow-up](CUSTOMER_BILLING_VERIFICATION.md) adds a passing
11-case focused gate and fixes malformed-Unicode billing requests failing before
normal search validation. It preserves the earlier results and known budget failure.

Automatic model/SKU detection, ambiguous free-text size/unit interpretation, duplicate
identifier policy, exact human model-name representation and representative Persian
relevance assessment remain separate investigation work. They are not inferred or
silently enabled by this API option.
