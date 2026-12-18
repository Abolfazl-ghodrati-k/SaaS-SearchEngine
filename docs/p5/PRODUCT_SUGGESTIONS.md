# Step 8 — Offline product category suggestions

[ProductSuggester](../../src/search_platform/product_intelligence/suggestions.py)
supports missing assignments and independent review of existing assignments.
It shares verified tenant taxonomy paths and reviewed aliases with the query
predictor. It has a separate input, training partition, decision format and
version. It runs only when invoked explicitly. There is no catalog write-back,
provisional search category, online model routing or background retraining.

## Batch use

Use a verified single-source [profile bundle](CATEGORY_PROFILES.md), an
independent JSON `CategoryBinding` pin and UTF-8 JSONL input. Each row is a
[ProfileProduct](../../src/search_platform/category_intelligence/profiles.py)
with the following shape. Replace the illustrative identifiers with the
actual tenant, source and generation from the selected deployment.

```json
{
  "tenant_id": "sample-store",
  "source_id": "primary",
  "generation_id": "12345678-1234-4234-8234-123456789012",
  "item_id": "product-1",
  "title": "کفش پیاده روی زنانه",
  "category_ids": [],
  "attributes": [{"key":"brand","values":["برند نمونه"]}]
}
```

Put each object on one line. The optional training file has the same schema with
nonempty supplied category IDs. Use disjoint item IDs for training and review.
A missing training file selects label and alias matching alone. The maximum is
50,000 rows per file and 128 KiB per row. Use a new private destination.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.product_intelligence.batch \
  /private/profiles/catalog /private/incoming.jsonl /private/new-suggestions \
  --binding /private/trusted-binding.json --training /private/labeled.jsonl
```

The [batch command](../../qualification/product_intelligence/batch.py) publishes
a complete private `suggestions.jsonl` followed by `manifest.json`. Check the
manifest's binding, model revision and SHA-256 digest before consuming records.
A failed run can leave an incomplete directory. Ignore it unless the manifest
exists and verifies. Existing destinations are never reused.

Each decision carries the original assignment separately from up to three
candidates, their real paths, training support, heuristic strength, evidence,
score, item identity, feature input hash, binding, mode and model revision.
Scores are ranking signals. They have no probability interpretation.

| Action | Meaning |
|---|---|
| `suggest` | Missing assignment with a leading candidate for consideration |
| `consistent` | The supplied and proposed labels share an ancestor-descendant path |
| `review` | Strong disagreement with all supplied paths, for human review |
| `keep_assigned` | Weaker disagreement, preserve the supplied label |
| `ambiguous` | Multiple plausible candidates without a clear winner |
| `abstain` | Insufficient evidence or too many close alternatives |

## Algorithms and limits

The [CPU implementation](../../src/search_platform/product_intelligence/product_model.py)
fits a deterministic source-specific model in memory. It uses binary term
frequency, smoothed inverse document frequency, title words and word pairs,
character trigrams, and explicit brand, model and material values. Classification
features exclude identifiers, assigned paths and source category attributes.
Only labels and reviewed aliases are read from the profile bundle. The model
recomputes product statistics from its training rows and rejects seen item IDs
during inference. The same training file and configuration can rebuild a model.

- `rules` checks supported category names and reviewed aliases near the title head.
  A shortened compound label such as `خودکار` for `خودکار و روان نویس` requires
  an explicit vocabulary mapping to the complete label and a unique local head.
- `cosine` compares the product vector with normalized class centroids.
- `linear` uses sparse, L2-regularized multiclass hinge updates. When an item has
  multiple supported labels the update favors its lowest scoring correct class
  over the highest scoring incorrect class.
- `combined` blends cosine and linear evidence and incorporates matching rules.
  A high rating requires both learned methods to agree, sufficient score and
  separation from the runner-up. The batch default is combined so disagreements
  can be sent for review.

The learned methods need at least four examples per class and a known title
word. A rare leaf cannot receive a learned vote. A strong full label or
reviewed alias keeps its original rule score for that leaf in combined mode.
Conflicting siblings can retreat
one level to a parent supported by its own label or alias. When a title leads
with a recognized Persian accessory term, a later product noun may describe
compatibility. The predictor suppresses standalone categories named by that
noun while allowing broader accessory departments. The rule checks the next
four tokens. If at least four training products with the same accessory noun
already belong to that category, the model respects the merchant's grouping.
Missing local terminology can cause abstention. Training and feature
budgets fail explicitly and stop the run.

## Reproduce the comparison

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.product_intelligence.suggestions \
  /private/fixture/sample.json /private/profiles /private/new-holdout \
  --pins docs/p5/evidence/category-profiles-20261211.json

PYTHONPATH=src:. .venv/bin/python -m qualification.product_intelligence.audit \
  /private/fixture/sample.json /private/profiles /private/new-holdout \
  /private/new-audit.json --pins docs/p5/evidence/category-profiles-20261211.json

PYTHONPATH=src:. .venv/bin/python -m pytest -q \
  tests/test_offline_preferences.py tests/test_offline_product_suggestions.py \
  tests/test_offline_product_batch.py
```

