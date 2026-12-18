# P5 Step 3: versioned tenant category profiles

Category profiles now turn a pinned taxonomy and categorized product snapshot into
small, immutable lexical evidence artifacts. They support category-name-only cold
starts and richer product evidence through the same Step 2 resolver binding.
The [resolver](QUERY_CATEGORY_PREDICTION.md) and [ranking service](CATEGORY_RANKING.md) consume verified bundles.

The builder and codec are in [profiles.py](../../src/search_platform/category_intelligence/profiles.py).
[profile_store.py](../../src/search_platform/category_intelligence/profile_store.py)
publishes and loads private local bundles. The
[fixture command](../../qualification/relevance/build_category_profiles.py)
qualifies both modes against the owned catalog from Step 1.

## Inputs and provenance

`build_profiles(scope, taxonomy, products, corpus_revision=..., revision=...)`
returns `LoadedCategoryProfiles`, containing the actual artifact and a compatible
`CategorySnapshot` for the shared resolver interface.

The scope pins tenant, authorized sources and generation UUID/version/epoch. Every
`ProfileProduct` identifies its tenant, source, generation, item ID, original title,
explicitly assigned direct categories and textual attribute values. A foreign
product, foreign source, unknown category or duplicate item ID fails the build.
Empty category assignments remain unassigned and do not create category evidence.
The builder does not guess product categories or overwrite catalog assignments.

The taxonomy must match the build scope. Every category gets a profile, including
categories without products. Category labels remain the authoritative source
labels. `ReviewedCategoryAlias` adds optional tenant/source/category/taxonomy-bound
phrases with alias IDs and review revisions. The caller supplies reviewed records;
the builder does not discover or approve aliases. Stale/foreign aliases, duplicate
alias IDs and more than 16 aliases per category fail the build.

Product receipt hashes include tenant, source, generation, item identity, category
assignments and accepted feature content. A canonical corpus digest covers the
sorted product receipts and complete generation scope. Alias and recipe digests
provide independent provenance. There are no build timestamps in artifact content,
so reordering input products, aliases or database result batches does not change
the artifact or its binding.

## Lexical evidence recipe

New builds use `category-lexical-4` and artifact schema 1.3.
[Title evidence](../../src/search_platform/category_intelligence/title_evidence.py)
uses the first 12 normalized content words after removing known introductions,
the product's own leading brand and model, and numeric or code spans. It records
one-, two- and three-word phrases once per product per direct category. Each
posting counts documents and first and second positions. The difference gives
the later-position count. A flag records whether distinct titles began with
the phrase. Unigrams also record the preceding product head and category when
they occur later. Counts record associations and cannot prove an ingredient.

At least two titles in one branch must contain a word or start with a compound.
The recipe's minimum document count can increase that floor. Retained phrases
include weaker postings in other branches so ambiguity stays visible. Budgets
cover the phrase/category and head/context pairs. No query-time scan is needed.
The verified Digikala artifact contains 15,518 phrases and 54,226 postings.
It occupies 14,026,656 bytes. New builds retain the previous brand dictionary,
measurement counts and ordinary profiles for the same corpus.

Schema 1.2 with `category-lexical-3` preserves its original encoding. Its
`measured_terms` field counts products by direct category, normalized title term
and measurement unit. Each term/unit pair counts once per title. A title with
multiple measurements contributes to each unit present. This records co-occurrence
within the title, without assigning a particular measurement to a specific noun.
The same measurement parser runs on query features. Values remain in the original
titles and queries for lexical scoring. Only categorized titles contribute.
The existing product-token, category/term pair, update and minimum-document
budgets apply. The recipe fingerprint includes the measurement parser and aliases.

Schema 1.1 with `category-lexical-2` retains its original bytes and has no
measurement counts. Schemas 1.1 through 1.3 include
a sorted, deduplicated list of NFC-normalized structured `brand` values from all
products in its pinned scope, including products without categories. An unassigned
product can establish a brand name but supplies no category evidence. The exporter
uses the catalog's brand name when no brand attribute is supplied. Names are never
inferred from free text. The default budget is 100,000 distinct labels. Overflow
fails the build to avoid order-dependent omissions. Names-only builds have an empty
dictionary. The profile digest covers the new field.

