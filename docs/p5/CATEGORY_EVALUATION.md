# Phase 5 Step 6 · Digikala category ranking evaluation

12 December 2026 · Blind AI assessment · Human review pending

## 1. Decision

Keep category priority available for controlled trials. Leave the global default off.
On 100 held-out queries, strict first-result precision rose from **52% to 56%**.
The page judges preferred category-aware search 12 times and lexical search zero times.
Only 14 held-out lists changed. Both configurations still received poor ratings on 33 test queries.

The largest opportunity is to recognize more product types safely. Increasing the weight on existing predictions would leave 255 queries without a prediction untouched.

## 2. Experiment

The frozen captures compare lexical V2 (A) with Step 5 category priority (B) on one
50,000-product Digikala snapshot with 742 profiles. All 321 pairs preserved result totals.
All ten [preview checks](../../qualification/relevance/p5_evaluation/artifacts/parity_check.json)
matched B on ordered top-ten IDs and total. This comparison excludes subsequent offline product and attribute work.

Gemini graded 3,293 unique query–product pairs from the pooled top ten on a 0–4 scale.
A separate pass judged randomized X/Y pages against supplied shopping intents.
Gemini completed 96 comparisons and Codex completed 225 using compact blind views.
Some model codes and author names were shortened for review. Each pair had one judge.
All 19 item and 19 page batches passed completeness checks before unblinding.
Afterward, all blind title sequences and candidate pools matched the captures.
No returned top-ten item lacked a grade.

## 3. Dataset

The [frozen Persian set](../../qualification/relevance/datasets/p5-category-eval-queries-v1.json)
covers 21 scenarios, six departments and cross-department searches.
There are 221 development and 100 test queries. Use development examples for tuning.
The set includes 281 queries expected to receive predictions and 40 expected abstentions.
These proportions reflect benchmark design. Production traffic may differ.

## 4. Category prediction

| Measure | Result |
|---|---:|
| Coverage | 66/321 (20.6%) |
| Coverage where a prediction was expected | 64/281 (22.8%) |
| Accepted category among predictions | 56/66 (84.8%) |
| Accepted category or family among predictions | 63/66 (95.5%) |
| Family precision where prediction expected | 63/64 (98.4%) |
| End-to-end family recall | 63/281 (22.4%) |
| Correct abstentions | 38/40 (95.0%) |
| Missed prediction opportunities | 217/281 (77.2%) |
| Confident errors | 3/66 (4.5%), or 3/321 overall |

A hit requires overlap with at least one accepted ID. A broad prediction can still include
unwanted branches. All 66 predictions qualified for priority and 32 changed the top ten.
All 321 predictor replays agreed. The incorrect prediction for `لباس نوزادي دخترانه`
selected the broad clothing root. The other two errors were predictions on ambiguous
`پالت` and `ساق` where abstention was expected.

## 5. Retrieval quality

Strict relevance requires grade 3 or 4. Inclusive relevance also accepts 2.
Precision uses fixed cutoffs, so unfilled positions earn zero. MRR uses the first qualifying
hit within ten. Graded nDCG uses exponential gain and the pooled ideal ordering.
It excludes 42 queries with zero ideal gain. All differences below are B minus A.

| Metric | A | B | Difference | Paired 95% interval |
|---|---:|---:|---:|---:|
| strict p@1 | 0.5140 | 0.5452 | +0.0312 | +0.0125 to +0.0498 |
| strict p@3 | 0.4777 | 0.5047 | +0.0270 | +0.0114 to +0.0436 |
| strict p@5 | 0.4523 | 0.4791 | +0.0268 | +0.0106 to +0.0436 |
| strict p@10 | 0.4137 | 0.4365 | +0.0227 | +0.0097 to +0.0365 |
| strict mrr@10 | 0.5793 | 0.6037 | +0.0244 | +0.0105 to +0.0402 |
| strict ndcg@5 | 0.7496 | 0.7805 | +0.0310 | +0.0147 to +0.0496 |
| strict ndcg@10 | 0.8419 | 0.8736 | +0.0317 | +0.0170 to +0.0486 |
| inclusive p@1 | 0.5794 | 0.6137 | +0.0343 | +0.0156 to +0.0561 |
| inclusive p@3 | 0.5535 | 0.5815 | +0.0280 | +0.0114 to +0.0457 |
| inclusive p@10 | 0.4931 | 0.5190 | +0.0259 | +0.0125 to +0.0402 |
| inclusive mrr@10 | 0.6420 | 0.6676 | +0.0255 | +0.0112 to +0.0421 |
| irrelevant rate macro | 0.3537 | 0.3349 | -0.0187 | -0.0312 to -0.0081 |
| inclusive p@5 | 0.5321 | 0.5570 | +0.0249 | — |

