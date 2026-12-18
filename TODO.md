# Search engine TODO

## Phase 5 — category prediction algorithm

Use these nine steps for the algorithm. The older evidence files retain their
original development sequence. Within a step, rerun the queries tied to its
failure mode and regressions. Reserve the complete benchmark for Step 9.
Keep prediction in memory, use tenant-local evidence, preserve the original
query and explicit intent, and fall back to ordinary lexical search when uncertain.
Keep the shared resolver contract available for an optional classifier.

### Step 1 — Automatic brand recognition

- [x] Detect brands in search queries using each tenant's catalog. [Implementation and replay](docs/p5/QUERY_CATEGORY_PREDICTION.md#tenant-brand-recognition)
  - Build a tenant-specific dictionary from structured brand names, including multiword names. Normalize Persian and Arabic spelling variants.
  - Preserve the product type when a recognized brand has no products in that category. Keep the brand in lexical ranking without imposing a hard filter.
  - Prefer a supported category interpretation over a matching brand. Ignore the overlapping brand evidence. A brand without an independent category reading cannot trigger priority.
  - Focus follow-up query tests on missed brands such as `ریمل مای` and `رنگ مو لورآل` and the `پیانو` brand/category collision. Track failures after successful brand detection under the step responsible for the remaining issue.

### Step 2 — Automatic product-type discovery

- [x] Discover product types automatically from each tenant's catalog during indexing. [Implementation and replay](docs/p5/QUERY_CATEGORY_PREDICTION.md#automatic-product-type-discovery)
  - Extract recurring words and multiword phrases from categorized titles without requiring a manual product dictionary. Store per-category document counts and phrase positions in tenant profiles.
  - Give consistent early placement more weight alongside category specificity and support. Account for titles beginning with brands, marketing phrases or model numbers.
  - Estimate how often each term names a product or modifies one using its position and the range of product types it accompanies in each tenant's titles. Use query context to resolve its role and keep modifiers in lexical ranking.
  - Verify that `نبات زعفرانی` favors rock candy and `عسل زعفرانی` favors honey. Within each product type, rank saffron-flavored matches first.
  - Evaluate thresholds that account for category diversity so less common products in broad categories can qualify.
  - Test `زعفران` as a product, an ingredient in `عسل زعفران` and a topic in `کتاب تاریخ زعفران`. Include multiword types, unfamiliar tenant vocabulary and brand-first titles. Compare coverage and false predictions with the resolver baseline.

### Step 3 — Compound category understanding

