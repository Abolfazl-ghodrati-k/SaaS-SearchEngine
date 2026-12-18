# Persian retrieval and ranking evaluation

18 December 2026 · Resolver revision 12 · Digikala

**Keep ranking off by default.** The predictor made five more acceptable
decisions and one fewer incorrect decision than [revision 10](CATEGORY_STEP9.md).
Coverage and recall remain below the rollout thresholds. Apply migration
0114 before running this application version.

## Category decisions

| Metric on the original 321 queries | Revision 10 | Revision 12 | Target |
|---|---:|---:|---:|
| Coverage | 47.0% | 155/321 (48.3%) | ≥60% |
| Family recall | 51.6% | 150/281 (53.4%) | ≥70% |
| Family precision | 96.0% | 150/155 (96.8%) | ≥95% |
| Incorrect confident decisions | 4.0% | 5/155 (3.2%) | ≤5% |

Of the 155 accepted predictions, 144 matched an expected category and six
matched an allowed family. There were 166 fallbacks. The remaining 131
misses need further investigation. On the separate 24 queries, the resolver
accepted 17 of 18 predictable requests, all correctly.

## First-page quality

| Cohort | Lexical P@1 | Revision 12 P@1 | Changed top tens | Wins | Losses |
|---|---:|---:|---:|---:|---:|
| Original 321 | 51.4% | 60.4% | 88 | 64 | 2 |
| Development 221 | 51.1% | 59.3% | 57 | 40 | 2 |
| Original test 100 | 52.0% | 63.0% | 31 | 24 | 0 |
| Separate 24 | 62.5% | 66.7% | 6 | 4 | 0 |

Across the 321 queries, mean page satisfaction rose from 4.71 to 5.33
against lexical search. Strict P@1 rose from 59.8% in revision 10 to
60.4% in revision 12. P@3 and P@10 slipped slightly from 55.1% and 47.1%
in revision 10 to 54.9% and 46.9%.

All [nine earlier regressions](CATEGORY_FAILURES.md) kept the lexical
first item. Five restored the exact lexical top ten. The backpack, shaver
and card-wallet pages tied on satisfaction, and the eyebrow razor page
improved. Two different development queries, `تیشرت زنانه` and
`رژ لب مدادی`, lost one satisfaction point each. The new lists still
contain matching products. Review the near-duplicate titles and variety
with human judges before further tuning.

## Retrieval checks

The [resolver](QUERY_CATEGORY_PREDICTION.md#resolver-revision-12) uses the
tenant's recurring title starts and taxonomy to decide whether to offer an
alternative. The [ranking plan](CATEGORY_RANKING.md#context-and-correction-plans)
keeps the original lexical clauses and filters. A correction can add matches
within the selected categories while a literal plan only reorders matches.

| Query | Lexical hits | Revision 12 hits | Observation |
|---|---:|---:|---|
| `گلدون` | 1 | 11 | Both ordinary and handmade vase categories qualified. A ceramic vase ranked first. |
| `زعفرون` | 0 | 15 | The leading item was saffron. |
| `ریمیل ضد آب` | 585 | 602 | Mascara moved ahead of a waterproof shoe cover. The first title did not confirm water resistance. |
| `شلوار لی زنانه` | 10,429 | 10,429 | Women's jeans replaced a children's watch at rank one. |
| `روژ لب مایع` | 291 | 291 | Liquid lipstick replaced lip gloss at rank one. |

For `پیراهن مردانه سایز XL`, a men's shirt ranked first. The title alone
cannot establish whether XL is available. The weaker audience boost keeps
unrelated items that happen to match a size code from receiving priority.

The [earlier replay](GEMINI_REVIEW_REV11.md) found 17 mascara starts,
three eyebrow mascara starts and one accessory start. Revision 12 accepts
the dominant reviewed type. The product's attributes still need separate
evidence. The offline attribute scorer remains disabled.

The title rules protect accessory requests against generic category boosts.
On this sample, `قاب گوشی` and `کیف لپ تاپ` fell back to the original 65
and 1,812 results respectively. Both first results were poor. The top ten
for `سیم ویولن` stayed lexical and the first result was a violin.
Physical compatibility still needs testing against verified matching inventory.

## Verification conditions

Gemini verified all 405 category and P5 evaluation tests in two processes
(70 and 335 passes, no skips). Ruff lint and format, strict mypy on the
resolver and ranking modules, the tracked diff whitespace check and all
ten SHA-256 checks passed. The PostgreSQL migration and V2 journey tests
used isolated dependencies. The host test runner used a dedicated systemd
scope to distinguish test descendants from unrelated workstation processes.

The disposable OpenSearch 3.8.0 node used
`search.concurrent_segment_search.mode=none` for the recorded replay.
With the default `auto` setting, a V2 search with `suggest_corrections`
intermittently returned 503. The engine reported a null hit in
`InnerHitsPhase` while collecting `top_hits` under a global aggregation.
The transient setting affected only this node. Keep the default-mode
failure open for investigation before deployment. No production cluster
settings changed.

An earlier combined run also returned no plan for `شربت پرتقالی`.
The discovery, joint-scoring and context tests passed together on the
same file hashes in a separate process. The cause of the intermittent
abstention is unconfirmed.

## How to reproduce

The [evidence](evidence/category-context-20261218.json) stores the profile
digest, ten file digests, ranked IDs, counts, new grades and four extra
controls. The [scorecard](evidence/category-context-summary-20261218.json)
can be reproduced offline from the repository root.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.context_scores
```

For a new replay, use the verified schema 1.3 profile, archived Step 6
sample, a disposable OpenSearch 3.8.0 node on loopback and an unused output
path. The replay creates and deletes a unique index.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.context_replay \
  "$STEP3_BUNDLE" "$P5_STEP6_RUNTIME/fixture_50k/sample.json" \
  "http://127.0.0.1:$PORT" "$NEW_RESULTS"
```

The benchmark runs the V2 ranking plans over a single-shard title index
with `catalog_text_v2` and 50,000 products in 742 categories. It checks
stable decisions and the lexical totals and top-ten IDs against Step 9.
The benchmark covers title retrieval. Separate V2 integration tests exercise
PostgreSQL, OpenSearch, filters, facets and cursor replay after disabling
new ranking decisions.

For identical result orders the comparison reuses earlier judgments.
Gemini graded 72 new query-item pairs and 32 anonymized page pairs with randomized arm
order. Grades of 3 or 4 count as relevant. Page satisfaction uses a 0–10
scale. The ideal ranking uses the union of each pair's top ten. This can
change the lexical NDCG even with identical lexical results. The AI
judgments and previously examined splits are development evidence.
Independent human review, another merchant and sustained load tests remain
open before broader use.
