# Category prediction algorithm · Step 9 evaluation

13 December 2026 · Resolver revision 10 · AI draft judgments

**Keep the rollout opt-in.** The rules now find more supported categories and
improve first-result precision. They still miss 136 of the 281 queries for which
the frozen benchmark expects a prediction. Coverage and recall missed their
targets. There was one page regression in the 100-query test split.

See the [query-by-query investigation](CATEGORY_FAILURES.md) for the returned products, decision traces, wording probes and proposed fixes.

## Category decisions

The roadmap baseline is the [revision 3 replay](evidence/category-resolver-v3-20261212.json).
The [older paired study](CATEGORY_EVALUATION.md) used an earlier predictor with
66 eligible queries. The lexical comparison below reruns the same 321 queries
with ranking disabled and enabled on one 50,000-item, 742-category Digikala snapshot.

| Metric | Roadmap baseline | Revision 10 | Target | Result |
|---|---:|---:|---:|---|
| Coverage | 35.2% | 151/321 (47.0%) | ≥60% | Miss |
| Predictable-query family recall | 40.2% | 145/281 (51.6%) | ≥70% | Miss |
| Family precision | 100% | 145/151 (96.0%) | ≥95% | Pass |
| Incorrect confident predictions | 0% | 6/151 (4.0%) | ≤5% | Pass |

A decision counts when it qualifies for ranking. Of 151 decisions, 138 overlap
an accepted category and seven more overlap its family. This definition can
credit a set containing additional irrelevant categories. All 151 decisions
and all 170 fallbacks repeated identically in a separate resolver replay.

| Cohort | Accepted | Correct | Expected | Family precision | Family recall |
|---|---:|---:|---:|---:|---:|
| Development, 221 | 105 | 100 | 191 | 95.2% | 52.4% |
| Original test, 100 | 46 | 45 | 90 | 97.8% | 50.0% |
| Fresh, 24 | 17 | 17 | 18 | 100% | 94.4% |

Six of the 40 expected abstentions received priority. Single-category decisions
were `شانه`, `گیره` and `ساق`. The other three offered multiple interpretations.
We kept all six errors under the original scoring rule. Among the 136 missed
opportunities, 105 had insufficient evidence, 22 lacked evidence and nine had
competing categories. Frequent gaps include audience, multiple attributes,
colloquial forms, spelling, synonyms and accessory relationships.

The [24 new cases](../../qualification/relevance/datasets/p5-category-independent-v1.json)
have no exact query overlap with the original 321. The author assigned expected
leaf labels from the catalog before running the new cases. An empty list means
abstention. The set favors literal category names and includes six negative
controls. All six abstained. The miss was `شامپو بدن زنانه`. This small sample
shares its catalog and author with the engineering work. Its results stay
separate. Earlier debugging included examples from the original test split,
so neither set is a fully independent external validation.

## What changed during evaluation

The pre-optimization revision 9 replay accepted 142 queries with 135 correct
and seven errors. Revision 10 gained ten correct decisions and removed one
error. The [resolver](../../src/search_platform/category_intelligence/lexical_resolver.py)
uses the same schema 1.3 profile and in-memory statistics.

- A design after `طرح` can describe a product without identifying its type or
  material. `خط کش طرح پیانو` selects rulers. `دستبند طرح طلا` no longer
  assumes genuine gold. The original text remains available to lexical search.
- A complete reviewed type can outrank a longer partial label unless a
  qualifier supports that label. Examples include `ریمل مای` and `چمدان مشکی`.
- A compound made entirely of reviewed synonyms can identify one type, as
  in `عطر و ادکلن زنانه`. A partial prefix recurring exclusively within one
  longer expression cannot establish separate meanings by title counts alone.
- Products with the same base category label across audience branches can
  share one family. This avoids separate meaning prompts for `کلاه` and
  `عینک آفتابی`.

## Ranking and satisfaction

Each pair used V2 with size 25 and no requested facets, randomized arm order,
independent request keys and context release. All 321 baseline top-ten ID
sequences and totals matched the original lexical run. Only `مدادابرو` changed
the total, from zero to 20 due to supported spacing. The first ten changed on
93 queries. Of those, 62 gained satisfaction, nine lost and 22 tied.

| Metric | Lexical | Revision 10 | Test lexical | Test revision 10 |
|---|---:|---:|---:|---:|
| Strict P@1 | 51.4% | 59.8% | 52.0% | 61.0% |
| Strict P@3 | 47.8% | 55.1% | 48.7% | 56.0% |
| Strict P@10 | 41.4% | 47.1% | 41.9% | 47.2% |
| MRR@10 | .579 | .643 | .591 | .662 |
| nDCG@10 | .797 | .883 | .786 | .879 |
| AI satisfaction / 10 | 4.76 | 5.31 | 4.85 | 5.46 |

