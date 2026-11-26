# Phase 2 public-catalog pilot

## Step 8 relevance comparison

Completed on 2026-11-25 using 655 actual Digikala listings drawn by a stable
hash from 14 title strata. The import used product IDs, Persian titles and
brands. The rubric also used source categories. The dataset card describes its
license as MIT. The run verified the pinned product CSV's SHA-256 and kept the
source file local. [Dataset card](https://huggingface.co/datasets/RadeAI/Digikala_comments_products) ·
[Pinned product file](https://huggingface.co/datasets/RadeAI/Digikala_comments_products/blob/89c3133b169c8d3793db8834f56f32fee33d9db0/digikala-products.csv)

The listings went through canonical HTTP mutations and the normal projection and
generation workers. The content audit reconciled all 655 active PostgreSQL and
OpenSearch documents with zero missing results. The frozen evaluation used 36
catalog-based Persian queries from 13 families, split evenly into development and
holdout by family. It included exact tablet IDs, mixed scripts, word boundaries,
related substitutes, conflicting filters and four queries with no relevant
product in the sample.

We froze the catalog rubric before capturing ranks. It used titles and source
categories, and the blind pool combined the top 20 ranks from each run with
catalog nominations. It produced 736 automated judgments and covered every top
10 result. All 108 captures succeeded, including 72 prepaid V2 ranked captures and
36 SQLite FTS5 reference queries. The two V2 runs shared a tenant, generation,
compiled artifact, policy and exact filters. Both used depth 200.

| Search setting | NDCG@10 | Holdout NDCG@10 | Judged recall@200 | Protected exact hits | Correct empty results |
|---|---:|---:|---:|---:|---:|
| V2 current default, any words | 0.967 | 0.995 | 1.000 | 2/2 | 2/4 |
| V2 candidate, all words where specified | 0.854 | 0.924 | 0.933 | 2/2 | 3/4 |
| SQLite FTS5 title BM25 reference | 0.920 | 0.967 | 0.969 | 2/2 | 2/4 |

Retain `any_words` as the default and keep `all_words` an explicit precision
control. The stricter configuration returned fewer irrelevant results on one
empty intent, but reduced judged recall and NDCG on the held-out queries. The
PlayStation charger, pen and shampoo families exposed missed wording and ordering
variants. The protected identity checks held in both configurations. This comparison
describes title and catalog facts in the sampled listings, with authored queries
and automated labels. [Machine evidence](evidence/public-pilot-20261125/step8-relevance.json)

The [import runner](../../qualification/relevance/import_public_catalog.py)
checks the pinned download and uses an owned, migrated sandbox. The
[capture runner](../../qualification/relevance/run_public_pilot.py)
replays the frozen [query rubric](../../qualification/relevance/public_queries.py),
releases contexts and records ranked runs, reviews and reports. Run these modules
with `PYTHONPATH=src:.` and use `--help` for the local inputs.

## Step 9 paid search load

The workload schedules searches independently of response time. It alternates
ordinary, all-word, phrase, final-prefix, fuzzy, spelling and protected requests.
Some ordinary and all-word searches request a brand facet. Eligible contexts are
released after each result, and release traffic is measured separately from search
latency. The benchmark checks exact protected hits, pinned explanations,
ordinary prices, unique billing operations and wallet reconciliation.

The local gate uses two 60-second windows at 50 offered searches per second.
Each window must deliver at least 49.5 successful searches per second within the
scheduled interval, with arrival-to-response p95 below 400 ms, p99 below 800 ms,
at most 0.1% errors, and zero correctness, billing or context-release violations.

The earlier ramps exposed saturation inside the API boundary. The isolated
database was scanning thousands of historical billed-search records for pending
expired reservations while holding the wallet lock. Migration 0098 adds a partial
index for pending records, and the paid owner path avoids a redundant tenant
lookup. A post-migration execution plan used the new index and completed in
0.083 ms. The refund, retry and cursor billing cases passed against the
migrated native database. The ordinary index build holds a write-blocking lock
on the billing table for the duration of the migration.

The final configuration uses native loopback PostgreSQL 17.9 and OpenSearch 3.8.0
with HTTPS, on a Ryzen 5 3500U with four physical cores and eight logical CPUs.
It uses four API workers with eight database connections per worker, uvloop and
httptools. The tuned engine uses a 1,536 MiB heap and four active processors.
The copied index UUID, mapping and 655 products were verified before testing.
The three per-query Query Insights collectors were disabled in this owned
engine. The distributed admission policy stayed at its original limits of
1,000 searches per second and 256 concurrent queries globally, and 100 searches
per second and 16 concurrent queries per tenant.
[OpenSearch Query Insights settings](https://docs.opensearch.org/latest/tuning-your-cluster/monitoring/query-insights/settings-api/)

The [load runner](../../qualification/relevance/load_public_pilot.py) accepts
one or two `--pilot` directories. With two, it alternates between independent
prepaid tenants, validates each expected active generation, and reconciles each
wallet. The wallets use mock top-ups and the normal search billing path. This
measures aggregate capacity across two copies of the same catalog. Antigravity
ran the timed campaigns through its local CLI. The runner uses an explicit
loopback deployment and writes aggregate statistics and individual search
timings to the supplied output directory.

The 50-QPS acceptance gate remained open on 2026-11-25. The two-wallet run
passed one 60-second window and saturated during the second warmup. A repeat
with one shared warmup saturated before its first 50-QPS window. The 48-journey
client cap rejected excess arrivals when latency accumulated. No OpenSearch
search rejections were recorded in the completed 50-QPS window.

| Scope | Offered QPS | Measured seconds | Successful searches | Completed in window per second | Arrival p95 | Arrival p99 |
|---|---:|---:|---:|---:|---:|---:|
| Single wallet, continuous ramp | 45 | 22 | 990/990 | 44.82 | 291 ms | 370 ms |
| Single wallet, short exploratory ramp | 50 | 15 | 750/750 | 48.67 | 392 ms | 510 ms |
| Two wallets, continuous ramp | 45 | 22 | 990/990 | 44.86 | 177 ms | 258 ms |
| Two wallets, first acceptance window | 50 | 60 | 3,000/3,000 | 49.68 | 338 ms | 536 ms |

The passing 50-QPS window released 757 contexts with zero correctness,
billing, or release violations. The first two-wallet campaign billed 376,898
rial across 10,734 successful searches, with an exact match for each wallet
and zero remaining reservations. The repeat reconciled 161,845 rial exactly.
The final database and engine audit confirmed identical compiled generation
policies and core mappings, 655 indexed listings per tenant, and zero
remaining search leases, indexed sessions, PIT contexts or pending bills.
These figures describe the 655-listing local test topology.

The selected regression suites passed 179 tests, including real OpenSearch
normalization and prepaid customer journeys with real PostgreSQL and
OpenSearch. Ruff and mypy passed. The final resource audit also passed after
the regression suites.

[Exploratory ramps](evidence/public-pilot-20261125/step9-exploratory-ramps.json) ·
[Timed windows, wallet reconciliation and final audit](evidence/public-pilot-20261125/step9-paid-load.json)

## 200,000-product paid-search benchmark

The larger catalog uses 200,000 distinct products from the same pinned
Digikala file. It preserves all 655 earlier listings, then selects the
remaining products by a deterministic hash of the source product ID.
One prepaid test tenant owns the entire catalog. The protected-identifier
checks, query classes, requested result size, and 50-QPS gate are the same
as in Step 9.

The [large-catalog loader](../../qualification/relevance/import_large_public_catalog.py)
imports and activates the 655 anchors through the normal customer workflow.
It adds the remaining listings with PostgreSQL COPY and OpenSearch bulk
indexing, using the application's catalog projection and document conversion.
It registers the 256 most frequent source brands and retains the earlier
brand references for the facet probes. The fixture has 425 registered brand
references covering 162,788 products. Load timing covers the public paid search
route and context releases. Fixture preparation is outside that timing.

The [catalog audit](../../qualification/relevance/audit_large_public_catalog.py)
checks each listing against its active canonical row, materialization,
index and visibility proofs, and live OpenSearch document. It runs before
the benchmark and again afterward to check that the catalog stayed intact
and that searches released their contexts and billing reservations.

Antigravity CLI 1.5.17 with Gemini 4 Hydrogen ran the open-loop benchmark
against native PostgreSQL 17.9 and OpenSearch 3.8.0 on the local Ryzen 5 3500U.
The API ran four workers. The catalog occupied one OpenSearch primary shard
with zero replicas. The workload hash matched the earlier single-wallet run.

| Offered QPS | Measured seconds | Successful searches | Completed in window per second | Arrival p95 | Arrival p99 |
|---|---:|---:|---:|---:|---:|
| 2 | 22 | 44/44 | 2.00 | 108 ms | 135 ms |
| 5 | 22 | 105/110 | 4.77 | 5,179 ms | 6,789 ms |
| 10 | 22 | 220/220 | 9.95 | 80 ms | 105 ms |
| 20 | 22 | 440/440 | 19.95 | 119 ms | 160 ms |
| 35 | 22 | 770/770 | 34.91 | 142 ms | 188 ms |
| 45 | 22 | 944/990 | 41.36 | 1,297 ms | 2,241 ms |

At 5 QPS, five requests returned `DURABILITY_UNAVAILABLE`. Later ramp stages
at 10, 20, and 35 QPS completed without errors. At 45 QPS, 44 arrivals hit
the client in-flight bound and two requests returned `SEARCH_CURSOR_LIMIT`.
The 50-QPS warmup stopped after 341 offered searches. Both timed 50-QPS
windows remained unreached.

The sustained follow-up passed both 60-second windows.

| Offered QPS | Successful searches | Completed in window per second | Arrival p95 | Arrival p99 | Contexts released |
|---|---:|---:|---:|---:|---:|
| 35 | 2,100/2,100 | 34.95 | 142 ms | 238 ms | 949 |
| 40 | 2,400/2,400 | 39.90 | 186 ms | 262 ms | 1,081 |

**40 QPS was the highest confirmed sustained rate.** Both sustained windows
recorded zero errors and zero correctness, billing, or context-release
violations. The wallet reconciled 157,032 rial in the ramp and 194,864 rial
in the sustained follow-up. Both post-run audits matched every product
and found zero pending bills, reservations, request leases, or open contexts.

[200,000-product benchmark evidence](evidence/large-public-catalog-20261125/serving.json)
