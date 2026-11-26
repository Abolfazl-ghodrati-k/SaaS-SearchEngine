# Phase 2, Step 2: Persian normalization

Recorded: 2026-11-16. The owner assigned development of Step 2 after the relevance
evaluation foundation. The existing search engine already implements most of the
requested equivalences. This delivery consolidates those rules and adds compatibility,
identity-boundary and real-engine regression coverage. It does not claim a measured
relevance improvement from a refactor.

## Implementation decision

Use the existing immutable analyzer `1.1` / `catalog_text_v2`. Keep its behavior and
the older `1.0` / `catalog_text_v1` unchanged. Introducing another analyzer version
for identical semantics would create unnecessary index rebuild and migration work.

The shared policy is `src/search_platform/search/normalization.py`. Fixed index
construction, compiled index construction and lexical registry compilation now
use it. Request preprocessing in legacy lexical, indexed lexical and compiled
profile search uses one shared function; contextual search delegates to the profile
compiler. Request behavior remains NFC Unicode composition followed by edge trimming.

Actual letter/digit/half-space folding happens inside analyzed text fields at both
index and query time. Canonical catalog content, returned titles, identity fields,
projection hashes and exact keyword filters are preserved. There is no schema
migration, analyzer activation, replacement generation or deployment in this step.

## Text contract and exact-value boundary

| Input family | Existing analyzer 1.1 behavior under test |
|---|---|
| Arabic/Persian kaf | `كالا` and `کالا` share analyzed tokens. |
| Arabic/Persian yeh | `گوشي` and `گوشی` share analyzed tokens. |
| Decimal digit scripts | `123`, `۱۲۳` and `١٢٣` share analyzed tokens. Numeric value and leading zeros are not converted to integers. |
| Half-space and ordinary spacing | `می‌رود` and `می رود` share analyzed tokens; repeated whitespace is a token boundary. |
| Latin case | Analyzed `USB` and `usb` share tokens. |
| Exact keyword values | Letter/digit script, punctuation, case and leading zeros remain distinct; no analyzed-text folding is applied to a keyword field or an explicit filter value. |

This is not a universal language normalizer. Tokenization, lowercasing and the existing
Arabic/Persian token filters are additional stages beyond request preprocessing.
The engine may emit Arabic code points as its canonical token representation; that
does not rewrite the customer's displayed Persian title.

Exact search queries retain the historical NFC-and-trim behavior. An explicit keyword
filter uses its original supplied value. Consequently, byte-exact queries for IDs with
decomposed Unicode or significant outer spaces need the Step 3 identifier contract;
this step does not silently change established exact-query semantics.

## Compatibility and verification

Before consolidation, a separate inspection captured fixed mappings for 1.0/1.1,
title-only and exact-ID registries for both compilers, a rich registry including
description and nested text for 1.1, and query bodies/fingerprints. Those synthetic
snapshots are retained in `tests/fixtures/p2_normalization_compatibility.json`.
The new suite compares canonical bytes and hashes against that capture, including
the old compiler's rejection of unsupported rich profiles.

The test suite also verifies fresh policy instances, rejection of unknown versions,
idempotent request preprocessing, unchanged exact terms/filters, original catalog
content/hash evidence, and actual compiled queries against root and nested text.
The live fixture creates only a uniquely named, ownership-marked temporary index
on a loopback engine and verifies its ownership before cleanup.

Final verification passed **130 tests with no skips**: 64 normalization checks,
including 28 against OpenSearch 3.8.0, plus 66 evaluator regression checks. Lint,
formatting and strict type checks passed for the affected code. This is bounded
normalization verification, not full API/database or production qualification.

The first live run retained four failures: three proposed raw NFC equivalences
are not supported by the existing engine, and one test incorrectly assumed an
exact keyword clause excludes other matching text clauses. The final suite makes
those boundaries explicit and separately verifies title-ingress NFC composition,
exact keyword filtering and the known rich-text matching gap. The original
failures remain alongside the [final evidence](evidence/normalization-20261116/verification.json),
[token observations](evidence/normalization-20261116/engine-token-observations.json),
[initial failures](evidence/normalization-20261116/initial-live-failures.xml) and
[cleanup proof](evidence/normalization-20261116/cleanup.json).

One temporary 1-CPU/1-GiB engine did not become ready within the 90-second startup
bound and was removed. The successful run used an existing authenticated local
development engine, creating and removing only task-owned test indexes. Existing
application indexes and engine settings were not changed.

Run local compatibility and identity-boundary tests without external services:

```bash
env -u TEST_ADMIN_URL -u PERSIAN_NORMALIZATION_OPENSEARCH_URL \
  .venv/bin/pytest tests/test_persian_normalization.py -q
```

For live verification, separately configure `PERSIAN_NORMALIZATION_OPENSEARCH_URL`,
`OPENSEARCH_USERNAME` (default `admin`), `OPENSEARCH_PASSWORD`, and optionally
`PERSIAN_NORMALIZATION_VERIFY_CERTS` (default `true`) for an approved local test
engine. The fixture accepts a loopback origin without embedded credentials. It
does not start an engine or modify existing indexes/settings. An absent URL skips
the live cases; an enabled but unavailable/misconfigured engine fails them.

```bash
env -u TEST_ADMIN_URL .venv/bin/pytest \
  tests/test_persian_normalization.py tests/test_relevance_evaluation.py -q
```

## Boundaries requiring investigation

- Removing a half-space boundary and joining words is a different operation from
  replacing a half-space with an ordinary space. `میرود` and `می رود` are not assumed
  equivalent. Compound joining needs a reviewed Persian vocabulary and contrast pairs.
- Existing Arabic/Persian filters can fold more than just kaf/yeh and remove some
  diacritics. Product/brand-name distinctions require human-reviewed relevance cases
  before changing those inherited rules.
- Query-side NFC does not prove catalog-side canonical equivalence for every script.
  The live engine confirmed `café` and `cafe\u0301` have different raw tokens. Titles
  already receive NFC at canonical ingestion; descriptions and text attributes do
  not. A decomposed value in those rich fields can therefore miss an NFC query.
  That existing asymmetry needs a deliberate data/index compatibility decision.
  Presentation and compatibility forms also need reviewed cases; broad NFKC or ICU
  normalization is not enabled speculatively.
- An analyzed text match does not establish exact model/SKU identity or correct ranking.
  Strong exact-intent routing/ranking remains Step 3; this step protects the existing
  keyword boundary.
- Real-customer relevance and performance improvements still need the approved catalog,
  query and assessor inputs recorded in the [investigation log](INVESTIGATIONS.md).

Observed inherited behavior also includes `آباد` and `اباد` sharing tokens and
Arabic short-vowel removal. In analyzed text, `PEN-R-001` becomes separate `pen`,
`r`, `001` tokens; its keyword field remains an exact value. These distinctions
explain why character normalization and exact-intent ranking are separate steps.

OpenSearch's [mapping character filter](https://docs.opensearch.org/3.8/analyzers/character-filters/mapping-character-filter/)
and [Persian analyzer](https://docs.opensearch.org/3.8/analyzers/language-analyzers/persian/)
describe the underlying stages. Runtime behavior is established by this delivery's
engine observations, not by assuming every Unicode form is equivalent.
