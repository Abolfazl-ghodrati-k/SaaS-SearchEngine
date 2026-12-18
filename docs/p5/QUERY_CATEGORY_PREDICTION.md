# P5 Step 4: shared Persian query-category prediction

The first query predictor implements the private `CategoryResolver` interface over
verified [tenant profiles](CATEGORY_PROFILES.md). One shared Persian vocabulary
maps to each loaded tenant's own taxonomy. Tenants do not need a trained classifier
or product history to use category names and reviewed aliases.

The implementation is in
[lexical_resolver.py](../../src/search_platform/category_intelligence/lexical_resolver.py),
with language rules in
[vocabulary.py](../../src/search_platform/category_intelligence/vocabulary.py).
It performs no request-time database, search-engine or external-model calls.
[Step 5](CATEGORY_RANKING.md) adds optional V2 ranking boosts and
[selectable categories](CATEGORY_RANKING.md#selectable-category-suggestions)
for shoppers when multiple interpretations have matches.

## Resolver revision 13

The [title classifier](../../src/search_platform/category_intelligence/title_classifier.py)
uses schema 1.3 title counts when the existing rules cannot decide. It runs
inside the same verified catalog and shares the original candidate budget.
The [evaluation](CATEGORY_REV13.md) uses the frozen Step 9 expectations.

The classifier considers at most eight words. It checks complete local
labels and then backs off from a three-word title prefix to a shorter prefix
when the longer one has no recurring starts. It keeps compatible audiences,
checks accessory evidence and rejects unexplained qualifiers. An audience
family requires independently supported branches sharing the same literal
type after removing audience terms.

For a branch whose label omits the product word, fewer than 10% of the
recurring starts is weak evidence. The classifier then requires a literal
product and audience pair in that branch. It checks the original wording
because the query tokenizer folds terms such as `نوزادی` into `نوزاد`.
For a longer prefix, a word seen after the head alone can support a known
attribute such as leather. An unfamiliar qualifier needs a matching category
name. A partial spelling fix also yields to a supported literal suffix
when the entire corrected phrase lacks support.

For competing categories, the prior weight is the number of varied title
starts. Each observed modifier contributes its smoothed frequency after
the product word in that branch. A local label match gives four times the
weight. The strongest candidate must account for at least 75% of the
remaining weight by default. This is a relative score. The result carries
medium heuristic confidence. The classifier has no calibrated probabilities,
external model calls or cross-merchant training data.

Only a reviewed spelling with tenant evidence can add a retrieval alternative.
The original request remains the source of the cursor fingerprint.
An exact category prediction can still be valid when titles are too sparse
to broaden retrieval.

## Resolver revision 12

The [context evaluation](CATEGORY_CONTEXT.md) covers the opt-in spelling
and ranking changes. A reviewed exact type can win against one narrower
label when it has at least 80% of qualifying title starts and passes the
ordinary dominance gate. A colloquial product can combine its base and
handmade branches with independent title support. Contextual synonyms
require an attested phrase in the selected tenant. Literal inventory,
recognised brands, explicit intent and negation guard these alternatives.
The original query still supplies the fingerprint and ordinary lexical clauses.

## Resolver revision 11c, confirmed offline on December 18

When ordinary matching finds no product type, the predictor can consider one
change to an unknown leading Persian word of 5–24 letters. It can replace
final `ون` with `ان` (as in `گلدون`) or remove one internal `ی` after the
first two letters (as in `ریمیل`). The latter also requires a matching category
label or reviewed alias. Both require a recurring product type in one branch
of the tenant's title evidence. Conflicting labels, fixed phrases, recognized
brands and competing corrections block this fallback.

Revision 11b protects recurring single words from schema 1.3 title evidence
even when the profile's term limit excludes them. This applies to all spelling
corrections.

Revision 11c checks competing category names even when a reviewed alias
matches. A separate `گلدان سفالی` category can block an inferred `گلدون` →
`گلدان` match in `باغبانی` even if that branch has no products. An exact label
with a shared rule for coherent variants, such as `ریمل`, can still win over
a sparse longer label. The default 75% title dominance threshold and the
requirement for a single recurring branch still apply.

The original query still controls lexical retrieval. A spelling prediction
alone cannot retrieve a product missing from the lexical results. This change
does not expand cursor spelling rules or enable category ranking by default.
See the [focused controls](../../tests/test_category_title_corrections.py).

Gemini confirmed the offline implementation with 202 focused and 332 broader
tests passing. The suites overlap and each skipped the same live OpenSearch
test. Lint, formatting, strict typing and whitespace checks passed. The
separate [Digikala replay](GEMINI_REVIEW_REV11.md) predicted a category for
`زعفرون` and abstained for `گلدون` and `ریمیل ضد آب`.

## Resolver revision 10

[Step 9](CATEGORY_STEP9.md) evaluates revision 10. Its rules separate
product types from design motifs, arbitrate exact reviewed types and longer
labels, recognize compounds made of synonyms, and group matching audience
branches even when the query uses a more specific title phrase. A bare prefix
that always starts a longer fixed expression cannot supply title-only evidence
for a distinct meaning. The search plan format and profile recipe are unchanged.

## Query-time category combinations

Revision 9 uses the current tenant's schema 1.3 title counts and category paths.
At query time it checks the full product phrase after removing neutral preferences
and separating explicit refinements. It requires three starts across varied titles
by default. A branch whose label starts with the phrase needs starts in at least
20% of its direct products. A reading based on titles alone needs at least half.
When a named branch qualifies, a differently named branch also needs support from
the query's category matches. The resolver keeps real category IDs and checks
explicit audience terms against the path. Measurements and conflicting product
units keep their own evidence checks.

Branches with the same base type and audience or style refinements can form a
V1.1 family. This includes a parent type with audience-only children. Distinct
readings can produce two or three V1.2 candidates, ordered by supported title
starts with category ID as a deterministic tie-breaker. Excess readings cause
abstention. [V2 ranking](CATEGORY_RANKING.md#distinct-meanings) handles live
availability and overlap in the same search.

Two adjacent product names can express a relationship. The first must be an
attested product head, and the second must identify a different category.
The resolver checks for repeated ordered title starts with that target or a
known sibling under the same non-root parent in the same department. For
`سیم ویولن`, titles beginning with `سیم گیتار` support strings because violin
and guitar share the stringed instrument parent. This selects the accessory
category without establishing compatibility with the instrument.

### Focused Step 5 verification

The [12-query report](evidence/category-combinations-focused-20261213.json)
compares repeated decisions and isolated title searches on 50,000 Digikala
products. All 96 jeans ranked first among 1,470 matches for `شلوار جین آبی`.
Adding `زنانه` prioritized only the 58 women's jeans. Both sandal branches now
qualify for `صندل سفید`. For `قلم` the first four hits represented paintbrushes
and nail brushes. A separate V2 test used ungrouped styluses, writing pens and
brushes. No archived title contained both `سیم` and `ویولن`. The top string
results were guitar strings. The full benchmark remains deferred.

To repeat only the decisions, point the command at the archived Step 3 bundle.

```sh
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.combination_replay "$STEP3_BUNDLE"
```

## Compound labels and Persian spacing

Revision 8 builds a lookup for each tenant when loading verified profiles.
[Compound label handling](../../src/search_platform/category_intelligence/compounds.py)
splits category names at standalone `و` and Persian or Latin commas. The full
label and reviewed aliases remain available even without titles. An individual
part needs at least three varied title starts by default in that same category.
The resolver discounts starts that continue into the next part of the label.
For example, repeated titles beginning with `پیچ و مهره` alone cannot establish
`پیچ` as a separate type. This uses the existing schema 1.3 title postings.

The resolver compares complete spans of up to four Persian words after folding
letters and removing spacing. Literal names and reviewed aliases take precedence.
Validated components can also serve as targets for reviewed synonyms. If several
readings share a spelling, the scorer considers the alternatives and leaves an
unresolved tie in lexical order. A multiword type learned solely from titles can
also match a joined spelling in the leading product position when there is no
named match. The predictor preserves the original search text. The V2 retrieval
plan can [add a title spelling](CATEGORY_RANKING.md#catalog-supported-spacing-in-retrieval)
when the tenant's title evidence supports the entire query.

### Focused Step 4 verification

The [before-and-after report](evidence/category-compounds-focused-20261213.json)
covers one frozen query (`p5eval-016`, already correct with spaces) and 22
variants and controls. On this set correct priorities rose from 9 to 16. The
false priority for `کیسه آب` disappeared. All seven negative checks retained
lexical ranking, including `کیسه خواب` and `کیسه`. Two independent captures
agreed. This sample measures only compound names and spacing.

In an isolated OpenSearch check on 50,000 Digikala titles, `کیسه ابگرم طبی`
placed all 22 matches in `پد و کیسه آب گرم` first among 327 hits. Both
`کیسه آب‌گرم` and `کیسه آب گرم` placed the same 22 first. All eight checks
preserved eligible IDs. The resolver also recognized `کیسهآبگرم` and `پاکتهدیه`,
but the original title search returned zero products for those two queries.
The subsequent [retrieval check](evidence/category-title-spacing-20261213.json)
returned 22 and 66 products respectively. The live preview was unchanged.

To repeat the decision checks, point the command at the archived Step 3 directory
containing `catalog/profiles.json` and `summary.json`. The replay checks the
profile digest before resolving any queries.

```sh
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.compound_replay "$STEP3_BUNDLE"
```

## Automatic product type discovery

Revision 7 reads [tenant title statistics](CATEGORY_PROFILES.md#lexical-evidence-recipe).
It learns product phrases and modifier roles while building and loading the
pinned catalog. A new tenant can supply unfamiliar vocabulary without adding
product names to a shared dictionary. The older noun and spelling rules remain
available for earlier profiles. No model training or extra search call is involved.

**Position and specificity.** Count the earliest occurrence per title. First,
second and later positions contribute 8, 2 and 1 respectively. By default a
candidate needs three starts across varied titles, at least 75% of all starts
for that phrase and at least half the position-weighted evidence from its own
starts. Weakly represented types below 20% of a branch normally need five starts.
Three suffice if the phrase appears in its label or the branch contains at least
five recurring, varied product heads. A synthetic threshold check recovered a
rare type with three of 33 products in a diverse branch and withheld priority
for the same frequency in a concentrated branch. Two starts were insufficient.

**Query context.** The longest supported leading phrase can explain trailing
qualifiers. An adjective occurring after three or more distinct heads and at the
start of at most 10% of its titles can modify a supported product type. The
resolver also checks observed head and qualifier pairs within the candidate
category. A more specific topic can use a recurring association with its first
word. In the archived fixture, five book titles mention saffron, while thirteen
spice titles start with it. An explicit conjunction, a missing accessory or
unknown context cannot be discarded by the discovery step. Unsupported ties
keep lexical ranking. [Modifier preferences](CATEGORY_RANKING.md#catalog-supported-modifier-forms)
preserve lexical eligibility when a supported Persian adjective has a shorter form.

### Focused Step 3 verification

The [decision and ordering report](evidence/category-discovery-focused-20261213.json)
covers seven previously missed queries and six separate role checks. All seven
previous failures received a category accepted by their frozen intent. Across
the 13 checks, correct priority rose from zero to 12 with no incorrect priorities.
`زعفرانی` alone retained lexical ranking. Each decision was repeated. This is a
targeted regression set and gives no estimate of overall search quality.

| Query | Priority |
|---|---|
| `زعفران` | ادویه و چاشنی ارگانیک |
| `نبات زعفرانی` | شیرین کننده و نبات ارگانیک |
| `عسل زعفران` and `عسل زعفرانی` | عسل طبیعی |
| `کتاب تاریخ زعفران` | کتاب تاریخ و جغرافیا |
| `چوب ماهیگیری` | لوازم ماهیگیری |

An isolated OpenSearch check indexed the 50,000 archived titles and direct category
IDs using standard title matching. The two saffron candy titles ranked first and
second. The single saffron honey title moved from sixth to first for the adjective
query and stayed first for the ingredient query. All three hit sets remained
unchanged. This check exercises the ranking plan separately from the live V2 API.
The engine test also checks an unrelated material, both word forms, an excluded
document and stable continuation order.

Rebuild a temporary profile and repeat the category decisions from the archived
Step 6 inputs with the following command.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.discovery_replay \
  "$P5_STEP6_PROFILES" "$P5_STEP6_RUNTIME/fixture_50k/sample.json"
```

## Joint category and product evidence

Revision 6 evaluates product evidence alongside local names, reviewed aliases
and shared vocabulary. It reads the shortest relevant posting list and checks
the remaining terms in each candidate's in-memory profile. A partial label no
longer limits the search to that branch. A lone label head with evidence in
another independently populated branch needs more context. The resolver keeps
a qualified multiword reading such as `چادر بازی` ahead of a partial match for
`بازی` in another department. It checks label prefixes of two to four words.

For numbers paired with supported units, the resolver recognizes joined and
spaced spellings, decimal quantities and dimensions such as `۳۰×۴۰ سانتی‌متر`.
The [measurement parser](../../src/search_platform/category_intelligence/measurements.py)
extracts unit types for category selection. The original amount and spelling
remain in lexical search. No extra search or database request is needed.

- [Schema 1.2](CATEGORY_PROFILES.md#lexical-evidence-recipe) requires at least
  three directly assigned titles per substantive term and requested unit pair
  by default. This can establish medium-confidence evidence even when the
  category name omits the product. It does not establish exact stock or size.
- Older profiles use separate counts. Each content term must have local support.
  Each unit must also meet the existing specificity and concentration gates.
  These counts can come from different products. Rebuild and pin a new bundle
  to require title-level co-occurrence and recognize joined units in catalog titles.
- A qualified multiword match takes precedence. Among single-word readings,
  measurement support can beat a literal name or synonym. An exact label or
  reviewed alias can break a tie between candidates with measurement support.
  Otherwise tied independent meanings remain ambiguous. A measurement alone
  cannot establish a product type. The original ranking and confidence gates apply.

### Focused Step 2 verification

The [decision replay](evidence/category-measurements-focused-20261212.json)
covers one development query and ten targeted variants or controls on the
archived 50,000-product, 742-category Digikala catalog. Only six titles combine
`چادر` with a person count in `تجهیزات اسکان`. The two independent captures
of revision 6 agreed, including the comparison using the previous brand bundle.

| Decision across 11 checks | Revision 5 | Revision 6 |
|---|---:|---:|
| Correct priority | 1 | 7 |
| Incorrect priority | 3 | 0 |
| Missed priority | 3 | 0 |
| Correct lexical fallback | 3 | 4 |

Both `چادر ۴ نفره` and `چادر ۴نفره` select `تجهیزات اسکان`. Explicit play tents
select `چادر بازی کودک`, including when capacity is given. Bare `چادر` and the
unrelated or unsupported controls retain lexical ranking. These are targeted
regressions. They do not measure benchmark coverage or top-ten relevance.

Rebuild the private profile from the archived Step 6 inputs and verify the
11 decisions with the following command.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.measurement_replay \
  "$P5_STEP6_PROFILES" "$P5_STEP6_RUNTIME/fixture_50k/sample.json"
```

## Tenant brand recognition

Revision 5 uses the complete brand names in the [versioned profile](CATEGORY_PROFILES.md#lexical-evidence-recipe).
The resolver builds an in-memory lookup per binding. It folds Arabic and Persian
letters, marks, case, digits, half-spaces and common hyphens. It matches the longest
complete phrase at each position, up to eight words. It skips purely numeric names
and generic labels such as `متفرقه`. A preceding `برند`, `مارک` or `brand` counts
as brand context only when followed by a recognized name.

A recognized brand can explain extra words around an independent product type.
The resolver still checks category phrases, accessories, explicit refinements and
negations. Candidate profiles with local support for all brand terms win otherwise
equal scores. The private evidence includes `brand` when the brand is used as context.
When a supported category phrase covers a complete brand name, the category wins
and the resolver ignores that brand. A different brand elsewhere in the same query
can still supply context. One matching word inside a longer brand cannot establish
a category by itself. A brand alone cannot enable category priority. The complete original query still
determines lexical eligibility and ordering within a priority group. No brand filter
is added and a brand match does not establish product availability.

### Focused Step 1 verification

The [revision 5 replay](evidence/category-brands-focused-20261212.json) checked only
five brand-related cases against the archived Digikala fixture. The resolver restored
`پیانو` to the musical instrument category. It recovered both men's and women's
sandal candidates for `صندل سفید`. Revision 9 now gives them equal priority.
Neither collision supplied brand evidence. Both `ریمل مای` and `مای ریمل`
received mascara family priority, and `رنگ مو لورآل` received hair dye priority.
These checks cover predictor decisions and ranking eligibility. They do not measure
search-page quality or overall coverage.

### Historical revision 4 replay

The [decision report](evidence/category-brands-20261212.json) compares the original
bundle and a temporary rebuild with the same corpus digest and 742 identical category
profiles. The 50,000 products provided 3,732 distinct structured labels before matching
exclusions. The benchmark accepted at least one predicted category or family member
on all 114 eligible queries, up from 113 of 321. The previously inspected test split
remained at 33 of 100. This measures category decisions only.

- `ریمل مای` now receives the same mascara family as `ریمل مشکی`, including eyebrow
  mascara. The sample has no My-brand mascara. `مای` alone receives no priority.
- `رنگ مو لورآل` now qualifies for hair dye priority.
- Revision 4 lost instrument priority for `پیانو` and ambiguous candidates for
  `صندل سفید`. Both issues were corrected in revision 5.
- A tenant must supply a brand for this feature to recognize it. For example, the
  archived sample has no `یاماها` brand entry.

### Running the brand checks

Run the focused checks with the original Step 6 profile directory and its archived materialized
sample. The command checks the input bindings, sample hash, product digest, category
profiles and repeated decisions. It prints JSON and leaves the original files intact.
Reserve `--full` for the Step 9 benchmark.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.brand_replay \
  "$P5_STEP6_PROFILES" "$P5_STEP6_RUNTIME/fixture_50k/sample.json"
```

## Resolver revision 3 · 12 December 2026

This revision keeps the existing profile format, confidence gate, lexical retrieval and
ranking formula. It changes which queries can receive category priority. The resolver
identity changes with the policy and vocabulary. Existing pinned profiles can be loaded
at service startup without retraining.

- Local labels and reviewed aliases support a single missing Persian space in a two-
  to four-token phrase. A literal local spelling takes precedence. Collisions remain
  separate candidates. For example, `مدادابرو` can resolve to `مداد ابرو`.
- Reviewed rules cover more product families, including clothing, wallets, watches,
  personal care and travel. `پالت` and `ساق` can produce competing meanings.
- Reviewed color and size expressions can be ignored for type detection. When evaluating
  remaining modifiers, the resolver prefers candidates with label or product support
  before relaxing words such as `مجلسی`. Unsupported words outside the list still
  block the match. Modifier relaxation alone cannot give high confidence.
- If no type was recognized, a single unknown word can lose a repeated letter or swap
  one homophone. A correction must land on one reviewed product noun with a unique
  exact local phrase. Known catalog terms are protected. The original search text
  stays intact, so an empty lexical result can still be empty after type recovery.
- A reviewed product noun can now qualify for medium confidence from a local profile
  even if the category has a different name. Defaults require at least ten documents,
  at least 80% of corpus support, at least 20% within the subtree, and a directly
  assigned example whose title starts with the noun. Root categories are excluded.
  This can connect `مانتو` to a tenant's `پوشش اسلامی` category. The separate
  multi-term statistical route remains low confidence. No aliases are published.

### Frozen predictor replay

The [decision comparison](evidence/category-resolver-v3-20261212.json) uses the
same verified 50,000-product bundle as the [earlier page evaluation](CATEGORY_EVALUATION.md).
It compares predictions eligible for ranking. Every query was resolved twice.
Two separate successful runs produced byte-identical reports.

| Split | Queries | Eligible before → after | Exact overlap before → after | Accepted family including exact before → after |
|---|---:|---:|---:|---:|
| Development | 221 | 41 → 80 | 33 → 74 | 38 → 80 |
| Previously inspected test | 100 | 25 → 33 | 23 → 30 | 25 → 33 |
| All | 321 | 66 → 113 | 56 → 104 | 63 → 113 |

Coverage rose from 20.6% to 35.2%. Of 281 expected predictions, 113 now have
an accepted category or family (40.2% recall). All 40 expected abstentions kept
lexical ranking. A family passes when at least one predicted ID is accepted.
Extra branches may still be irrelevant. This is a regression benchmark on one tenant.
The queries and prior test results have already been examined.

There were 51 newly eligible queries. Three former errors and one previously correct
prediction lost priority. For `کیف پول چرمی دست دوز`, the wallet and craft evidence now
conflict and the resolver falls back. For `فرش سرمه ای`, color normalization broadens
the decision from machine-made rugs to the rug parent. Inspect these two cases in
the next blind ranking evaluation. `کفش مجلسی زنانه` now receives a footwear prediction.
No new end-to-end search or relevance measurements are implied by this replay.

Run from the repository root with the archived Step 6 profile directory containing
`summary.json` and `catalog/`. The command checks the artifact hash and binding,
rejects unstable captures and writes a report to standard output.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.p5_evaluation.replay \
  "$P5_STEP6_PROFILES"
```

## Inputs and language rules

Construct `PersianCategoryResolver` with verified `LoadedCategoryProfiles` bundles.
Use the [guarded runner](CATEGORY_RESOLVER.md) with authenticated claims, the exact
expected binding and the loaded snapshot. The registry keys include tenant,
sources, generation, taxonomy and profile versions; an unregistered binding cannot
return another bundle's categories. Loading a new profile requires constructing a
new resolver. There is no active-profile selection or refresh service yet.

The resolver indexes category labels, reviewed aliases, name tokens, ancestor
paths and retained product-term counts once at construction. Shared vocabulary
targets are phrases resolved against that local index, never invented category
IDs. For example, `کتونی` can resolve to `کتانی` for one tenant and `کفش ورزشی`
for another. A supported `کفش` parent can be a low-confidence fallback when neither
specific category exists. A generic department is not an implicit fallback.

Private inference features fold Persian/Arabic letter variants, remove marks and
normalize a small set of colloquial modifiers such as `مردونه` and `زنونه`.
Other numeric spans and codes are excluded. The original query text and its input receipt
remain intact. Colors and vague sizes cannot independently anchor a category;
`کوچیک` does not mean a children's category. These words are not converted into
product attribute filters.

Literal labels and reviewed aliases supply direct evidence. Category label heads
also permit partial type matches. Shared rules handle a small explicit vocabulary
of common types and compounds. Longest phrases preserve accessory intent:
`قاب گوشی` cannot fall back to a phone category merely because the phone exists.
A missing vocabulary target requires independent support for the complete
measured phrase. Embedded device words alone cannot rescue an absent accessory.

The vocabulary preserves alternatives for polysemous text. `قلم` can mean a
writing pen, stylus or brush where the tenant has those categories. `موس` may refer
to a computer mouse or hair mousse; the spelling `ماوس` has computer targets only.
Tenant labels/aliases remain evidence and are not rewritten by these rules.

## Decisions and evidence

Compatible ancestor/descendant type matches are combined. Named refinements may
select supported descendants, while unrequested child specificity is removed when
a supported broader category survives. Unresolved conflicts remain ambiguous. More
than three tied meanings cause abstention; the resolver does not silently drop
alternatives to fit the result contract. Unknown content or negated intent also
causes conservative abstention.

Title-supported variants and declared type rules can return a V1.1 `CategoryFamily` with
up to 16 actual local category paths. Men's/women's/children's shoe branches are
variants of one shoe intent, rather than competing meanings. The same mechanism
serves other declared types, such as shampoo, phones and headphones. It never
merges polysemous `قلم` or `موس`, unknown context or disjoint product types.
More than 16 family branches abstain without truncating alternatives.

Product evidence can explain additional context after a type match when each
extra term has at least three supporting documents. Outside the reviewed noun, title discovery and measurement
paths above, a product-only prediction requires at least two distinct content terms, complete
query coverage and, for every term in the candidate profile:

- At least three supporting documents.
- Category support at least 50% of corpus support.
- Category support at least 20% of the category's subtree products.

These are integer heuristic gates. They are not calibrated probabilities. When
several supported leaves share a supported ancestor, product-only evidence uses
the most specific supported common ancestor. A brand word alone is insufficient.
Names-only bundles naturally have no product-term inference.

Results contain up to three deterministic local category IDs and complete paths,
typed evidence reasons and ordinal heuristic confidence. Literal unique matches
can have `high` strength, rule/partial/ambiguous matches use `medium`, and
multi-term product-only or parent-fallback matches use `low`. No calibrated confidence or
model identity is claimed. The resolver revision fingerprints the algorithm
version, policy and language vocabulary/normalization configuration; the binding
separately pins catalog artifacts.

Protected identifier intent and explicit category selections bypass inference in
the runner. Predictions carry no hard-filter instruction and cannot overwrite
supplied product categories. Future optional tenant models use the same result
contract and the runner's existing compatibility/deadline/fallback checks.

## Bounds

Default limits are 32 loaded bundles, two million index/posting entries, 32 query
tokens, 4,096 posting visits per inference and 512 candidate categories. Startup
overflow fails the constructor. Query overflow abstains without returning partial
guesses. Vocabulary is bounded to 256 rules with unique normalized sources.
Target lookups are precomputed at startup, and inference yields cooperatively
while processing candidates. The runner retains its 50 ms total deadline and
bounded outstanding work. These controls are not sustained capacity evidence.

## Offline reproduction and observations

The [capture command](../../qualification/relevance/predict_categories.py) loads
the retained Step 3 catalog and names-only bundles using independently trusted
binding pins. It needs no database, bearer credential or external model:

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.predict_categories \
  /private/profiles /private/new-prediction-capture \
  --expected-summary docs/p5/evidence/category-profiles-20261211.json
```

The output directory must be new. It retains private `records.json` and
`summary.json` files, including category label paths, resolver/artifact identities
and descriptive timings. Failed controls are retained and make the command fail.
The frozen [query set](../../qualification/relevance/datasets/category-prediction-queries-v1.json)
contains 33 queries. Its out-of-catalog controls describe this particular fixture;
they are not universal judgments for other catalogs.

The original V1.0 run captured 66 results across both modes and repeated each inference to
check determinism. All abstention and protected/explicit-intent controls passed.
Each mode produced six predicted, seven ambiguous and 20 abstained results.
The additional `شامپو ضد شوره` and `خودکار پن تل` context probes abstained in
both modes, so this sample does not demonstrate a catalog-evidence coverage gain.

Observed examples, still **unreviewed**:

| Query | Retained behavior |
|---|---|
| `کفش`, `کفش مشکی`, `کفش سیاه` | Abstain: many separate shoe branches and no supported unified shoe node |
| `کتونی`, `کتونی کوچیک` | Three sports-shoe alternatives; small does not select age |
| `کفش رسمی مردانه`, `کفش پسرانه` | A supported local category |
| `قلم`, `قلم قرمز` | Writing-pen and brush alternatives |
| `گوشی سامسونگ`, `قاب گوشی`, `ماوس` | Abstain: relevant device categories absent from this taxonomy |
| Color, size, gender alone; noise/code; unknown or negated context | Abstain |

An initial pilot exposed `ماوس` incorrectly expanding to the local hair-mousse
label. The final vocabulary separates that spelling and has a synthetic regression
covering hair-only and mixed computer/hair catalogs. The final capture includes
the corresponding abstention control.

The [verification record](evidence/category-prediction-20261211.json) contains
artifact and source fingerprints, counts and timing observations. All 31 new
predictor tests passed, including one shared engine over two differently structured
synthetic tenant catalogs. The focused regression run passed 267 tests; 28 existing
live OpenSearch normalization cases were skipped because their test URL was unset.
Strict mypy, Ruff lint/format and diff checks passed.

The [category priority follow-up](CATEGORY_RANKING.md#category-priority-regression)
supersedes the original broad-shoe abstention using coherent families and stronger
default category ranking. The real fixture contains one taxonomy; human category judgments, precision/recall,
calibration, ranking improvement, multiple-catalog quality and sustained serving
capacity remain open. [Step 5](CATEGORY_RANKING.md) integrates bounded category ranking signals while
preserving lexical recall and existing search contracts. All hybrid switches
remain off.
