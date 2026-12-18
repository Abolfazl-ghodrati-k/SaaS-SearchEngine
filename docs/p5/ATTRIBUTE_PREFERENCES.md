# Step 7 — Offline attribute preferences

The [extractor](../../src/search_platform/product_intelligence/attributes.py)
and [scorer](../../src/search_platform/product_intelligence/preferences.py)
are private Python modules. Existing API processes, category inference, stored
search plans, ranking, pagination and indexes use their original code. No new
startup configuration, migrations or dependencies are required. The
[Step 8 product predictor](PRODUCT_SUGGESTIONS.md) is also offline.

## What changes a score

A caller provides a verified single-source snapshot, the original
`ContextualFirst` request and an accepted [priority plan](CATEGORY_RANKING.md).
`prepare` checks the binding, exact query hash, target paths and incarnation
and head proofs against that snapshot. It skips legacy or missing plans,
protected identifiers, category scopes, sorting, grouping, nondefault matching,
negation, oversized queries and queries with no usable preference. The caller
keeps the existing ranking whenever preparation returns `None`.

Build the brand vocabulary with `AttributeExtractor.from_catalog` over the
selected tenant's products. Reviewed brand names may be supplied directly.
The extractor folds Persian and Arabic spelling and decimal digits only in
derived features. It uses whole tokens and longest phrases. For example,
`کفش مردونه سرمه‌ای سایز ۴۲` provides the attributes men, navy and size 42.
The remaining type tokens are diagnostic and never replace the query.

| Signal | Evidence and limits |
|---|---|
| Color | Shared Persian and English aliases. Cream requires a color marker in free text. After a model or code marker, color extraction pauses until an explicit color marker appears. Multiple conflicting free-text values suppress that preference. |
| Size | Numeric sizes require a size marker in free text. Recognized dimensions, ranges and model numbers are excluded. Numeric and alphabetic scales are incomparable. |
| Brand | Local supplied names. Generic placeholders and collisions with known attribute values or complete category names are excluded from the free-text vocabulary. |
| Audience | Includes Persian colloquial variants. Small size alone gives no information about age. |

Structured values for the exact keys `color`, `size`, `brand` and `audience`
take precedence over title cues. Unrecognized or conflicting evidence can
remain unknown. Separate concepts such as ink color and body color are not
mapped to generic color by their attribute keys. Title wording can still be
ambiguous, particularly for accessories, product finishes and multiple variants.

## Offline scoring contract

```python
from search_platform.product_intelligence.attributes import AttributeExtractor
from search_platform.product_intelligence.preferences import PreferencePolicy, prepare, rank

extractor = AttributeExtractor.from_catalog(bundle.snapshot, catalog_products)
plan = prepare(extractor, request, accepted_category_plan, PreferencePolicy())
if plan is not None:
    ranked = rank(extractor, request, plan, eligible_products_with_raw_lexical_scores)
```

Supply the full set of eligible product and raw score pairs, up to 50,000.
The caller applies tenant, stock, price and other explicit constraints before
ranking. Each product must belong to the same tenant, source and generation.
Do not pass a single page or an already boosted score. Replay checks the
request and extractor revision. The caller must pin the same input products
and scores. The API does not store or replay these offline plans.

The existing priority formula supplies the base. Only in-category matches
receive an adjustment. Each requested attribute gets a normalized share of
the configured cap, with equal weights by default. Exact agreement earns
that share, a related value earns one quarter, unknown earns zero, and a
contradiction loses half. Related colors currently include blue and navy,
and red and burgundy. Title evidence receives a 0.6 multiplier. The default
cap is 0.10 and the maximum is 0.12. Even the maximum penalty keeps
in-category results above all other items. Lexical evidence can still
outweigh an attribute preference within the category. Item ID breaks ties.

## Reproduce the offline controls

From the repository root, use a previously verified fixture, its profile
directory containing `catalog/`, and a fresh output directory.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.product_intelligence.preferences \
  /private/fixture/sample.json /private/profiles /private/new-attributes \
  --pins docs/p5/evidence/category-profiles-20261211.json
```

The [verification record](evidence/product-intelligence-20261212.json) covers
the frozen 50,000-product sample. Sample bytes and the profile corpus digest
were checked independently. The extractor found 22,103 usable supplied brands,
20,691 audience cues, 2,058 color cues and 147 size cues in titles. The last
three counts describe inferred evidence. Structured color and size fields are
absent on this fixture.

Four controls used title-token overlap and equal starting lexical scores to
isolate the adjustments. All retained the same eligible IDs and kept category
matches first. For `کفش مشکی`, 53 of the 1,348 matching footwear products
had matching color evidence, 1,244 had unknown color and 51 had conflicting
evidence. The unknown products received zero adjustment.

Live activation requires an independent comparison against the frozen baseline,
an engine implementation for the whole eligible set, pinned feature versions
and cursor tests. These controls do not establish relevance gains or serving
latency.
