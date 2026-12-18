# P5 Step 2: shared category resolver contract

This private Python interface defines query-category predictions and their safety
boundary. Baseline rules, a tenant model and a combined implementation use the
same `CategoryResolver` protocol. Profile construction and prediction algorithms
are subsequent milestones. No search endpoint imports this module yet.

The implementation is in [contracts.py](../../src/search_platform/category_intelligence/contracts.py)
and [resolver.py](../../src/search_platform/category_intelligence/resolver.py).

## Pinned inputs and artifacts

All exchange models are strict, frozen and reject extra fields. Collections use
tuples, strings require valid Unicode, and taxonomy lookup maps are read-only.

- `CatalogScope`: authenticated tenant, sorted unique authorized source IDs and
  the serving generation's UUID, version and epoch.
- `TaxonomySnapshot`: tenant/source scope, declared revision and up to 20,000
  category nodes. Each node includes its category/source/taxonomy IDs, incarnation,
  head revision, label and parent ID. Parents must exist in the same source and
  taxonomy; cycles, duplicate IDs and paths deeper than 32 nodes are rejected.
- `CategoryProfileManifest`: serving scope, taxonomy fingerprint, profile revision,
  recipe version and profile artifact SHA-256. The
  [profile builder/loader](CATEGORY_PROFILES.md) now builds and verifies the content
  behind this header.
- `CategoryBinding`: the exact serving scope and taxonomy/profile fingerprints
  requested by the caller. Missing versions are represented by `null`, permitting
  an explicit unconfigured/disabled result without invented artifact hashes.
- `CategorySnapshot`: a compatible taxonomy and profile manifest, validated once
  ahead of requests. Taxonomy fingerprints ignore node order and generation UUID,
  but include tenant/source identity, revisions, names, incarnations and ancestry.
  Profile fingerprints also pin the generation and recipe/content identity.

These are server-owned inputs. Constructing a `Claims` object does not authenticate
an HTTP request. A future serving adapter must obtain verified claims and scope
pins through the existing authenticated search preparation, then perform the
normal final authority/visibility checks before using any ranking hint.

`CategoryQuery` contains the original text, accepted protected-identifier intent
and explicit category IDs. `ResolverInput` provides NFC/trimmed text separately
and fingerprints the entire original query and binding. It does not fold Arabic
letters, digits, punctuation or identifiers, rewrite the serving query, or carry
instructions to change retrieval filters.

## Prediction contract

A resolver implements:

```python
@property
def manifest(self) -> ResolverManifest: ...

async def resolve(
    self, request: ResolverInput, snapshot: CategorySnapshot
) -> CategoryPrediction: ...
```

`CategoryPrediction` includes the input fingerprint, complete binding, resolver
identity, status, reason and up to three ordered candidates. V1.1 can instead
return one `family` with a label and 2–16 supported member paths for a coherent
product type spanning taxonomy branches. V1.2 represents two or three distinct
meanings that each qualified for ranking. It requires `predicted` and orders
candidates by evidence. Ambiguous V1.0 outcomes retain lexical ranking.

| Status | Meaning |
|---|---|
| `predicted` | Supported candidates or one coherent V1.1 family; reason `matched` |
| `ambiguous` | At least two supported candidates; reason `multiple_categories` |
| `abstained` | No candidates; a semantic or operational reason explains why |

Each candidate provides its category ID, complete root-to-category path of IDs,
confidence and bounded evidence codes. Labels remain authoritative in the pinned
taxonomy. Candidate IDs must be unique, and every path must exactly match that
taxonomy. Parent candidates are allowed. Reasons are typed codes such as
`category_label`, `reviewed_alias`, `keyword`, `category_profile`, `model` and
`parent_fallback`; arbitrary exception/model prose is excluded.

Family members receive the same path, scope and calibration validation as single
candidates. They do not consume the three competing-meaning candidate slots.
An absent family field preserves the existing V1.0 wire format.

For example, one heuristic candidate has this shape:

```json
{
  "category_id": "sneakers",
  "path": ["shoes", "sneakers"],
  "confidence": {"kind": "heuristic", "strength": "high"},
  "reasons": ["category_label"]
}
```

Heuristic confidence is ordinal (`low`, `medium`, `high`) and has no probability.
Calibrated confidence requires a finite probability between zero and one and the
exact calibration artifact version pinned by the resolver identity. A prediction
cannot mix confidence kinds. The version check establishes provenance; it does
not prove calibration quality. Held-out calibration/precision evaluation and any
ranking thresholds belong to later milestones. Candidate order is supplied by the
adapter; this interface performs no score fusion or automatic boost/filter action.

