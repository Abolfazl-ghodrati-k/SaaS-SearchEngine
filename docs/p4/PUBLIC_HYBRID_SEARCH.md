# P4 Step 5 — public hybrid search

`POST /v2/search/hybrid` returns one ranked page of canonically verified
search results. The endpoint accepts `q`, `size` (1–100, default 20), typed
`filters`, `protected_identifiers`, `currency` and `amount_scale`.
It uses the active managed catalog profile and its compiled filter contract.

The response contains `generation_id`, `result_scope: "bounded_candidates"`,
`ranking` and `items`. Each item has `item_id` and `title`. The ranking is
`hybrid` when semantic candidates contribute to fusion and `lexical` when
serving verified lexical results, including during an encoder outage or while
a generation's embedding binding is paused. The result count can be smaller
than the requested size because candidates are bounded and individually verified.

The request rejects cursors, facets, custom sorting, grouping and contextual text
modes. Clients that need exact totals, pagination or contextual facets use
`POST /v1/search` or `POST /v2/search`. Those routes keep their own response
and continuation contracts.

## Enablement

Apply migration **0107** before running the new API. For an isolated pilot,
configure the serving process with a trusted encoder URL and set all four
switches to true.

```dotenv
SEARCH_HYBRID_ENABLED=true
SEARCH_HYBRID_VECTOR_ENABLED=true
SEARCH_HYBRID_QUERY_ENABLED=true
SEARCH_HYBRID_PUBLIC_ENABLED=true
# SEARCH_HYBRID_EMBEDDING_URL=http://private-encoder:8080/v1/embeddings
```

The Compose API service forwards these switches and the query runtime limits.
The [query runtime guide](QUERY_RUNTIME.md) lists the setting defaults. An
enabled embedding binding and populated vector resource are required for
semantic ranking. To disable the public route, set
`SEARCH_HYBRID_PUBLIC_ENABLED=false` and restart the API. The default is off
and the route returns 404 before billing. To pause semantic work for one
generation while leaving its bounded lexical results available, use
[the generation pause command](ASYNCHRONOUS_EMBEDDINGS.md).

## Billing, retries and admission

The endpoint accepts the existing bearer credentials and API keys with
`search:read`. Customer requests use the established prepaid search tariff
and require an `Idempotency-Key`. Quote with
`POST /v1/billing/quote` and `route: "POST /v2/search/hybrid"`. Pricing uses
the requested size, words and filters. A successful lexical fallback is
one search at the same price. Failed execution uses the existing refund
path. An identical paid retry replays the settled response and its generation
ID from billing storage, without a second retrieval or debit. The endpoint
does not create cursor records.

New executions acquire the same global and tenant database budget as other
public searches. The lease spans retrieval and final proof while returning
the pooled connection between transactions. Per-process query limits also
apply. The serving API uses its application role for the final read, with
column grants scoped by forced row level security to the authenticated tenant.
It reads vector ownership, embedding work fingerprints and canonical proofs
from one final PostgreSQL snapshot. The application cannot access the embedding
cache, read embedding input text or change vector and job state.

## Persian relevance benchmark preparation

The Step 6 synthetic smoke test found unchanged judged ranking scores and
three false positive result lists on queries with no relevant products.
The redacted report is at
`~/Documents/Docs/search engine/reports/p4-06-antigravity-relevance-qa-20261210.md`.

- `SEARCH_HYBRID_SEMANTIC_MIN_SCORE` filters ANN candidates before verification and
  fusion. Zero leaves the score floor inactive. Tune any positive floor on
  human-labeled development queries from the pinned model and engine. The
  threshold applies to raw OpenSearch scores. A semantic result above the floor
  can still be returned when lexical search is empty.
- `SEARCH_HYBRID_EXACT_SKU_PREFIXES` defaults to an empty JSON array. Configure
  only catalog SKU namespaces, for example `["PEN-R-"]`. A whole uppercase code
  such as `PEN-R-999` uses exact lookup when the active profile has an exact
  keyword `sku` field backed by `identifiers`. The lookup trims surrounding
  whitespace, preserves the code and skips semantic work. An unknown SKU returns an empty
  page. Ordinary Persian text containing the code stays eligible for hybrid
  retrieval. Explicit protected identifiers take precedence.

Create a separate run template for each real HTTP capture.

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.evaluation template \
  persian-benchmark.json --result-scope bounded_candidates --depth 100 \
  --output lexical.run.json