- [x] Recognize individual product types within compound category names. [Implementation and replay](docs/p5/QUERY_CATEGORY_PREDICTION.md#compound-labels-and-persian-spacing)
  - Extract candidate phrases on either side of conjunctions and commas. Validate each against tenant product titles before using it independently. Preserve the full label and avoid splitting fixed expressions.

### Step 4 — Persian language and spelling intelligence

- [x] Support [catalog-backed spacing variants](docs/p5/QUERY_CATEGORY_PREDICTION.md#compound-labels-and-persian-spacing).
  - Match joined, spaced and half-spaced forms against catalog-supported phrases while preserving the original search text. Prefer literal matches and pass plausible alternatives to query-time ranking.
  - Use a [tenant-supported title spelling](docs/p5/CATEGORY_RANKING.md#catalog-supported-spacing-in-retrieval) in the same V2 search so fully joined product names can retrieve matches. Keep the original query and all filters.
  - Verify that `کیسه ابگرم طبی`, `کیسه آب‌گرم` and `کیسه آب گرم` resolve to Digikala's `پد و کیسه آب گرم`. Check that `کیسه خواب` and `کیسه` alone do not trigger this category.
- [x] Apply conservative corrections for repeated letters, homophones and known colloquial modifiers.
- [x] Extend colloquial-to-formal alternatives beyond known modifiers. [Revision 12](docs/p5/CATEGORY_CONTEXT.md) checks `زعفرون → زعفران` and `گلدون → گلدان` against local evidence and retains the original query.

### Step 5 — Numeric and attribute understanding

- [x] Use [measurement evidence](docs/p5/QUERY_CATEGORY_PREDICTION.md#joint-category-and-product-evidence) for capacity, weight, volume and dimensions across Persian, Arabic and Latin digits.
  - Recognize numeric attributes such as capacity, volume and dimensions in joined and spaced forms. Use them to distinguish product types while preserving the original search text.
  - Verify that `چادر ۴ نفره` and `چادر ۴نفره` favor `تجهیزات اسکان` on Digikala. Test explicit play tents, ambiguous `چادر`, unrelated product types and tenant isolation. Compare coverage and false predictions with the resolver baseline.
- [x] Recognize common sizes, colors and materials as supporting context. Preserve explicit constraints and avoid treating attribute-only queries as types.
- [ ] Qualify the [offline attribute scorer](docs/p5/ATTRIBUTE_PREFERENCES.md) before enabling attribute scoring in V2.

### Step 6 — Combined evidence scoring

- [x] Score category names, synonyms and product evidence together for every query. [Implementation and replay](docs/p5/QUERY_CATEGORY_PREDICTION.md#joint-category-and-product-evidence)
  - Use each tenant's precomputed in-memory term frequencies to find candidates even when a category name already matches. Avoid recursive product searches and extra database or OpenSearch calls.
  - Evaluate support for each candidate independently. Retain lexical ranking when no interpretation has enough evidence.
- [x] Consider complete phrases, hierarchy, query order and repeated title starts together. Require evidence for accessory relationships and handle design motifs such as `خط کش طرح پیانو`. See [revision 10](docs/p5/CATEGORY_STEP9.md#what-changed-during-evaluation).
- [x] [Require stronger title evidence for accessory priority](docs/p5/CATEGORY_CONTEXT.md) and check `قاب گوشی`, `سیم ویولن` and `کیف لپ تاپ` on Digikala.
- [ ] Test physical compatibility and coverage on a catalog with verified matching accessory inventory.

### Step 7 — Dynamic multi-category prediction

- [x] Combine categories at query time without requiring groups defined at indexing. [Implementation and replay](docs/p5/QUERY_CATEGORY_PREDICTION.md#query-time-category-combinations)
  - Use tenant labels, hierarchy and product evidence to identify branches of the same product type. Respect explicit audience and category selections.
  - Give compatible branches equal category priority in one result list. Let lexical relevance determine order across branches. Apply priority once per product and preserve totals and pagination.
  - Test that `شلوار جین آبی` can surface both men's and women's jeans while `شلوار جین زنانه آبی` prioritizes women's jeans. Verify that `سیم ویولن` favors strings.
  - For distinct meanings, include each category that independently clears a tested evidence threshold and has relevant matches. Show a short group of strong results per meaning, ordered by evidence, so the first page represents multiple credible interpretations. Preserve category IDs and stable pagination.
  - Test `قلم` on a tenant with ungrouped styluses, writing pens and brushes. Include unfamiliar queries, unavailable categories, overlapping products and weak evidence. Return ordinary lexical results when no category qualifies.
- [x] Verify explicit `قلم لمسی` and separate makeup and art uses of `پالت` on [independent test catalogs](tests/test_category_optimization.py). Digikala still abstains for `پالت`.

### Step 8 — Interactive category suggestions

- [x] Offer selectable category suggestions alongside results for ambiguous queries. [API and focused preview](docs/p5/CATEGORY_RANKING.md#selectable-category-suggestions)
  - Show meaningful labels such as `قلم لمسی`, `قلم نوشتاری` and `قلم‌مو` only for supported categories with results. Show results immediately without requiring a selection.
  - Apply the chosen category as an explicit scope, preserve the query and other filters, and let the shopper clear the selection to restore the combined view.

### Step 9 — Evaluation and optimization

- [x] [Rerun the frozen 321 queries and a fresh 24-query set](docs/p5/CATEGORY_STEP9.md). Compare lexical and category-aware V2 search with blind AI grades and page satisfaction.
- [x] Measure category precision, recall and coverage, ranking quality, diversity, suggestion accuracy, latency, memory and profile-building overhead.
- [x] Exercise multiple synthetic tenant catalogs, isolation, filters and stable cursor replay. Keep the original abstention labels for the main benchmark.
- [x] Meet the ≥95% family precision and ≤5% incorrect confident prediction goals. Revision 13 reached 97.1% and 2.9%.
- [x] [Replay both cohorts and investigate the nine earlier page regressions](docs/p5/CATEGORY_CONTEXT.md).
- [x] Address the V2 correction failure on OpenSearch 3.8 for new nested-offer indexes and investigate resolver timeouts. See [stability and deployment](docs/p5/CATEGORY_REV13.md#stability-and-deployment).
- [x] Reach ≥60% coverage and ≥70% predictable-query recall. [Revision 13](docs/p5/CATEGORY_REV13.md) reached 63.6% and 70.5% with zero page losses on the 321 queries.
- [x] Evaluate a tenant-local title classifier through the existing resolver after rule-based optimization.
- [ ] Review the remaining 82 predictable fallbacks and six incorrect predictions. Measure timeouts and nested-offer throughput under load.
- [ ] Repeat on a second real merchant catalog with fresh independent judgments and sustained load before broad rollout.

## Future phases

- [ ] Defer behavioral category ranking and user-specific category weights until their respective phases.

## Future personalized search

- [ ] Revisit personalized category prediction using available, permitted interaction history. Keep the shared category ranking as the fallback for shoppers without usable history.
