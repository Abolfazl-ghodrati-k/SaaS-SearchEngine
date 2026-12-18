# Revision 13 · Persian category search

18 December 2026 · Digikala · 50,000 products and 742 categories

## Decision quality

The [title classifier](QUERY_CATEGORY_PREDICTION.md#resolver-revision-13)
and reviewed spelling changes recovered 48 additional correct predictions
on the original 321 queries. The other new prediction disagreed with the
frozen labels. No previous accepted category set changed.

| Original benchmark | Revision 12 | Revision 13 | Target |
|---|---:|---:|---:|
| Coverage | 48.3% | 204/321 (63.6%) | ≥60% |
| Predictable-query family recall | 53.4% | 198/281 (70.5%) | ≥70% |
| Family precision | 96.8% | 198/204 (97.1%) | ≥95% |
| Incorrect confident predictions | 3.2% | 6/204 (2.9%) | ≤5% |

There were 192 exact and six family matches. The 117 fallbacks include
82 misses on predictable queries and 35 correct abstentions. Five of the
six errors were predictions where the benchmark expected abstention.
For `جوراب دخترانه فانتزی`, the catalog
had 104 starts for `جوراب دخترانه` under `لباس دخترانه`. The top result
was a pair of girls' socks. The frozen category list excludes that branch,
so the scorecard still counts this as an error. On the separate 24 queries
the resolver matched all 18 predictable cases and abstained on the other six.

## First-page quality

| Cohort | Lexical P@1 | Revision 13 P@1 | Changed top tens | Wins | Losses |
|---|---:|---:|---:|---:|---:|
| Original 321 | 51.4% | 64.5% | 118 | 93 | 0 |
| Development 221 | 51.1% | 63.3% | 76 | 60 | 0 |
| Original test 100 | 52.0% | 67.0% | 42 | 33 | 0 |
| Separate 24 | 62.5% | 70.8% | 7 | 5 | 0 |

On the original cohort, P@3 rose from 47.8% to 58.6%, P@10 from 41.4%
to 49.2%, and mean page satisfaction from 4.63 to 5.61 out of 10.
Wins and losses compare satisfaction against the paired lexical page.
The original test split reached 67% coverage, 73.3% recall and 98.5%
family precision. Development recall was 69.1%, below the overall goal.

None of the [nine earlier losses](CATEGORY_FAILURES.md) recurred. The
two losses in revision 12, `تیشرت زنانه` and `رژ لب مدادی`, now reproduce
the exact lexical top ten. The same holds for three regressions caught
during development. The final resolver abstains on `ساعت مچی پسرانه`,
`كتاب شعر حافظ` and `اصباب بازی فکری`. The guards handle weak audience
evidence, an unverified qualifier after a longer type, and a partial
correction that could displace a more specific literal phrase.

| Query | Lexical hits | Revision 13 hits | First result after ranking |
|---|---:|---:|---|
| `گلدون` | 1 | 11 | Ceramic vase |
| `زعفرون` | 0 | 15 | Saffron |
| `ریمیل ضد آب` | 585 | 602 | Mascara, water resistance unverified |
| `مصواک نرم` | 176 | 210 | Soft toothbrush, replacing networking software |

Correct category decisions can still leave poor results. A violin ranks
first for `سیم ویولن` and a bib for `کلاه نوزادی نخی`. Claims about physical
compatibility, size availability and product attributes need verified inventory.

## Reproduce the scorecard

The [paired evidence](evidence/category-rev13-20261218.json) records the
profile, source hashes, predictions, result IDs, totals and additional grades.
Recompute the [scorecard](evidence/category-rev13-summary-20261218.json)
from the repository root without starting any services.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.context_scores --revision 13
```

For a new live replay use the [title-index procedure](CATEGORY_CONTEXT.md#how-to-reproduce)
with default cluster settings. The verified schema 1.3 profile matched Step 9.
The replay used the V2 plans on a single-shard title index. All 345 lexical
totals and ordered top tens matched the archive. Four additional controls
were excluded from the scored cohorts. Separate integration tests exercised
the V2 endpoint, PostgreSQL, OpenSearch and cursor replay.

Identical result orders reuse earlier judgments. The final comparison
includes 63 anonymized page pairs beyond Step 9. Of these, 33 pairs
and 170 query-item grades were new to revision 13. Gemini graded the
pages with randomized arm order. Relevance grades
of 3 or 4 count as hits. The lexical page can receive a different satisfaction
score when judged alongside a new page. Compare scores within each pair.
These splits have been examined during development. Before rollout, repeat
on another merchant with fresh queries, independent human judgments and
sustained load tests.

## Stability and deployment

OpenSearch 3.8.0 intermittently returned a null nested offer hit when
correction suggestions used a global aggregation alongside regular search.
The adapter now creates compiled indexes containing nested offers with
`index.search.concurrent_segment_search.mode=none`. Cluster defaults,
ordinary indexes and the serialized compiler artifacts are unchanged.
The live V2 test verifies the index setting and repeats the affected search.

This setting is applied at creation. Existing indexes retain their own
settings. Rebuild existing nested-offer indexes through the normal generation
workflow before relying on the fix. Measure latency and throughput under
representative load. The database requirement remains migration 0114.
Category ranking stays off by default.

The modifier failure in [revision 12](CATEGORY_CONTEXT.md) recurred as a
resolver timeout. A diagnostic now records the operational fallback reason
without the query. The test runner collects garbage left by previous category
modules before each new module. The production 50 ms deadline, automatic
garbage collection and timeout assertions remain in place. The timing probe
did not establish whether garbage collection caused the original delay.

Gemini ran the stability changes three times before classifier development.
All 405 tests passed each time with no skips and no persistent or transient
cluster overrides. These repetitions used the same PostgreSQL and OpenSearch
instances with separate test process scopes.

On the final candidate Gemini ran 420 category and evaluation tests and
97 focused normalization and correction tests. All passed with no skips.
Ruff lint and format checks covered 14 files. Strict mypy covered the
classifier, lexical resolver and ranking module. Gemini verified the
14 SHA-256 digests and checked all 349 rows against the archived evidence.