```

Send `size: 100`, preserve returned order and leave `exhausted: false`. Use the
same reviewed queries, catalog generation, SKU prefixes and result depth for
lexical (weight 0), current hybrid (normal weight, floor 0) and hybrid with the
calibrated floor. Capture [private candidate diagnostics](QUERY_RUNTIME.md#operator-integration-example)
to distinguish ANN misses, floor removals, canonical proof removals and fusion
rank changes. Freeze all choices before evaluating the held-out set.

Keep the 1 L vs 200 ml and the red variant vs blue offer cases as separate
correctness checks. Quantity normalization and offer-level variant modeling
still need work. Representative human-reviewed relevance and sustained
capacity remain open.

An interactive Digikala pilot exposed noisy ANN output on `یخچال` when the
catalog had no refrigerators. For a conservative rollout candidate,
`SEARCH_HYBRID_REQUIRE_LEXICAL_MATCH=true` skips the encoder and ANN when lexical
retrieval is empty. A lexical candidate must also survive canonical verification
before semantic candidates can contribute. This policy gives up results found
only by embeddings on queries with no lexical support.
`SEARCH_HYBRID_LEXICAL_MIN_TERMS=2` tightens the lexical branch for multi-term
queries. Both settings are opt-in. The local demo uses smaller candidate lists
and visible Persian aliases such as `کتونی` → `کفش` for exploration.

The benchmark preparation changes passed **416 tests** in isolated Compose on
PostgreSQL 17.9 and OpenSearch 3.8.0, including native Persian normalization,
exact identifier behavior, billing and the dependency resource audit. The
evaluator generated a bounded template for all 60 queries in the 655-product
draft. Threshold calibration and representative scoring still require
human-reviewed queries.

## Digikala pilot results

Independent QA on 2026-12-11 indexed and embedded all **655 products** and
executed **282 benchmark requests** across the three modes with zero errors.
Configured `DKP-` and explicit protected identifiers bypassed the encoder and
ANN. The summed response costs matched the billing ledger. The frozen 94-query
capture and instructions for the 4,184-pair blind review pack are referenced in
`~/Documents/Docs/search engine/reports/p4-06-antigravity-digikala-final-qa-20261210.md`.

All ranking judgments are automated drafts. The evaluator's approved-catalog
guard rejected release scoring. These descriptive results use the same frozen
query and product snapshot.

| Mode | Overall nDCG@10 | Held-out nDCG@10 | Correct empty results, all queries of that type | Request p95 |
|---|---:|---:|---:|---:|
| Lexical | 0.8438 | 0.8970 | 5/12 | 221 ms |
| Hybrid, no score floor | 0.8769 | 0.9183 | 3/12 | 401 ms |
| Hybrid, provisional floor 0.93 | 0.8985 | 0.9120 | 5/12 | 311 ms |

The provisional floor recovered two empty results while dropping useful
semantic candidates. For example, it removed the backpack match for
`کیف مسافرتی و کوهنوردی` at a score near 0.92. Both hybrid modes reached
24/24 exact hits within ten ranks, compared with 22/24 for lexical. Both
also had one additional judged top-rank violation on a MacBook query.
Keep 0.93 as an experimental setting. The next qualification step is to
review the blind pools and agree on relevance and correctness thresholds.
Sustained load testing was deferred and the public switch defaults to off.

QA also observed two optional metadata witness timeouts misreported as stale
during an earlier run. The private SDK now separates timeout, unavailability
and stale ownership evidence in its status while preserving canonical
verification of the lexical fallback. The focused query and serving suite
passed all 58 tests on PostgreSQL 17.9, including a real statement timeout
inside the serving witness savepoint.

## Verification

The hybrid and customer account modules passed **205 tests** across two
isolated Compose runs on PostgreSQL 17.9 and OpenSearch 3.8.0. The dependency
resource audit, Ruff, MyPy and Compose validation passed. The new tests cover
the disabled route, the HTTP response and application-role proof with
synthetic candidates, generation pause, a competing lease from a separate
connection pool, metadata permissions, prepaid settlement and replay, refund
and cursor rejection. The existing account journey exercised indexing workers
and billed cursor continuation on native OpenSearch.

Antigravity independently passed all **205 tests with zero skips** in the
isolated Compose runner on PostgreSQL 17.9 and OpenSearch 3.8.0. It verified the
0106–0107 migration round trip and scoped metadata grants. The live HTTP checks
used two API processes and a CPU multilingual-e5-small encoder. They passed
native retrieval, lexical fallback, source and item fences, exact-byte paid
replay, refunds, legacy cursors and both shared and per-process admission.
The redacted report is at
`~/Documents/Docs/search engine/reports/p4-05-antigravity-qa-20261210.md`.

The report identified a container packaging defect. The Docker context included
host Python cache directories whose permissions prevented the container's
`app` user from reading them. The build now excludes Python cache directories
and compiled bytecode after the source include rules. The rebuilt image
omitted the host caches and passed Ruff 0.16.7 formatting and lint plus MyPy
as the `app` user.

Representative relevance and sustained capacity remain release qualification
work. The public hybrid switch defaults to off.