Grade-zero items fell from 35.38% to 33.48% across 3,160 returned slots per arm.
The macro rate above averages 320 nonempty queries. For the 279 present or rare
product intents eligible for prediction, mean primary-type match improved at rank 1
(63.08% → 66.67%), through rank 3 (61.11% → 64.22%) and through rank 10
(54.84% → 57.81%). These use returned positions and score an empty page zero.

## 6. Blind shopping experience

Among the 32 changed lists, B won 25, A won four and three tied. Among the 289
unchanged lists, 157 were equivalent, 129 both poor and three inconclusive.
Gemini preferred B eight times and A zero times. Codex preferred B 17 times and A
four times. The judges saw different queries, so these counts cannot establish agreement.

| Dimension out of 10 | A | B | Difference | Paired 95% interval |
|---|---:|---:|---:|---:|
| Understanding of intent | 5.469 | 5.706 | +0.237 | +0.128 to +0.358 |
| Product relevance | 5.185 | 5.436 | +0.251 | +0.128 to +0.386 |
| Attribute satisfaction | 4.372 | 4.527 | +0.154 | +0.062 to +0.257 |
| Ranking quality | 4.790 | 5.027 | +0.237 | +0.109 to +0.364 |
| Top3 quality | 5.176 | 5.402 | +0.226 | +0.097 to +0.358 |
| Useful variety | 4.581 | 4.788 | +0.207 | +0.101 to +0.324 |
| Absence of distractors | 4.939 | 5.237 | +0.298 | +0.157 to +0.449 |
| Overall satisfaction | 4.840 | 5.050 | +0.210 | +0.101 to +0.321 |

## 7. Held-out evidence

Paired percentile intervals use 2,000 query resamples with seed 20261212.
They describe query variation conditional on these judgments. They exclude judge bias.

| Split | Changed | Strict P@1 A → B | Graded nDCG@10 A → B | nDCG difference and 95% interval | Satisfaction difference and 95% interval |
|---|---:|---:|---:|---:|---:|
| Dev | 18/221 | .511 → .538 | .847 → .874 (191) | +.028 [.010, .047] | +.186 [.063, .335] |
| Test | 14/100 | .520 → .560 | .831 → .872 (88) | +.041 [.015, .071] | +.265 [.105, .485] |

The held-out P@1 gain has a 95% interval of +1 to +8 percentage points.
The small number of changed queries limits confidence about rare regressions.

## 8. Scenario and department breakdown

Strict P@10 by segment. Wins count blind page preferences. Small groups are descriptive.

