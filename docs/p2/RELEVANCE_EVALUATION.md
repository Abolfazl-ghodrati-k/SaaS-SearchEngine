# Phase 2, Step 1: relevance evaluation foundation

Recorded: 2026-11-16. The owner explicitly assigned development of this step.
The offline tooling and synthetic starter collection are implemented. A real-catalog,
human-reviewed relevance baseline remains pending; this delivery does not complete
the wider Persian relevance phase or establish production readiness.

## What is included

- Strict, versioned catalog/query/judgment and ranked-result file contracts.
- A finite Persian commerce starter collection: 18 synthetic products, 32 queries,
  80 proposed judgments and 12 query families. All judgments remain `draft`.
- Query families kept together across 20 development and 12 test queries.
- Seed-blind candidate export and explicit assessor-label import into a new version.
- Offline ranking, exact-intent, abstention, hard-constraint and coverage metrics.
- Baseline/candidate differences on identical retrieval inputs, overall, per slice
  and per split. Differences are descriptive; no confidence intervals or statistical
  significance are claimed.

The workflow reads and writes local files. It does not execute a search, charge a
wallet, create indexes, change serving behavior or measure performance.

## Use the workflow

Run commands from the repository root using the existing development environment.
Each output path must be new; files are never overwritten.

Validate the starter collection:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation validate \
  qualification/relevance/datasets/persian-commerce-v1.json
```

Export candidates for an assessor. Query and candidate order are deterministically
shuffled; proposed grades, expected outcomes, label notes and engine identities are
withheld. Keep the full seed dataset separate from assessors during blind review.
By default the pack contains the collection's existing label pairs. Use the
[Step 8 workflow](#step-8-real-catalog-review) to add candidates from captures and
manual nominations.

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation review-pack \
  qualification/relevance/datasets/persian-commerce-v1.json \
  --output /tmp/persian-review-pack.json
```

The assessor returns a separate JSON submission:

```json
{
  "dataset_sha256": "COPY_THE_FINGERPRINT_FROM_THE_REVIEW_PACK",
  "reviews": [
    {
      "query_id": "COPY_QUERY_ID",
      "item_id": "COPY_CATALOG_ITEM_ID",
      "grade": 3,
      "constraint_violation": false,
      "assessor": "reviewer-pseudonym",
      "notes": "Reason for this judgment."
    }
  ]
}
```

Import a complete or partial review into a new dataset version:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation apply-review \
  qualification/relevance/datasets/persian-commerce-v1.json \
  /tmp/persian-review-submission.json --version 0.1.1 \
  --output /tmp/persian-reviewed.json
```

Imported pairs become `reviewed` and other pairs retain their status. Preserve the
original pack and each assessor's raw submission. A differing previously reviewed
label is rejected: adjudication must produce a separately documented collection,
rather than silently replacing an assessor. If review changes whether a query has
any relevant item, revise `expected_outcome` explicitly in that collection. Exact
intent cases in this version require a known grade-3 target or a `no_relevant`
outcome; uncertain/substitute-only cases need collection review before import.

Create a capture template from the dataset you intend to score:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation template \
  /tmp/persian-reviewed.json --output /tmp/persian-baseline.json
```

Populate it with **captured engine output**, never by copying the expected labels:

- Replace the run, engine/source revision, configuration revision and index
  generation placeholders with the actual capture identities.
- Keep `context_sha256`, tenant and source unchanged. Use the frozen evaluation
  time, catalog, query text and structured filters when executing searches.
- Record product `item_id` values in returned order, after the endpoint's existing
  grouping/eligibility rules. This scorer evaluates product rankings, not offers.
- For a paginated run, retrieve up to the declared `depth` (default 200, permitted 200–1000). If fewer
  results exist, set `exhausted: true` only after verifying there are no more pages.
  A short first page with more results is not an exhausted search.
- Set each completed entry to `status: "ok"`, with its `item_ids`. Represent a
  failed search as `status: "error"`, no results, `exhausted: false`, and a redacted
  error description. Errors stay in applicable score denominators.
- Release any captured search cursors using the existing endpoint lifecycle.
  No live-capture adapter is provided by this step; endpoint, billing, filter and
  frozen-time mapping require the investigation described below before automation.

For the [single-page hybrid API](../p4/PUBLIC_HYBRID_SEARCH.md), pass
`--result-scope bounded_candidates --depth 100` to `template`. Request that
page size and record the actual list, including any short or empty success.
Leave `exhausted: false` for every query. A bounded page cannot establish that
the catalog was exhausted. Recall cutoffs above the captured depth are reported
as unavailable. Compare runs with the same scope and depth.

Unexecuted templates, missing/duplicate queries, duplicate ranked IDs, unknown item
IDs, mismatched catalog/context and incomplete pagination are rejected. The file
contract verifies capture declarations; it cannot independently prove that a remote
engine used the stated catalog/configuration or exhausted its results.

Score a run, then compare a candidate with the same baseline:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation evaluate \
  /tmp/persian-reviewed.json /tmp/persian-baseline.json \
  --output /tmp/persian-baseline-report.json

PYTHONPATH=src .venv/bin/python -m search_platform.evaluation evaluate \
  /tmp/persian-reviewed.json /tmp/persian-candidate.json \
  --baseline /tmp/persian-baseline.json \
  --output /tmp/persian-comparison.json