The [evaluation](../../qualification/product_intelligence/suggestions.py)
groups products by normalized title tokens before splitting. A fixed hash
assigns roughly one fifth of groups to the holdout. The held-out labels and
category-derived attributes are removed before prediction. Each product is
scored four ways. Detailed records and per-class counts stay private.
The [audit](../../qualification/product_intelligence/audit.py) checks the
record digest, paths, input hashes, class support, decision order and metrics.
It independently repeats the rules on the names-only bundle with titles alone.

Coverage is the fraction receiving a suggestion. Precision measures how often
the top suggestion matches any supplied label among those products. Top-one
accuracy counts abstentions and ambiguity as misses. Top-three recall counts
individual supplied labels recovered across all products. Macro F1 gives each
represented reference class equal weight and evaluates the single leading
prediction. Tree distance counts edges between the predicted and nearest
assigned path, via a virtual root when necessary.

The [verification record](evidence/product-intelligence-20261212.json) contains
the model versions, split hash, support buckets and measurements. The reference
is the supplier's assignment. It may contain errors. An independent catalog and
human review of disagreements are still needed before selecting a deployment
policy. The [Step 7 preferences](ATTRIBUTE_PREFERENCES.md) use the supplied
taxonomy exclusively.

## Results on the Digikala development split

The final run trained on 40,010 items and withheld 9,990 items with 9,997
supplied labels. The audit verified all 39,960 decision records. Title-only
inference on the independent names-only bundle produced the same actions
and candidate IDs as the rules mode for every item.

| Method | Coverage | Precision when suggested | Top-one accuracy | Top-three label recall | Macro F1 |
|---|---:|---:|---:|---:|---:|
| Rules | 24.60% | 82.95% | 20.41% | 20.40% | 0.318 |
| Cosine | 80.27% | 88.34% | 70.91% | 76.52% | 0.636 |
| Linear | 94.31% | 92.37% | 87.12% | 90.20% | 0.638 |
| Combined | 92.68% | 91.88% | 85.16% | 89.71% | 0.719 |

The linear method had the most correct first choices. The combined method
had the best macro F1 and marked 6,538 products high confidence. Of those,
6,380 matched a supplied label and 158 disagreed. Keep these suggestions
subject to review. Among the 117 products with fewer than four training
examples for their best-supported label, the combined method matched
42 of 92 suggestions. The earlier combined policy matched 13 of
82. Rules alone matched 42 of 48 suggestions in that group.

We used this same split while refining the accessory safeguard and the
coordinated-label rule. The first accessory rule excluded broad departments
that lacked a particular accessory word. The first prefix rule accepted 262
names-only shortcuts, of which 103 were correct. Requiring an explicit
mapping reduced the shortcut to 22 cases, all correct on this split.

For the 386 titles beginning with recognized accessory terms, the combined
method produced the following results. Incorrect counts measure disagreement
with the supplied label. These runs also include changes to rare-label and
compound-name handling. The final run still matched six fewer items than
the original comparison in this group.

| Accessory policy | Suggested | Correct | Incorrect |
|---|---:|---:|---:|
| Original comparison | 348 | 302 | 46 |
| Require an accessory term in the label | 232 | 160 | 72 |
| Suppress the product named after the accessory | 334 | 284 | 50 |
| Allow supported merchant groupings | 346 | 296 | 50 |

These are development results. Confirm the trade-offs on fresh data before
rollout. No customer label changes automatically.