| Scenario | Queries | Predictions | A | B | A wins | B wins |
|---|---:|---:|---:|---:|---:|---:|
| accessory vs primary | 16 | 2 | 0.212 | 0.244 | 0 | 1 |
| ambiguous name | 16 | 3 | 0.537 | 0.550 | 0 | 0 |
| arabic persian chars | 16 | 5 | 0.606 | 0.613 | 1 | 1 |
| broad category | 14 | 5 | 0.314 | 0.450 | 0 | 3 |
| colloquial persian | 16 | 1 | 0.419 | 0.419 | 0 | 0 |
| english persian mixed | 15 | 2 | 0.547 | 0.553 | 1 | 0 |
| misleading modifier | 13 | 3 | 0.185 | 0.185 | 0 | 1 |
| misspelling | 14 | 0 | 0.293 | 0.293 | 0 | 0 |
| narrow category | 16 | 8 | 0.350 | 0.350 | 1 | 2 |
| no product intent | 12 | 0 | 0.000 | 0.000 | 0 | 0 |
| product and brand | 16 | 5 | 0.512 | 0.562 | 0 | 3 |
| product and color | 16 | 5 | 0.713 | 0.744 | 0 | 3 |
| product and size | 15 | 7 | 0.453 | 0.620 | 0 | 3 |
| product audience | 16 | 1 | 0.394 | 0.394 | 0 | 0 |
| product multiple attributes | 16 | 3 | 0.525 | 0.525 | 1 | 1 |
| product usage | 16 | 1 | 0.512 | 0.512 | 0 | 1 |
| rare product | 16 | 4 | 0.306 | 0.306 | 0 | 1 |
| simple product name | 16 | 6 | 0.731 | 0.750 | 0 | 2 |
| spelling variation | 14 | 3 | 0.479 | 0.486 | 0 | 1 |
| synonym | 16 | 2 | 0.444 | 0.463 | 0 | 2 |
| unavailable product | 16 | 0 | 0.000 | 0.000 | 0 | 0 |

| Department | Queries | Predictions | A | B | A wins | B wins |
|---|---:|---:|---:|---:|---:|---:|
| beauty | 66 | 17 | 0.465 | 0.477 | 1 | 7 |
| book & stationary & art | 54 | 20 | 0.433 | 0.459 | 1 | 5 |
| clothe | 74 | 16 | 0.496 | 0.559 | 2 | 9 |
| cross department | 43 | 3 | 0.156 | 0.160 | 0 | 0 |
| rural goods | 27 | 3 | 0.363 | 0.370 | 0 | 2 |
| toys and kids | 33 | 6 | 0.382 | 0.382 | 0 | 2 |
| travel | 24 | 1 | 0.537 | 0.537 | 0 | 0 |

## 9. Largest useful changes

| Query | Split | Satisfaction A → B | What changed |
|---|---|---:|---|
| کفش زنانه سایز ۳۸ | Dev | 1 → 8 | Women's shoes replace insoles and diapers near the top. |
| کفش پسرانه سایز ۲۸ | Test | 1 → 8 | Boys' shoes replace a suitcase, paper clips and trousers. |
| لباس نوزاد لوپیلو | Dev | 2 → 9 | Infant clothing receives priority. |
| کفش چرم تبریز | Test | 5 → 8 | Both start with two shoes. B keeps footwear in all ten positions while A introduces a briefcase at third. |
| فرش سرمه ای | Dev | 7 → 8 | Both start with six navy rugs. B continues with rugs in other colors where A shows clothing. |
| پیانو | Test | 2 → 4 | The digital piano moves from fourth to first. The remaining selection is still weak. |

The shoe-size wins show product-type recovery. Titles do not establish stock in sizes
38 or 28. The exact query `کفش قرمز` is absent from this benchmark. The
[earlier pagination check](CATEGORY_RANKING.md) separately confirmed all 1,333
footwear matches ahead of 162 others.

## 10. All four page regressions

All four occurred on development queries. Even a correct category can demote a better item.

| Query | Satisfaction A → B | nDCG@10 difference | Review finding |
|---|---:|---:|---|
| کتاب IELTS کمبریج | 8 → 6 | −.113 | General English books split up the exam books after rank one. |
| کیف پول چرم طبیعی مردانه قهوه ای | 8 → 7 | −.151 | A men's leather wallet at third disappears among generic wallets. Brown remains unverified. |
| كيف پول چرمي | 9 → 8 | −.076 | A card wallet drops out and another shoulder bag appears. |
| تیغ ابرو | 8 → 7 | −.039 | A handle enters the top three as a complete product loses its lead. |

## 11. Where precision and shopper judgments disagree