```

## Step 8 real-catalog review

Use dataset schema `1.1` for an approved catalog snapshot and a privacy-filtered
Persian query sample. Freeze the product IDs, catalog revision, evaluation time,
query text and filters before capturing results. Each query can start with
`expected_outcome: "unreviewed"` and empty `judgments`. Use `validate` to obtain
the retrieval-context fingerprint and see how many outcomes are pending.

Capture incumbent and candidate rankings using the same snapshot, eligibility
rules, and retrieval depth. Complete one ranked-result file per engine using the
template above. Record actual engine, configuration and index revisions. Ranked
captures continue to use schema `1.0`.

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation review-pack \
  catalog.json --run incumbent.json --run candidate.json \
  --pool-depth 20 --nominations nominated-pairs.json --output assessor-pack.json
```

Each `--run` adds the top 20 returned products per query by default. Set
`--pool-depth` between 1 and 200. The pack deduplicates results across engines,
existing labels and optional manual nominations, then shuffles each query's
candidates deterministically. Assessors receive query text, filters and product
details. Keep engine identities, ranks, capture failures and the source labels
with the evaluation owner. The nominations file contains `context_sha256` from
`validate` and a `pairs` array of `{ "query_id": "…", "item_id": "…" }` from the
frozen collection. Use nominations to add manually identified products and
contrast cases, including queries whose captures returned no products.

Import labels with `apply-review`. A submission can also include an `outcomes`
array with entries such as `{ "query_id": "q1", "outcome": "relevant", "assessor":
"reviewer-pseudonym" }`. The assessor resolves a query as `relevant` or `no_relevant`
using the catalog and its constraints. A zero-result capture by itself leaves that
outcome pending. Outcomes can accompany a label submission or be imported in a
later version. Keep each original reviewer submission to preserve who made the
decision and to support adjudication.

Comparison requires resolved outcomes for every query and human-reviewed labels
for an approved schema `1.1` collection in the default scoring path. Mark automated
labels and outcome decisions using `assessor_kind: "automated"` in the submission
and pass `--allow-automated-review` to score them as pilot evidence. The report
counts the automated labels and outcomes. Review updates preserve the retrieval
fingerprint, so the original captures can be scored together after review. Check
judged coverage and critical exact-intent slices before tuning.

## Judgment and metric specification 1.0

Assess fulfillment using the query, explicit filters, frozen catalog and evaluation
time: 0 = irrelevant; 1 = related but does not fulfill intent; 2 = relevant substitute;
3 = exact or strong fulfillment. An explicit hard-constraint violation is recorded
separately and gives that pair an effective score of zero regardless of its semantic
grade. Unknown pairs remain unjudged; absence of a label does not prove irrelevance.

| Metric | Definition |
|---|---|
| NDCG@5/10/20 | Gain `2^effective_grade - 1`, discounted by `log2(rank + 1)` at one-based rank, divided by ideal judged-pool gain. **NDCG@10 is primary.** Grade-1 partial matches retain their graded gain. |
| Precision@10 | Effective grade ≥2 results in the first ten, divided by ten even for short lists. |
| Judged recall@100/200 | Known effective grade ≥2 items retrieved within the cutoff, divided by all known relevant items. The cutoff must fit the declared retrieval depth. |
| Exact MRR@10 / HitRate@10 | On exact-intent queries, reciprocal rank / presence of the first effective grade-3 target within ten results. A grade-2 substitute is not an exact hit. |
| Abstention correctness | On `no_relevant` queries, one for a successful empty response and zero for returned items or a failed search. |
| Unjudged rate@10 | Unjudged returned items divided by the number actually returned within ten; zero for no returned items. Also inspect counts and label coverage. |
| Top-one constraint violations | Indicator and integer count of known hard-constraint failures at the first result. Unjudged items cannot be certified constraint-safe. |
| Error rate | Failed query captures divided by all query captures. |

Queries without known relevant items are excluded from NDCG, recall and exact-hit
denominators, and evaluated separately for abstention. Applicable quality metrics
for failed searches are zero. Every aggregate publishes its metric denominators.
Query-macro and declared-weighted averages are both provided; synthetic weights are
not measured production traffic. No cutoff, correction or quality threshold is
selected retroactively from a result.

`context_sha256` binds catalog contents/revision, tenant/source, query IDs/text/filters
and evaluation time. Label review, collection version, slices and weights can change
without rerunning the same retrieval. `dataset_sha256` in reports freezes the complete
scoring collection including those labels; `run_sha256` freezes captured results and
engine metadata. Compare runs against one scoring collection and equal capture depths.

The chosen recall cutoffs are 100/200 from the existing evaluation roadmap; an older
architecture note says 100/300. This explicit v1 choice does not rewrite historical
requirements. Statistical comparisons with family-clustered confidence intervals,
disagreement measurement and release thresholds remain future qualification work.

## Starter collection boundaries

The fixture covers Arabic/Persian character variants, three digit scripts, ZWNJ and
spacing, exact models/SKUs, units/capacity, transliterated brands, typo and clean-query
pairs, explicit stock/price/color constraints, unavailable products and meaningless
queries. The title/structured/image-only red Pentel cases preserve the intended
fulfillment labels even when lexical retrieval cannot recover them.

There are no actual images. `evaluation_oracle_*` attributes are hypothetical evidence
for assessment only and **must never be indexed or used as retrieval features**.
The readable same-offer summary is also a fixture description, not the production
offer schema. Neither case qualifies an image or production ingestion adapter.

All labels are draft; the starter deliberately emphasizes clear grade-0/grade-3
distinctions. Unit tests separately verify grades 1 and 2. An actual judged collection
needs representative partial/substitute cases, assessor review and a held-out subset
that is not used to tune normalization or ranking.

Every report carries `release_ready: false`. Completing reviews alone does not change
that; real-data, operational and product acceptance remain independent decisions.
See the [investigation log](INVESTIGATIONS.md) before expanding or automating capture.