The adapter echoes its pinned identity and input/binding. The runner revalidates
its output even if an adapter bypassed model validation internally. Foreign or
unknown categories, stale inputs, wrong paths, changed provenance, malformed
outcomes and unmatched calibration metadata produce an empty `invalid_result`.
The adapter may return semantic abstention; the runner owns operational reasons.

## Optional tenant models

`ResolverIdentity` identifies the resolver revision and kind (`baseline`, `model`,
`combined`). Model and combined implementations also identify an immutable model
ID/revision/package SHA-256. Resolver revisions must identify immutable rules/code
deployments. An optional calibration version is part of the identity.

`ResolverManifest` binds a model to its tenant and taxonomy fingerprint, with an
optional exact profile fingerprint for models dependent on a particular profile
artifact. A foreign model is never invoked; taxonomy/profile mismatches abstain.
The same taxonomy-compatible model can be rebound to a new serving generation
without making an index rebuild itself a model-training requirement. Models that
pin profile identity require an explicitly compatible binding.

Tenant bindings are lightweight compatibility metadata. Multiple tenants may
reference the same model package and share its inference backend; a binding does
not require separate training or a separate model process for every customer.

A shared baseline has no tenant-model binding. Each call receives only its pinned
tenant context. A future trusted registry selects the tenant's model or shared
baseline; clients do not select arbitrary models. No registry, model download,
training, activation or model-serving deployment is introduced by this step.

## Guarded execution and fallback

`CategoryResolverRunner.resolve(verified_claims, query, binding, loaded_snapshot)`
returns `CategoryResolution`, which adds a bounded attempt trail to the prediction.
A tenant mismatch in the caller's binding raises `CategoryScopeError`, including
when inference is disabled. Optional failures do not mask authority errors.

Protected identifier intent, explicit category selection and empty normalized text
skip all adapters. An unconfigured runner abstains as `disabled`. Missing artifacts,
stale snapshots and an empty taxonomy also produce explicit no-op results.

One optional fallback must be a distinct baseline. Model outage, timeout, invalid
output or incompatibility can use it. Semantic ambiguity and insufficient evidence
remain ambiguity/abstention, rather than trying another resolver for a stronger
answer. The returned resolver identity belongs to the accepted answer; the attempt
trail records the primary failure separately. Exception text is not returned.

Default `ResolverLimits` are provisional internal budgets: 50 ms total, 35 ms for
an optional primary when a fallback is configured, and eight live adapter tasks
per runner. A primary without fallback receives the total budget. Fallback uses
only the remaining total budget. Admission has no waiting queue; saturation
abstains as `busy`. These are not measured serving SLOs or global multi-process
limits, and no deployment settings are enabled by this interface.

Use one runner per event loop and share it across requests to share its admission
limit. Timeouts stop waiting and request cancellation. An adapter task that ignores
cancellation retains its slot until completion, and its late result is discarded.
Caller cancellation propagates without starting fallback. `aclose()` cancels work
and waits at most the configured total budget; `False` means work still remains.
Completion callbacks consume late exceptions without returning private details.

Adapters must keep blocking CPU work off the API event loop. They and their backend
must independently bound execution slots, queues, memory and work that continues
after an HTTP/client cancellation. This runner cannot preempt blocking Python or
attest that remote inference stopped. Those controls and capacity tests are part
of model-serving integration.

## Integration boundary and next milestone

[Step 5](CATEGORY_RANKING.md) turns supported predictions into optional bounded
ranking signals while preserving existing filters, exact identifier behavior, billing,
pagination and generation/authority proofs. A category prediction has no hard
filter or supplied-category write-back instruction.

[Step 3](CATEGORY_PROFILES.md) builds versioned tenant category profiles from the
verified taxonomy and products, including category-name cold starts.
[Step 4](QUERY_CATEGORY_PREDICTION.md) implements the shared private Persian query
predictor. Optional V2 ranking integration is available in Step 5; relevance/load
evaluation remains open.

## Verification

The resolver's synthetic tests cover baseline/model/combined interchange,
immutable JSON exchange, taxonomy/source graph validation, version invalidation,
Unicode/identifier preservation, unknown/foreign paths, calibrated confidence,
missing artifacts, semantic uncertainty, model compatibility, manifest changes,
redacted exceptions, shared deadlines, saturation, cancellation-resistant work,
caller cancellation and bounded shutdown.

No database, search engine, encoder or external model is needed for these contract
checks. The focused run also includes the existing category baseline, diagnostic
fixture, relevance exchange and Persian-normalization suites. Exact counts and
static-check results are recorded in the
[verification summary](evidence/category-resolver-20261211.json).
