# P5 Step 1: source-backed category baseline

The first category-intelligence milestone preserves supplied catalog evidence and
captures ordinary lexical search before query prediction is introduced.

## Data contract

The pinned Digikala CSV is the same public source used by the earlier lexical
pilot. Selection remains deterministic, including the existing relevance anchors.
`--products 50000` makes the previous preview size explicit; the historical
200,000-product default remains available.

The optional `--preserve-catalog` importer maps `sub_category` → `Category1` →
`Category2` to a source taxonomy. Empty levels are omitted. Each category ID hashes
its complete source-field/label ancestry, so identical labels under different
parents remain separate nodes. Products receive references to every distinct
supplied leaf path. These references use the normal taxonomy/category APIs;
projection and index conversion use the existing application implementation.

Source department/category labels and valid supplied brand names also become typed
attributes. Repeated source values are deduplicated; multiple values of one field
use a categorical attribute. The source supplies no structured color or size
fields, and the importer does not infer them from product titles. Synthetic title
sampling groups are excluded from the indexed source attributes.

This evidence recipe covers category and brand columns. The CSV's price, seller
and rating columns are outside the recipe; commercial offers need explicit
currency and validity evidence, and ratings belong to later ranking evaluation.

Repeated IDs are joined by the exact NFC/trimmed title retained in the frozen
sample. Alternative titles for the same ID are recorded as source conflicts, and
their category assignments are excluded from that selected product's evidence.
The paired sample keeps the original title and identifier rather than changing
benchmark membership to hide source defects.

The anchor products pass through authenticated ingestion and durable workers.
Additional products use the existing administrative bulk fixture extension with
normal assembly/conversion. This is a serving/relevance fixture; it does not
measure normal ingestion or rebuild throughput.

## Prepare a pair

Use two fresh, isolated, migrated databases and their corresponding local APIs.
The existing fixture builder requires explicitly named `diag_phase2_*` databases,
loopback database/engine/API origins, and PostgreSQL workers with Kafka disabled.
Keep `TEST_ADMIN_URL`, `TEST_WORKER_URL` and `DATABASE_URL` pointed at the same
owned database for each invocation. API and capture processes must share the
correct signing key and engine settings. Local email delivery and payments use
the existing mock settings.

Set `SEARCH_INDEXED_ENABLED=true` and keep all five `SEARCH_HYBRID_*` enable
switches false. No encoder or hybrid worker is needed. Use private directories
with mode 0700 and new output paths. Commands run from the repository root with
`PYTHONPATH=src:.` and the existing development environment.

First import and capture the title/brand control:

```bash
.venv/bin/python -m qualification.relevance.import_large_public_catalog \
  /private/digikala-products.csv /private/p5-titles-fixture \
  --api http://127.0.0.1:PORT --database diag_phase2_titles --products 50000

.venv/bin/python -m qualification.relevance.category_baseline \
  /private/p5-titles-fixture /private/digikala-products.csv /private/p5-titles-capture \
  --api http://127.0.0.1:PORT --database diag_phase2_titles
```

Switch the environment to the second database/API, then import and capture the
same selection with its source evidence:

```bash
.venv/bin/python -m qualification.relevance.import_large_public_catalog \
  /private/digikala-products.csv /private/p5-source-fixture \
  --api http://127.0.0.1:PORT --database diag_phase2_source \
  --products 50000 --preserve-catalog

.venv/bin/python -m qualification.relevance.category_baseline \
  /private/p5-source-fixture /private/digikala-products.csv /private/p5-source-capture \
  --api http://127.0.0.1:PORT --database diag_phase2_source \
  --compare /private/p5-titles-capture
```

An existing owned 50,000-product title-only preview can supply the control if its
sample hash, active generation, engine ownership and complete evidence audit pass.
Neither importer nor capture enables a category predictor or changes search
ranking configuration.

## What the capture verifies

The capture checks the source/sample fingerprints and fixture ownership, then
compares every selected product's title, identifiers, direct categories and typed
attributes across canonical metadata, current materialization and actual indexed
documents. It checks ancestor IDs, searchable index count and the materialization
content hash. Missing, foreign, stale or dropped evidence fails the audit.

The frozen Persian queries cover category terms, synonyms, colloquial text,
attributes, mixed scripts, ambiguity, noise and an explicit SKU. Families stay in
one development/test split. Each request uses default text matching with no
query aliases added by this tooling. Exact SKU constraints are explicit.

Captures pin the generation and lexical configuration across all queries and
pages. Up to 200 ranks are collected per query with truthful exhaustion state;
contexts are released. Request failures remain failed records and cause the
command to fail after preserving its capture. The live public hybrid endpoint
must return 404.

Outputs are private `dataset.json`, `run.json`, `traces.json` and `manifest.json`.
The dataset/run use the existing relevance exchange contracts. The manifest
records source/sample/query/code fingerprints, actual category/attribute coverage,
source defects, configuration and generation. `pair.json` compares ranks only
when source products, queries and lexical configuration agree and both captures
have no failed searches.

All query outcomes and relevance judgments remain **unreviewed**. Category
coverage and unchanged lexical ranks establish a usable control; they do not
establish relevance improvement, category-prediction accuracy or capacity.

## Follow-on architecture

The [shared resolver contract](CATEGORY_RESOLVER.md) defines a `CategoryResolver` interface with tenant
category profiles, candidate paths, confidence kind, ambiguity/abstention and
versioned artifacts. The interface will admit baseline, model and combined
implementations. Optional tenant-specific product/query models follow data-quality
and held-out relevance evaluation, with bounded inference, fallback, activation
and rollback. This step introduces no model runtime or training dependency.

## Verification

The [machine summary](evidence/category-baseline-20261211.json) records the source,
query, sample and code fingerprints and hashes of the private captures.

The local PostgreSQL 17.9/OpenSearch 3.8.0 run used the same deterministic 50,000
products and lexical configuration for the title-only control and source-backed
fixture. The complete audit verified these counts in each layer:

| Layer | Control products with categories / attributes | Source-backed products with categories / attributes |
|---|---:|---:|
| Canonical | 0 / 0 | 50,000 / 50,000 |
| Materialized | 0 / 0 | 50,000 / 50,000 |
| Indexed | 0 / 0 | 50,000 / 50,000 |

All 742 canonical category nodes matched source names, parent links and reference
incarnations. Source `Category2` was present on 40,462 selected products; 39
products had two supplied paths and one selected ID had an alternative source
title. Structured color and size coverage were both zero.

All 21 queries succeeded for both fixtures, with identical ranked IDs through the
captured depth of 200 or truthful exhaustion. Generation/configuration pinning,
explicit SKU constraints, context release and disabled public hybrid search were
checked. Relevance outcomes remain unreviewed.

One intermediate import was stopped after exposing excess reference fanout.
The final setup settles reference creation before attaching products. The complete
bulk load then exceeded the existing five-second final refresh deadline. That
failure was retained; `--resume` passed with the same timeout, matching all 50,000
canonical/materialized/index/visibility counts before the complete evidence audit
and paired capture. This recovery is not a cold-refresh capacity qualification.
The temporary verification API was stopped; private captures and owned fixture
data were retained locally.

Focused verification: **106 passed** across the category-baseline, diagnostic
fixture-builder and existing relevance collection/evaluation/review suites. Ruff
lint/format checks passed for all seven affected Python files, and
`git diff --check` passed. No category predictor or model was activated.
