# P5 Step 5: bounded category ranking in V2 search

`POST /v2/search` uses confident category predictions as the primary relevance
preference when this feature is enabled. The feature switch defaults off.
Unconfigured tenants retain ordinary lexical
search. It uses the [shared predictor](QUERY_CATEGORY_PREDICTION.md) and verified
[profile bundles](CATEGORY_PROFILES.md); a tenant classifier is not required.

The service and frozen plan are in
[ranking.py](../../src/search_platform/category_intelligence/ranking.py).
[contextual.py](../../src/search_platform/search/contextual.py) applies the plan
inside the existing authenticated V2 preparation, admission and PIT journey.
V1, hybrid search and supplied product categories are unchanged.

## Ranking behavior

Revision 13 adds [title-based backoff](QUERY_CATEGORY_PREDICTION.md#resolver-revision-13).
For multiword requests with ten or more varied literal starts in the selected
branch, a second spelling clause could push a page of literal matches down.
New plans leave that clause out. Existing cursors retain their frozen plan.
The [revision 13 report](CATEGORY_REV13.md) covers the evaluation and how
to handle existing indexes with nested offers.

A plan requires every selected category to have medium/high heuristic strength or
a versioned calibrated probability of at least 0.70. Ambiguous, abstained and
low-strength results receive no boost. The deployed provider is currently the
shared Persian baseline; its ordinal strength is not a calibrated probability.
Model training, selection and activation remain future work.

The ordinary priority plan scores eligible lexical matches with this formula.

```text
base = 0.5 * lexical_score / (1 + lexical_score)
rank = base + (1.0 if category_ids intersects the predicted categories else 0)
```

Category matches occupy scores from 1.0 to 1.5; other matches remain below 0.5.
Lexical relevance orders items inside each group. The plans below have
additional rules for more specific requests.

### Context and correction plans

Revision 12 can pin up to eight folded words in `title_context`. The
`category-priority-4` plan uses literal terms to score existing matches.
Matching every requested title word can beat category membership. Multiword
queries can also reward material, product type and partial title matches.
Recognized accessory relationships, child audiences, body areas and design
motifs require every term for an extra weight. Latin words, materials and
selected compound colors suppress generic category boosts. For these queries,
a product in the selected category can still earn a smaller boost by matching
the requested audience, or the product word in a simple color query. A separate
tier rewards a product matching multiple material terms. These signals cannot
verify physical compatibility, availability or the truth of a claim.

The `category-corrected-1` plan adds one title alternative to the existing
lexical query, bounded by the selected category IDs and original filters.
It requires the corrected head or synonym pair and retains recognized audience
and accessory terms. Additional attributes contribute to ordering. A matching
product need not have every requested attribute. Replay checks the permitted
edit against the original request and uses the frozen category proofs.
The [revision 12 evaluation](CATEGORY_CONTEXT.md) describes the limits.

### Catalog-supported modifier forms

`category-priority-2` applies only to a single selected category. The tenant's
titles must support the leading type and the query modifier must behave like a
modifier across multiple product heads. A Persian adjective ending in `ی` can
also match the form without the last letter when that shorter word follows the
same product head in this category. The shorter form must itself be a discovered
type or recur in at least three titles with that head in the category. A spelling
suffix alone cannot activate the preference. The plan stores one verified query
modifier for deterministic replay. No synonym is published.

This plan uses the same original lexical eligibility query. A native maximum
selects a single title and category contribution. The exact adjective contributes
1.36, the supported shorter form 1.18, other in-category matches 1.0 and remaining
matches zero. The lexical component is `0.125 * score / (1 + score)`, preserving
order within each band. For example, `قفسه فولادی` can rank an exact title ahead
of `قفسه از جنس فولاد`, followed by other shelves. A document matching only the
shorter form gains no eligibility. Existing cursors retain their original formula.

### Catalog-supported spacing in retrieval

The predictor can recognize a joined spelling by comparing letters without
spaces. OpenSearch still sees one token where the product title contains several.
With category ranking enabled, `category-priority-3` adds one title phrase to the
original V2 search. It requires a confident single category, an analyzed searchable
title and one unambiguous alternative spelling. That form must begin at least
three varied titles in the same category by default. Labels alone are insufficient.

The alternative covers the entire query with identical folded Persian letters.
It can join or separate words. Title evidence covers up to three words.
Unmatched qualifiers, identifiers and punctuation prevent expansion. The extra
branch requires the complete phrase in order with no gaps and membership in the
predicted category. Original clauses remain available across categories.
Tenant, offer, visibility, suppression and structured filters apply to both
branches. One search produces the combined hits, facet counts and pagination.
Exact identifier clauses still use the original input.

In the [focused OpenSearch check](evidence/category-title-spacing-20261213.json)
on 50,000 archived titles, `کیسهآبگرم` went from zero to 22 matches, `پاکتهدیه`
from zero to 66 and `ساکخرید` from zero to 202. The separate
[V2 integration test](../../tests/test_category_ranking_journeys.py) checks one
search, excluded readings, filters, counts and cursor replay with inference disabled.

### Category membership

A type can span several real taxonomy branches. For example, a broad shoe intent
covers women's, men's, children's and infant shoe branches without inventing a
canonical shoe node or choosing an arbitrary gender. V1.1 predictions represent
one coherent family of up to 16 local paths. Families can come from shared
vocabulary rules or [query-time title and taxonomy evidence](QUERY_CATEGORY_PREDICTION.md#query-time-category-combinations).
Each member receives equal priority. Lexical relevance determines order across
the entire family.

`category_ids` includes assigned ancestors, so a supported parent prediction can
match its indexed subtree. The contribution is added once even when several
category paths overlap. Category membership alone cannot admit a product.
The spelling plan can add exact phrase matches. Other plans preserve the
original hit set, totals and facet counts. Item ID
remains the deterministic score tie-breaker. Native `function_score` membership
filters add the category priority once; Painless only normalizes the lexical score.
Category membership does not use scripted field lookup in this path;
its engine behavior must be qualified on the deployment's search configuration.

The first decision is skipped for:

- Protected identifiers or explicit category scopes.
- Explicit sorting, grouped search or any nondefault text matching mode.
- An index without keyword/doc-values category membership.
- An unregistered tenant/source/generation/version/epoch, missing or invalid
  profiles, resolver failure or insufficient evidence.
- An oversized context plan or changed/hidden category path.

Structured filters and offer eligibility continue to apply to every result. Query
aliases retain their existing interpretation rules; prediction sees the original
query. The spelling-correction aggregation uses the original lexical scope. The
predictor leaves the original query intact and never imposes a color or size filter.

The startup registry selects one independently pinned profile per single-source
serving scope. Before accepting a new plan, one additional bounded SQL read checks
up to 32 category ancestors against their canonical incarnation/head revisions and
live taxonomy references. This read uses the existing authenticated transaction;
no database connection crosses engine I/O. Disabled, unsupported or unregistered
requests add no category SQL. Inference retains the runner's 50 ms deadline and
eight-task bound, with prebuilt indexes and no inference I/O.

### Distinct meanings

The `category-meanings-1` plan preserves two or three category IDs in evidence
order. [MeaningPage](../../src/search_platform/search/category_meanings.py)
uses filtered top hits inside the same OpenSearch request. Each category gets
up to two results when the requested page fits two per category, otherwise one.
A category without eligible products contributes nothing. Each group looks at
enough hits to skip items already selected by stronger groups. At most twelve
extra hit records are read, and at most six products move to the front.
Remaining hits retain ordinary category priority and lexical order. The root
query owns totals and facets. All groups inherit the same filters and suppression.

The private hit boundary stores the promoted IDs and the last ordinary sort
tuple. A page inside the leading groups recomputes them on the frozen PIT and
verifies their IDs. A post-filter keeps already emitted picks out of the ordinary
stream. Once the groups are exhausted, pagination uses the saved sort tuple
without requesting more groups. The [route test](../../tests/test_category_ranking_journeys.py)
checks overlapping products, filtered groups, facet counts and replay with the
predictor disabled for page sizes one through four.

## Selectable category suggestions

The first combined `POST /v2/search` page immediately returns results. When two
or three distinct interpretations have eligible hits it can also return
`category_suggestions`, ordered by evidence. Each entry contains a `category_id`,
a tenant taxonomy `label` and an exact positive `count`. Labels come from the
verified generation. Repeated leaf names include the nearest distinguishing
ancestor. Unresolved duplicates or a response size limit suppress the suggestions.
Related branches of a single type stay combined without prompting the shopper.

Counts use the existing filtered top-hit buckets. A shared product counts once
in each applicable bucket. Other lexical results can fall outside every bucket.
Use `item_total` for the combined count. Suggestions add no search or SQL calls.

1. Save the original first-page request and its suggestions. Display the results
   and offer each label alongside an option to see all matches.
2. On selection, send a fresh request with the same query and filters, adding
   `category_choice` with the selected ID. Use a fresh idempotency key.
   The service revalidates the plan and adds a category membership filter.
   Counts, facets and offer eligibility reflect the narrowed search. The response
   echoes `category_choice` on hit pages. A cursor alone continues that search
   even if the predictor is subsequently disabled.
3. Clear by resending the original request without `category_choice`. Discard
   the selection when the query changes. Release unused search contexts normally.
   These are new searches with ordinary billing and a fresh index snapshot.

The selection is specific to the tenant, source, generation and qualifying query.
An unknown or no-longer-supported choice returns HTTP 422
(`FACET_CATEGORY_INVALID`). A new filter can legitimately leave zero results.
This field is separate from merchant-defined `category_scopes`. It cannot
activate a facet profile or be combined with a scope, profile, protected IDs,
explicit sort, grouped search or a nondefault text mode.

The [focused browser record](evidence/category-suggestions-focused-20261213.json)
covers a 390-pixel viewport on the 50,000-product Digikala fixture. The local
[preview](../../scripts/category_preview.py) uses a loopback V2 service
(`DEMO_API_URL`), its matching local settings and a private fixture directory
(`DEMO_STATE` containing `owner.json` and `status.json`). With those configured,
run `uvicorn scripts.category_preview:app --host 127.0.0.1 --port 28145`.
Open `/?q=قلم` and select either suggested branch, then choose `همهٔ نتایج`.
The [V2 test](../../tests/test_category_ranking_journeys.py) also checks an
independent tenant with styluses, writing pens and brushes, including one
product in two branches. See the [Step 9 paired evaluation](CATEGORY_STEP9.md) for the subsequent full run.

## Cursor and billing behavior

The accepted plan stores its exact profile binding, resolver identity, input hash,
category/path proofs, formula version and capped weight in the existing private
context policy binding. The query fingerprint includes that plan and the ranked
body. A plan is limited to 4,096 serialized bytes and must also fit the existing
8,192-byte combined binding limit; a new decision that does not fit is omitted.

Hit and facet continuations reconstruct the same ranked query from their saved
plan, without loading profiles or running inference again. Legacy `category-soft-1`
contexts retain their original 0.10 score contribution, script and wire format;
new decisions use `category-priority-1`, `category-priority-2`, `category-priority-3`
or `category-meanings-1`.
The spelling plan stores its exact phrase for replay. A replica with the
feature disabled can continue an already issued ranked PIT. Newly enabled ranking
does not change old unranked contexts. Corrupt or mismatched replay state fails
the cursor rather than changing order. Existing expiry, suppression, ownership,
release and generation authority checks still apply.

The route, page-size quote and billing keys are unchanged. Existing paid replay
returns the committed response; it does not rerun inference or charge again.
Search-engine failures retain the existing failure/refund behavior.

## Deployment and rollback

Apply migration **0114** before starting this application version. Migration 0108 extends the
closed contextual binding validator with the optional typed ranking plan. The
helper validates its format, tenant/source/generation scope, path bounds and score
cap. Existing rows and requests retain their serialized bytes. Function ACLs and
invoker behavior are preserved; the saved previous definition is private.
Migration 0109 accepts bounded priority plans while retaining the legacy soft
validator and existing cursor semantics. Migration 0110 checks the additional
modifier field and single-category requirement before applying the existing
priority-plan checks. Migration 0111 validates a bounded Persian spelling and
requires one category. Migration 0112 validates the ordered list of two or three
meanings using the same scope and proof checks. Migration 0113 accepts an optional
`category_choice` only when the saved meanings plan includes that ID.
Migration 0114 validates the two context plans and reuses the category
priority checks for scope, weight and proofs.
Deploy the schema before the service, then select rebuilt
schema 1.3 bundles to enable title discovery. Older bundles remain loadable.

The deployment manifest contains `schema_version: "1.0"`, an operator `revision`
and up to 32 `bundles`, each with `directory` and independently trusted `expected`
`CategoryBinding` fields. Relative directories resolve beside the manifest.
Select exactly one profile version for each scope. Load the whole deployment
atomically: an invalid/missing bundle logs `category_ranking_deployment_unavailable`
and leaves ordinary lexical search available. There is no hot reload; restart
replicas with a new manifest to select updated profiles.

For the retained private fixture, create a mode-0700 directory containing the
verified `catalog/` bundle and publish a private manifest using the Step 3 evidence
pins, rather than copying expected hashes from the bundle being checked:

```python
import json
from pathlib import Path
from scripts.build_experiment_fixture import write_json

pins = json.loads(Path("docs/p5/evidence/category-profiles-20261211.json").read_text())
write_json(Path("/private/category-profiles/deployment.json"), {
    "schema_version": "1.0",
    "revision": "private-pilot-1",
    "bundles": [{"directory": "catalog", "expected": pins["live_fixture"]["catalog"]["binding"]}],
}, private=True, initial=True)
```

Other deployments need their own trusted build pins. Make the manifest and bundles
readable by the API UID and mount them read-only. Configure the API process:

```dotenv
SEARCH_INDEXED_ENABLED=true
SEARCH_CATEGORY_RANKING_ENABLED=true
SEARCH_CATEGORY_RANKING_MANIFEST=/category-profiles/deployment.json
```

For Compose, supply a private override mounting that directory at
`/category-profiles:ro`; the main Compose file passes the switches but adds no
automatic host mount. All hybrid switches remain false.

Disable the ranking switch to stop new plans. Existing ranked contexts keep their
accepted query until release/expiry. Drain both context plans from sessions
and leases before downgrading 0114. Drain selected-category sessions and leases
before downgrading 0113. Drain meaning plans from sessions and leases
before downgrading 0112. Drain spelling plans from sessions and leases
before downgrading 0111 and modifier plans before downgrading 0110.
Before downgrading schema 0109, drain priority
contexts and leases, including expired rows; legacy soft contexts may remain.
Downgrading 0108 also requires removing legacy ranking contexts. The migrations
refuse unsafe downgrade and restore the exact previous validators.

## Initial soft ranking checks and limits

The [verification record](evidence/category-ranking-20261211.json) contains exact
test results, code/capture fingerprints and qualification limits. Tests cover two
differently structured synthetic tenants, drift and unavailable artifacts, typed
plans, bypass decisions and score caps. Real engine and V2 checks cover score
arithmetic, all eligible matches, deterministic complete pagination, structured
filters, explicit sort/identifier behavior, stale paths and cursor replay after
removing the resolver. Migration tests check 0107/0108 round trips, old bytes,
grants, malformed/foreign plans and downgrade guards.

The focused unit/regression run passed **283 tests**, with 28 existing real
normalization cases skipped because their separate OpenSearch URL was unset.
Ten unique real dependency checks passed across targeted runs: three new checks
and seven existing facet, explanation, matching and paid replay/wallet journeys.
Strict mypy, Ruff lint/format, Compose configuration and diff checks passed.

Host dependency runs used `--noconftest`: the existing container-oriented audit
enumerates unrelated host processes as surviving fixture children. A separate
owned-resource audit found zero source leases, ranked contexts, runtime sessions,
probe indexes or migration databases, with all 50,000 indexed products retained.
One earlier V2 journey returned an engine 503 while other local checks were
running; its root cause was not established. Serial reruns and the final paired
capture passed. Sustained capacity remains unqualified.

The initial soft-boost qualification used two temporary APIs over the owned
50,000-product fixture and captured **34 queries and
68 results**, up to 50 items per query. All exact totals and configuration pins
agreed, all 14 bypass controls retained their ranking, and paid idempotent repeats
returned equal responses. Six queries changed order: formal men's shoes, boys'
shoes, red pens, paintbrushes, wireless headphones and tablets. Query relevance is
**unreviewed**; changed order is not evidence of improvement. The temporary APIs
were stopped after capture. Default deployment configuration remains off.

Reproduce the paired capture against two owned loopback APIs, with the candidate
configured as above and the baseline switch off:

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.compare_category_ranking \
  /private/fixture /private/new-ranking-capture \
  --baseline-api http://127.0.0.1:8081 --candidate-api http://127.0.0.1:8082
```

This verifies behavior on one real taxonomy and small synthetic alternatives.
Profile evidence remains frozen until rebuilt; the path check does not discover
new categories or refresh product statistics. Coherent broad types now span
supported local branches; a type synonym without lexical matches still returns
no matches. Human relevance review, broader taxonomy coverage, two real
catalogs and sustained capacity remain open before rollout. Product-side category
suggestions, attribute preference ranking and optional tenant-model lifecycle also
remain later work.

## Category priority regression

The initial small boost let rare color words outweigh the product type. The
predictor also abstained when shoes spanned several gender and age branches.
The current policy groups related branches into one product type and ranks its
matches ahead of modifier-only matches. All eligible items remain searchable.

The [priority verification record](evidence/category-priority-20261211.json) covers
the new contract, legacy cursor replay, score bands, migration and paid search.
The focused suite passed **333 tests**, including the 28 live normalization
checks skipped during the initial run. One test exercises a tenant label outside
the shared vocabulary. Another checks that sibling categories share one ancestor
proof without boosting the whole department. **Seven additional tests** passed
against PostgreSQL and OpenSearch, including facet, replay and billing checks.

The local 50,000-product Digikala preview returned the following results across
all pages. Each row with a prediction had every matching category item before
the first item outside the predicted categories.

| Query | Category branches | In category | Outside | Total | Pages of up to 100 |
|---|---:|---:|---:|---:|---:|
| `کفش قرمز` | 7 | 1,333 | 162 | 1,495 | 15 |
| `شامپو قرمز` | 3 | 306 | 158 | 464 | 5 |
| `خودکار قرمز` | 1 | 129 | 168 | 297 | 3 |

For `کفش قرمز`, red shoes led the results. The source taxonomy also places
sandals and slippers in its footwear branches. The color-only query `قرمز`
and ambiguous `قلم قرمز` received no category priority and retained their
full lexical order. Switching priority on preserved the exact set of item IDs
for all five queries. The preview and V2 API agreed on the first ten items.
These checks cover ordering on one catalog. Human relevance review and
sustained capacity testing remain open.