For `کتاب IELTS کمبریج`, strict P@10 gains one hit but P@3 loses two. The page judge
preferred A. For `شامپو فیروز`, B loses one strict hit at ten yet gains 0.061 nDCG
and one satisfaction point. Baby shampoo substitutes displace a necklace, swabs and creams.
For `ساق`, nDCG gains 0.303 while the judge sees a tie. Socks and arm sleeves both
fit plausible readings. The benchmark expects abstention.

## 12. Failure analysis

Of 217 missed predictions, 153 had insufficient evidence, 41 had no evidence and 23
had competing categories. For `کفش مجلسی زنانه`, insufficient evidence left both lists
with men's footwear followed by formal bags. The typo `مصواک نرم` produced software.
For `بند ساعت هوشمند اپل واچ`, both pages showed watches instead of replacement straps.

Unavailability also matters. Both systems returned notebooks bundled with laptop stickers
for `لپ تاپ ایسوس`. Only one search returned nothing, yet 129 pairs were judged poor
on both sides. A low empty-result rate alone gives little evidence of useful retrieval.

## 13. Latency and reliability

| Configuration | Mean ms | p50 ms | p95 ms | p99 ms | Errors | Empty |
|---|---:|---:|---:|---:|---:|---:|
| A | 82.04 | 78.35 | 108.29 | 138.38 | 0/321 | 1/321 |
| B | 85.65 | 80.60 | 109.25 | 173.45 | 0/321 | 1/321 |

Both missed `مدادابرو`. The p99 gap of 35.07 ms merits a randomized repeated load test.
Separate capture runs and a handful of tail observations cannot isolate category overhead.

## 14. Engineering priorities

1. Review the four regressions and three confident mistakes with Persian-speaking shoppers.
   Inspect product labels for wallets, exam books and replacement parts. Test a general
   rule that preserves strong product and attribute matches within a predicted family.
2. Expand coverage on development queries using tenant-supported product phrases,
   Persian spelling variants and accessory distinctions. Track false positives on ambiguous
   and unavailable searches alongside recall. Keep uncertain queries on lexical fallback.
3. Test availability and attribute evidence separately. Require structured size and color
   evidence before claiming an exact match. Evaluate sparse results and misspellings
   on a fresh holdout before changing defaults.
4. Repeat on other tenants and measure sustained latency before wider rollout.

## 15. Confidence, review and reproduction

These are AI drafts. There are 770 uncertain item grades and 100 uncertain page judgments.
Titles often omit attributes. Compact summaries can hide differences between variants.
The page judges did not score overlapping batches, so absolute scores may differ by judge.
Pooled nDCG cannot measure products both configurations missed. Scenario comparisons
are exploratory. The held-out results have now been inspected.

Start with the cases in sections 4 and 10, then the
[30-query review queue and ranked examples](../../qualification/relevance/p5_evaluation/artifacts/comparison_and_diagnostics.json).
The [full metrics](../../qualification/relevance/p5_evaluation/artifacts/evaluation_metrics.json)
include per-query results, splits and intervals. The
[judge record](../../qualification/relevance/p5_evaluation/artifacts/judge_provenance.json)
maps queries to judges and fingerprints the batch files.
The [manifest](../../qualification/relevance/p5_evaluation/artifacts/environment_manifest.json)
identifies the snapshot and profiles.

To recompute from the repository root without touching the captures, use a temporary
directory for outputs. The key is now public within the evaluation files. Any new blind
review should use fresh anonymous labels and separate judges.

```bash
P=qualification/relevance/p5_evaluation
A="$P/artifacts"
out=$(mktemp -d)
cp "$A"/{runs_a,runs_b,predictions}.json "$out/"
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.judge_store finalize \
  --dataset "$P/../datasets/p5-category-eval-queries-v1.json" \
  --artifacts "$out" --checkpoints "$A/checkpoints" \
  --sealed-key "$A/unblind_key_revealed.json"
cmp "$A/evaluation_metrics.json" "$out/evaluation_metrics.json"
```