The test split had 22 wins and one loss in 29 changed pages. On the fresh set
six pages changed, three won and three tied. Fresh P@1 moved from 62.5% to
66.7%. Missing slots score zero for precision. Grades 3 and 4 count as strict
matches. nDCG uses exponential gain and a shared ideal ordering from the current
union of both top tens. Zero-gain pools are excluded, leaving 282 original
queries and 23 fresh queries. The ideal pool changed since the earlier study.

**Judging.** Prior blind item labels were reused only for identical query and
item IDs on the same catalog. New anonymized items were shuffled and graded
0–4 for relevance, from unrelated to exact. There were 319 new original-set
pairs and 263 fresh pairs. The AI reviewer also scored 69 new original-set and
24 fresh X/Y comparisons for overall shopping satisfaction on a 0–10 scale.
The remaining pages used the prior scores for identical ordered lists and totals.
Where the candidate restored the lexical page both sides received its score.
The [record](evidence/category-step9-20261213.json) includes the revealed arm
mapping, new grades, top-ten IDs and timing. Configurations were hidden during
the new assessments. The same assistant worked on the algorithm and the new
judgments, with compact titles and shortened model codes. Unknown attributes,
repeated titles and recognizable ranking patterns limit blinding and precision.
These are subjective AI estimates. No human review or shopper behavior was used.

**Regressions.** The test loss was `پازل فكري كودك`, where the first page
lost a puzzle-specific result. Development losses were `کوله پشتی فوروارد`,
`ماشین اصلاح صورت جیمی`, `کیف پول چرم طبیعی مردانه قهوه ای`, `كيف پول چرمي`,
`کتاب IELTS کمبریج`, `کیف پول جاکارتی`, `گیره` and `تیغ ابرو`. Strong category
priority can bury a more specific brand, material, subtype or accessory match.
`سیم ویولن` remains poor in both arms. Guitar strings do not establish violin compatibility.

## Suggestions, diversity and isolation

Three of 11 ambiguous cases marked for abstention showed choices. All six choices
matched a plausible interpretation on title inspection. Each category supplied
two distinct results in the first four, and each selected count matched the
displayed count. All 60 inspected scoped top-ten items belonged to the selected
category. This measures membership and a small subjective sample of suggestion
relevance. It does not show that every useful interpretation was found.

| Query | Options and counts |
|---|---|
| `تخته` | `تخته شاسی` 145, `تخته` 12 |
| `چسب` | `چسب` 54, `چسب و پد درمانی` 18 |
| `قلم` | `قلم مو` 29, `قلم موی ناخن` 10 |

The Digikala fixture lacks support for some expected branches. `پالت` still
falls back there. [Separate synthetic catalogs](../../tests/test_category_optimization.py)
cover painting and makeup palettes, and writing pens, styluses and brushes.
[Isolation controls](../../tests/test_category_combinations.py) exercise different
tenant evidence with overlapping IDs. [Route tests](../../tests/test_category_ranking_journeys.py)
cover explicit choices, filters, overlapping items and cursor replay. A second
independently sourced merchant catalog is still needed for external validation.

## Local resource measurements

| Stage | p50 | p95 | p99 |
|---|---:|---:|---:|
| Lexical V2 | 79.7 ms | 136.2 ms | 206.7 ms |
| Category-aware V2 | 86.0 ms | 156.5 ms | 235.6 ms |
| In-memory resolver | 0.88 ms | 1.60 ms | 2.37 ms |

First response times exclude context release. One randomized pass on a shared
development machine included concurrent work. The deltas cannot isolate
production overhead. A single-process load added about 185 MiB of resident memory
for the verified profile and 11 MiB for resolver indexes.

| Offline profile build on 50,000 products | Original recipe | Title recipe |
|---|---:|---:|
| Build time after product parsing | 18.4 s | 41.7 s |
| Peak process RSS including inputs | 522 MiB | 688 MiB |
| Serialized artifact | 2,413,602 bytes | 14,026,656 bytes |

This measures the extra profile-building stage of indexing. The search index
mapping did not change. Run repeated capacity tests before rollout.

## Reproduce

Run from the repository root. The first command recomputes all four scorecards
from checked-in records and verifies the hashes of the datasets and original
judgments. The optional profile path repeats all 345 category decisions twice
against the archived title bundle and checks their outcomes.

```sh
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.step9
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.step9 --profiles "$STEP3_BUNDLE"
```

The [frozen scorecard](evidence/category-step9-summary-20261213.json) retains
the timing percentiles and split metrics. Scoring never calls live services.