Schema 1.0 artifacts with `category-lexical-1` retain their exact canonical encoding
and can be loaded without a dictionary. To activate [brand recognition](QUERY_CATEGORY_PREDICTION.md#tenant-brand-recognition),
rebuild and publish the catalog bundle, update its deployment binding and restart
the service with that manifest. Keep old manifests paired with their original files.

All four recipes keep authoritative category-name and reviewed-alias phrases
separate from statistical product terms. A profile stores:

- Category ID and full ancestor path.
- Label/alias phrases, analyzed tokens and explicit alias review provenance.
- Direct product support and support from its complete subtree.
- Bounded product terms with category and corpus document frequencies.
- Bounded representative product examples, assigned categories and scoped input
  receipt hashes. These are provenance/examples, not the full training corpus.

Each product contributes at most once to each ancestor/subtree and once per term,
even with repeated title words or overlapping direct category assignments. Global
term frequencies count each labeled product once. Unassigned products are counted
and fingerprinted but do not enter category/global term statistics.

Feature text comes from the title, then `brand`, `model`, `color`, `size` and
`material` text/labels. Other fields, including price, stock, sales, SKU and copies
of assigned category labels in source attributes, are excluded. Changing only
excluded attributes does not change the profile. No color or size is inferred
from free text.

The private feature tokenizer uses NFC, case folding, a small explicit Persian/
Arabic letter map, ZWNJ-to-space and Arabic mark removal. The ordinary term index excludes complete
whitespace spans containing numbers or identifier punctuation (`_-/.:\\`) before
word extraction, and removes a fixed commerce/grammar stop-word set. It performs
no stemming, automatic synonym generation or translation. It is versioned derived
feature analysis, not an OpenSearch analyzer implementation or a serving-query
rewrite. Original queries, titles and exact identifiers keep their spelling.
Empty analyzed phrases remain non-evidence; a future matcher must not treat them
as wildcard matches.

By default, terms need two supporting products. Selection is deterministic by
`category_df / (corpus_df + 1)`, then category support and lexical order. Comparison
uses exact rational arithmetic; retained statistics are integers, not relevance
probabilities. The recipe definition digest covers parameters, normalization,
stop words, fields, ranking and sampling rules. Loaders reject recipe-definition
drift instead of interpreting old files through different feature rules.

Examples use a stable hash of source/item identity, rather than input order.
Sparse categories retain their labels and support counts even when no product
term passes the minimum. The Python `evidence_kind` property is `names_only` when subtree support is
zero, otherwise `catalog`.

## Budgets and cold starts

Default recipe bounds are 128 terms and three examples per category, with at most
64 distinct feature tokens per product. The configurable upper bounds are 256
terms, eight examples and 128 product tokens.

Default offline build limits are 200,000 products, 200,000 distinct corpus terms,
two million category/term pairs and 50 million term updates. Exceeding a budget
fails the build; the builder does not prune different input prefixes depending on
arrival order. Limits are explicit offline resource guards, not capacity claims.
The Step 2 taxonomy bounds remain 20,000 categories and depth 32.

Passing an empty product iterable builds valid names-only profiles for every
category, with zero product support, terms and examples. Reviewed category aliases
can still be present. No classifier, neural encoder or per-tenant training job is
required to create or load either profile mode.

## Files and compatibility

`write_profile_bundle(new_directory, loaded_profiles)` creates a mode-0700 version
directory and mode-0600 files:

| File | Content |
|---|---|
| `profiles.json` | Canonical profile evidence and corpus/recipe provenance |
| `taxonomy.json` | The exact validated taxonomy snapshot |
| `manifest.json` | Scope, taxonomy/revision/recipe and actual profile file SHA-256 |

Publication is exclusive and uses atomic file links. Existing bundles are never
overwritten. The manifest is published last as the completion marker; interrupted
writes remain incomplete. Files are flushed and the directory is synced.

`load_profile_bundle(directory, expected_binding)` requires an independently
trusted binding. Serving must not accept a bundle's own self-declared version as
its expected binding. A wrong scope/version is rejected before profile content is
read. The loader bounds manifest/taxonomy/profile reads to 64 KiB/32 MiB/256 MiB,
checks exact file hashes and canonical encoding, then validates structure,
category membership/paths, labels, alias provenance, support counts and example
membership. Unknown recipes, malformed or partial files and mismatches fail with
`ProfileArtifactError`.

Artifacts are loaded and validated ahead of requests. Lookups are immutable
mappings. A future adapter can hold the loaded evidence while passing
`loaded.snapshot` to `CategoryResolverRunner`; profile versions are already part
of the input fingerprint and stale-output checks. File loading does not activate
predictions or select an active profile for a tenant.

## Reproduce the owned-fixture build

Use the source-preserving fixture from the [baseline guide](CATEGORY_BASELINE.md),
the same local database/engine settings and `TEST_ADMIN_URL`. Keep all hybrid
switches false. The command needs no running HTTP API or customer credentials.
Use a new private output path under an existing parent directory.

```bash
PYTHONPATH=src:. .venv/bin/python -m qualification.relevance.build_category_profiles \
  /private/p5-source-fixture /private/p5-profile-build \
  --database diag_phase2_source
```

The command verifies source/sample and engine ownership, repeats the full Step 1
indexed evidence and taxonomy audit, then exports current canonical/materialized/
indexed/visibility proofs in a read-only repeatable-read transaction. Reads are
bounded to 500 selected IDs and the owned placement bucket. Exported titles,
identifiers, direct categories and attributes must still match the frozen sample.
All selected products must have current proofs; missing or changed evidence fails.

It writes and reloads `catalog/` and `names-only/` bundles with independently pinned
bindings, then records `summary.json`. The database and index receive no mutations.

## Verification and remaining work

The [verification summary](evidence/category-profiles-20261211.json) records the
focused tests, static checks, artifact identities and real-fixture counts.

The 50,000-product fixture produced 742 catalog-backed profiles, 23,046 retained
terms and 2,069 examples. All products were labeled and every category had subtree
product evidence. The names-only build produced 742 profiles with zero product
terms or examples. Both bundles passed persistence, integrity and binding checks.
These are evidence-coverage results, not query-prediction accuracy measurements.

One initial unbounded export was interrupted after exposing an inefficient query
plan. The completed run uses bounded placement-scoped reads. The test suite also
covers sparse/unassigned data, overlapping labels, reviewed aliases, input-order
determinism, ignored commercial attributes, private scoped receipts, resource
limits, corruption, stale/foreign bindings, partial writes and resolver-interface
compatibility.

[Step 4](QUERY_CATEGORY_PREDICTION.md) implements the first shared Persian
query-category predictor over these profiles. Optional tenant models continue to
use the same resolver contract.
[Step 5](CATEGORY_RANKING.md) adds optional serving boosts. Calibration, human
relevance judgments, multiple-catalog quality and sustained capacity qualification
remain subsequent work.
