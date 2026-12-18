# Step 9 query failure investigation

13 December 2026 · Digikala · Resolver revision 10

[Search and expand the query comparisons](category-failures.html) or open the
[CSV with full titles, item IDs and grades](evidence/category-failures-20261213.csv).
The HTML works offline. The default view contains the 150 distinct original
failures. Select **All records** to include the fresh miss and the separate
weak-first-result audit. All recommendations below are proposals.

## How many failed

Among the [321 original queries](CATEGORY_STEP9.md), 136 of 281 expected
predictions received no ranking priority. Six of 40 expected abstentions did
receive priority. Nine pages lost satisfaction against lexical search.
`گیره` is both an abstention error and a page loss, giving **150 unique queries**.

| Category misses only | Queries | Recommended action |
|---|---:|---|
| First hit graded 3 or 4 | 58 | Protect this result while improving category coverage. |
| First relevant hit at positions 2–10 | 36 | Check whether ranking can promote the existing match. |
| No grade 3–4 in the top ten | 42 | Check candidate retrieval, catalog coverage and compatibility before increasing the category weight. |

All 136 returned products and retained the original lexical top-ten order.
A missing category is a prediction failure even when lexical search succeeds.
A weak title grade can also mean the requested property could not be verified.
There is one further miss in the separate 24-query sample, `شامپو بدن زنانه`.
An additional 17 original and one fresh query had an accepted category, no
page regression and a first hit below grade 3. These are listed separately to
avoid counting them as missed predictions. Expected abstentions with unchanged
results are outside this review.

## Where the prediction stopped

I replayed the pinned resolver against the original profile, captured the
return branch, matched product spans, competing labels and rejected context
terms, then verified the decision against the saved record. The line references
in the export point to [revision 10](../../src/search_platform/category_intelligence/lexical_resolver.py).
The rows below are mutually exclusive. Their grouping differs from the proposed
fix themes, which describe possible interventions.

| Recorded reason | Decision point | Count |
|---|---|---:|
| Insufficient evidence | No branch satisfied all remaining terms, including eight conflicts between product spans | 85 |
| Insufficient evidence | Too many tied categories or unresolved product conflict | 8 |
| Insufficient evidence | Negation stopped prediction before matching | 5 |
| Insufficient evidence | More than three independently supported meanings | 3 |
| Insufficient evidence | A partial label was unsafe as the only category | 2 |
| Insufficient evidence | The head before a design motif was unsupported | 2 |
| No evidence | No product span or statistics qualified | 22 |
| Multiple categories | Unresolved candidates without an accepted family or mix | 9 |

The 85 context rejections include correct safeguards. For example, removing
`زنانه` can turn an unsupported audience request into a men’s result. Relax
a modifier only when the product type is independently supported. Preserve
negations, compatibility, explicit filters and opposing audience evidence.

## What the wording probes established

One manually selected alternative per miss tested the predictor twice.
75 probes recovered an accepted ID and six more hit its family. Another 47
still produced no priority and eight chose an unaccepted category. Among the
42 weakest pages, 20 probes recovered an accepted category or family. These
are diagnostic, post-hoc examples. They include simplifications and added
specificity. They do not measure an automatic fix or a change to the result page.

| Query | Observed result | Evidence and proposal |
|---|---|---|
| `ریمیل ضد آب` | Waterproof shoe cover first | `ریمل ضد آب` recovered mascara. Check a unique tenant-supported correction in both classification and retrieval. |
| `شلوار لی زنانه` | Children’s digital watch first | `شلوار جین زنانه` recovered women’s jeans. Validate the alias in trouser context. |
| `مصواک نرم` | Network training software first | Even `مسواک نرم` failed to qualify. Keep the bristle adjective from becoming a software category and verify the underlying toothbrush branch. |
| `گیتار کلاسیک یاماها` | Different guitar brand first | `گیتار کلاسیک` recovered guitars. Preserve the requested brand and distinguish verified stock from substitutes. |
| `کرم ضد آفتاب بدون رنگ پوست چرب` | Tinted sunscreen first | Bind the negation to tint. Keep sunscreen and explicitly demote conflicting products. |
| `شال خردلی` | Tunic first, first relevant result at #10 | Two audience branches tied. Verify the shawl component, combine supported branches and keep mustard as a preference. |
| `سیم ویولن` | Guitar strings first despite accepted category | The branch does not verify instrument fit. Require compatibility evidence and label unavailable alternatives. |

## All nine page regressions

| Query | AI score, lexical → ranked | Observed change | Proposed remedy |
|---|---:|---|---|
| `ماشین اصلاح صورت جیمی` | 9 → 6 | GM-827 disappeared from the top ten. It was indexed in men’s body grooming. | Protect exact brand and type across valid grooming branches. |
| `كيف پول چرمي` | 9 → 6 | Four leading literal matches in handmade bags disappeared. | Normalize leather spellings and retain gender-neutral wallets. |
| `کیف پول جاکارتی` | 6 → 3 | The #1 card-holder wallet left the top ten. | Preserve explicit subtype evidence across shared and audience-specific branches. |
| `کتاب IELTS کمبریج` | 7 → 5 | Cambridge IELTS 13 dropped out from #2. | Keep exam series and edition matches across book branches. |
| `کیف پول چرم طبیعی مردانه قهوه ای` | 7 → 6 | Shared natural-leather wallet matches dropped out. | Score confirmed material separately from brand and unverified color. |
| `کوله پشتی فوروارد` | 8 → 7 | A branded children’s backpack dropped out at #4. | Preserve type and brand diversity. Recheck the subjective loss since strict precision rose. |
| `پازل فكري كودك` | 6 → 5 | A train puzzle disappeared and a generic thinking game entered the top three. | Require puzzle evidence above broad category membership. |
| `گیره` | 7 → 6 | Hair clips filled the page and two other clip types disappeared. | Preserve supported meanings and evaluate diversity separately. |
| `تیغ ابرو` | 8 → 7 | A handle rose to #3. The same ten products remained. | Prefer complete products over their components. |

The old benchmark expected abstention for `شانه`, `گیره`, `ساق`, `تخته`,
`چسب` and `قلم`. The latter three showed supported options and improved their
page scores. Preserve the published baseline and add a separate multi-meaning
test for those three. Investigate the other three single-branch decisions.

## Recommended sequence

1. **Spelling and contextual synonyms.** Ten of the eleven spelling probes
   reached an accepted category. Of seven spelling cases with no relevant hit
   in ten, six recovered the category. Require independent catalog evidence,
   preserve the literal query, and compare the resulting pages.
2. **Protect brand and subtype evidence.** Replay all nine page losses with
   explicit brand, material, model and subtype matches retained across compatible
   branches. Keep unrelated modifier-only results below the requested type.
3. **Separate modifiers from hard constraints.** Investigate the 85 context
   rejections. Never silently remove a negation or assume model compatibility.
   Evaluate accessory relationships separately, especially the eight cases
   with no relevant result in the top ten.
4. **Recheck ambiguous cases and coverage.** Keep first-hit successes as
   regression controls and assess additional fixes on new, unseen queries.

Counts use the [frozen evidence](evidence/category-step9-20261213.json) and
the prior blind judgments for identical pairs. The page comparison uses AI
satisfaction scores, not measured customer behavior. The proposed fixes were
not applied to search or evaluated as production improvements.
