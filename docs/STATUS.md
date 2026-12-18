# Project status

Updated 2026-12-18.

## Active work

**[Revision 13](p5/CATEGORY_REV13.md)** met all four benchmark targets
on the original 321 queries. The tenant title classifier and spelling
changes reached 63.6% coverage, 70.5% family recall and 97.1% family
precision. Gemini scored 93 page wins and zero losses against lexical
search. Ranking remains opt-in pending another merchant, independent
human judgments and sustained load tests. Apply migration 0114. Rebuild
existing nested-offer indexes to pick up the OpenSearch concurrency fix.

## Earlier evaluations

**[Context-aware retrieval and ranking](p5/CATEGORY_CONTEXT.md)** in revision 12
used tenant title evidence for colloquial spelling and synonyms. In the
50,000-product replay, `گلدون` returned 11 matches and `زعفرون` returned 15.
First-result precision reached 60.4% and family precision reached 96.8%.
Coverage of 48.3% and recall of 53.4% fell below target. An intermittent
[OpenSearch error](p5/CATEGORY_CONTEXT.md#verification-conditions) with
correction suggestions prompted the revision 13 stability work.

**[Persian spelling revision 11c](p5/QUERY_CATEGORY_PREDICTION.md)** passed
Gemini's offline review on December 18. The broader suite passed 332 tests
and skipped one live OpenSearch check. The original 50,000-product schema
1.3 profile was rebuilt from the archived Step 6 inputs and matched the
Step 9 artifact digest. In Gemini's [three-query replay](p5/GEMINI_REVIEW_REV11.md),
only `زعفرون` qualified for category priority. All decisions repeated.
Retrieval, cursor replay and default feature switches are unchanged.

**[Algorithm Step 9 evaluation](p5/CATEGORY_STEP9.md)** used the frozen 321
queries and 24 fresh controls. Revision 10 reached 47.0% coverage, 51.6%
family recall and 96.0% family precision. Strict first-result precision rose
from 51.4% to 59.8% versus lexical search. Keep ranking opt-in. The
[nine-step algorithm checklist](../TODO.md) tracks the remaining coverage,
recall and regression work before ML fallback and personalized search.

**[Selectable category suggestions](p5/CATEGORY_RANKING.md#selectable-category-suggestions)**
are available in V2 with migration 0113 and category ranking enabled. The
[focused mobile check](p5/evidence/category-suggestions-focused-20261213.json)
returned 149 Digikala matches for `قلم`. Choosing `قلم مو` returned 29 and
`قلم موی ناخن` returned 10. Clearing restored the same first page. The original
preview and default feature switch remain unchanged.

**[Query-time category combinations](p5/QUERY_CATEGORY_PREDICTION.md#query-time-category-combinations)**
are implemented in resolver revision 9. A broad jeans query prioritized all 96
jeans in the archived Digikala catalog. The women's query prioritized the 58
women's jeans. Separate meanings can share the first page with stable pagination.
Migration 0112 introduced the saved multi-category ranking plan.

**[Compound labels and Persian spacing](p5/QUERY_CATEGORY_PREDICTION.md#compound-labels-and-persian-spacing)**
are supported in resolver revision 8 using the existing schema 1.3 title evidence.
On 23 focused Digikala checks, the resolver recovered seven missed priorities and
removed one incorrect priority. With [title spelling retrieval](p5/CATEGORY_RANKING.md#catalog-supported-spacing-in-retrieval),
`کیسهآبگرم` now returns 22 matches in the isolated 50,000-title search.
This requires migration 0111. The preview and default switch remain unchanged.

**[Automatic product type discovery](p5/QUERY_CATEGORY_PREDICTION.md#automatic-product-type-discovery)**
is implemented in resolver revision 7. Seven selected Digikala failures now receive
accepted categories. Six additional checks covered product roles and abstention.
In the isolated 50,000-title search, the catalog-supported adjective preference
moved saffron honey from sixth to first. This change requires database migration
0110 and rebuilt schema 1.3 profiles. The preview and default switch remain unchanged.

**[Joint category and product evidence](p5/QUERY_CATEGORY_PREDICTION.md#joint-category-and-product-evidence)**
is complete in resolver revision 6. Both forms of `چادر ۴ نفره` now select
`تجهیزات اسکان` on the archived Digikala catalog. The 11 focused cases had seven
correct priorities and four correct fallbacks. New schema 1.2 profiles count title
terms alongside measurement units. The live preview and default switch are unchanged.

**[Tenant brand recognition](p5/QUERY_CATEGORY_PREDICTION.md#tenant-brand-recognition)**
is complete in resolver revision 5. The focused Digikala replay restored instrument
priority for `پیانو` and retained the mascara and hair dye predictions. Deployments
with schema 1.0 profiles require a new pinned bundle to use brand recognition.

**[Persian category resolver revision 3](p5/QUERY_CATEGORY_PREDICTION.md#resolver-revision-3--12-december-2026)**
increased ranking eligibility from 66 to 113 of 321 frozen queries. The replay
covered category decisions only. A fresh blind page comparison and independent
catalog validation remain open. No ML fallback or default switch change was made.

**P5 Step 6 has a complete [blind AI evaluation](p5/CATEGORY_EVALUATION.md).**
Of 321 paired Digikala queries, category priority changed 32 top-ten lists.
Judges preferred category priority on 25 and lexical search on four, with three ties
among changed lists. Held-out strict P@1 rose from 52% to 56%. The resolver predicted
on 66 queries. Human review, broader coverage and sustained load testing remain open.
The global switch remains off by default.

**P5 Step 5 adds optional bounded category ranking to V2.** The
[ranking guide](p5/CATEGORY_RANKING.md) covers schema **0114**, independently pinned
profile deployment, explicit-intent bypass, current path checks and frozen cursor
replay. The initial soft boost preserved exact totals across 34 paired queries
on 50,000 products. Six rankings changed and all 14 bypass controls kept their
order. New searches with ranking enabled now prioritize confident category
matches, including related branches of a single type. The local Digikala
preview at [127.0.0.1:28142](http://127.0.0.1:28142/) lists all 1,333 footwear
matches ahead of 162 other results for `کفش قرمز`, preserving the total.
Full pagination checks also passed for shampoo and ballpoint pens. The global
feature switch still defaults off.
Human relevance review, broader coverage and sustained capacity remain open.

**P5 Step 4 implements the shared Persian query-category predictor.** The
[predictor guide](p5/QUERY_CATEGORY_PREDICTION.md) covers tenant-local label/alias
and product evidence, shared vocabulary, ambiguity/abstention and bounded work.
All 31 new tests passed; the focused regression run passed 267 with 28 existing
live OpenSearch cases skipped. The real 742-category fixture retained 66
deterministic results across catalog and names-only modes, with all abstention
controls passing. Query judgments remain unreviewed; V1.1 now groups supported
broad shoe branches into one coherent family. Step 5 consumes supported
predictions through an optional V2 ranking path.

**P5 Step 3 builds and loads versioned tenant category profiles.** The
[profile guide](p5/CATEGORY_PROFILES.md) covers category names, reviewed aliases,
document support, bounded examples, integrity checks and private publication.
The owned 50,000-product fixture produced 742 catalog-backed profiles with 23,046
terms and 2,069 examples. The names-only build reloaded 742 profiles with zero
product terms/examples. Step 4 consumes both bundles privately and Step 5 supports
explicitly selected deployment bundles.

**P5 Step 2 implements the private shared category resolver contract.** The
[resolver guide](p5/CATEGORY_RESOLVER.md) defines immutable bindings, scoped optional
models, explicit confidence and ambiguity, path validation and bounded fallback.
All 59 resolver tests pass. Versioned profiles and the private query predictor now
use this contract. Category-aware V2 serving is available behind the ranking switch.

**P5 Step 1 is implemented and its isolated paired baseline is verified.** The
[source-backed category baseline](p5/CATEGORY_BASELINE.md) preserves 742 taxonomy
nodes and category/brand attributes across all 50,000 products. Canonical,
materialized and indexed evidence agree for every product. All 21 paired lexical
queries succeeded with unchanged rankings. The 106 focused tests and lint/format
checks pass. Query relevance judgments and sustained capacity remain unqualified.

**Phase 5 focuses on category-aware Persian lexical search.** The earlier
50,000-product Digikala control used standard `POST /v2/search` with no tenant-specific query
aliases. All 36 smoke requests succeeded at 87 ms median and 119 ms p95 on
the local stack. `کفش مشکی` ranked black shoes first, `کفش سیاه` ranked
unrelated titles first, and `کتونی کوچیک` ranked a candleholder first.
The benchmark fixture indexed title, identifier and available brand data.
All 50,000 listings had a source `Category1` value, while zero indexed
documents had a category ID. The source provided no structured shoe sizes.

**Phase 4 semantic search is parked after relevance regressions.** Keep all
five `SEARCH_HYBRID_*` enable switches false and leave the optional hybrid
worker profile disabled. The lexical-only stack verified a 404 from
`POST /v2/search/hybrid`, with zero embedding jobs, cached embeddings or vector
indexes after indexing 50,000 products. Human relevance review and sustained
hybrid capacity qualification remain open.

## Phase 4 implementation history

The owner assigned [P4 Step 1: hybrid search foundation](p4/HYBRID_FOUNDATION.md).
Model-versioned embedding capture and an offline exact-cosine reference are
implemented behind default-off `SEARCH_HYBRID_ENABLED` configuration. Public
search is unchanged; live ANN/fusion and real CPU/model qualification remain
subsequent work. Earlier phase and release qualification limits still apply.

[P4 Step 2](p4/ASYNCHRONOUS_EMBEDDINGS.md) adds durable generation-bound product
embedding jobs and cache with pause/resume and default-off worker settings.
Migration **0105** stores derived vectors separately from lexical indexes.
The corrected CLI subprocess test passed in the full 32-test Step 2 rerun
on PostgreSQL 17.9 with SCRAM.

[P4 Step 3](p4/VECTOR_RETRIEVAL.md) implements separate generation-paired vector
index publication and private filtered ANN candidates behind a default-off
vector switch. Source now requires schema **0106**. [Independent QA](p4/QA_FOLLOWUP.md)
passed all 42 vector tests on PostgreSQL 17.9 and OpenSearch 3.8.0, plus an
isolated multilingual-e5-small CLI/ANN flow.

[P4 Step 4](p4/QUERY_RUNTIME.md) adds a private, default-off SDK for asynchronous
query embedding, verified candidate fusion and lexical fallback. Independent
QA passed the live private flow using multilingual-e5-small and OpenSearch
3.8.0, and all 185 hybrid tests passed on rerun. The isolated dependency runner
passed its process and resource audit.

[P4 Step 5](p4/PUBLIC_HYBRID_SEARCH.md) adds a bounded, single-page public
hybrid endpoint on schema **0107**. The public switch defaults to off.
The endpoint uses the existing prepaid billing and shared database admission
controls. Independent QA passed 205 tests and verified the live model flow,
prepaid settlement and admission across two serving processes. Representative
relevance and sustained capacity remain open.

The [P4 Step 6 smoke test](p4/PUBLIC_HYBRID_SEARCH.md#persian-relevance-benchmark-preparation)
verified the Persian evaluation pipeline and found false positives on three
expected-empty queries. Benchmark preparation adds bounded top-100 scoring,
exact routing for configured SKU namespaces, a configurable semantic score
floor and private candidate diagnostics. The [Digikala pilot](p4/PUBLIC_HYBRID_SEARCH.md#digikala-pilot-results)
passed runtime QA for all three modes on the 655-product catalog. The frozen
94-query benchmark and blind review pack are available. Relevance qualification
and score floor selection await human judgments and agreed thresholds.
Sustained load testing is pending.

The project owner approved Kafka-driven indexing and OpenSearch snapshot serving, and authorized implementation and qualification. Work is tracked in the [migration ledger](architecture/kafka-search-migration/README.md). The repository audit and pinned Kafka infrastructure are qualified; transactional transport and experimental indexed serving are under active regression testing. Normal serving has not been cut over.

Local cleanup removed 46 obsolete development and qualification containers, 202 unused images, build cache and unused networks. All 44 Docker data volumes were retained. Docker Desktop passed a daemon response check and a basic container start-and-exit check. These are point-in-time environment checks, not application qualification. The separate system Docker engine could not be inspected because it requires administrator access.

Old pilot container names and running-environment descriptions in reports are historical. Recreating an environment requires rebuilding images and explicitly starting services.

## Existing implementation

Self-service account signup, email verification, login and recovery, versioned agreement acceptance, prepaid Iranian-rial wallets, mock payments and receipts, and billed search are implemented at schema 0088. The [API flow guide](p1/ACCOUNT_BILLING.md) includes the executable endpoint-only walkthrough and verification scope. Mock payments transfer no real money.

The repository contains authenticated catalog ingestion, durable receipts and background processing, rich catalog references, snapshot and bulk ingestion, lexical search, immutable configuration, and managed index generation lifecycles. See the [implementation guide index](p1/README.md).

Schema **0097** was the Phase 2 search milestone, with the optional [protected identifier request contract](p2/EXACT_IDENTIFIERS.md), reviewed query aliases, tenant-wide preview quota, durable review history, explicit catalog brand aliases, opt-in spelling alternatives and explicit V2 text matching. Migrations through 0097 were verified on an isolated test database. Environments need a planned migration to the current revision before running the new source.

The [protected customer billing follow-up](p2/CUSTOMER_BILLING_VERIFICATION.md)
passes its focused correctness gate and fixes malformed-Unicode billing input.
This continues Phase 2 Step 3; Step 5 spelling alternatives are described below.

**Phase 2 Step 4 development is complete.** It includes reviewed phrase aliases,
catalog-supported suggestions, persistent dismiss/reopen/reset, positive and
negative previews with exact constraints, revision history and aliases-only
restore, and reviewed JSON import/export. The customer playground uses V2 search;
the V1 API remains available for existing integrations. Verification passed all
157 selected backend cases across verified runs, plus 87 customer tests and the
complete customer build/static/browser gate. Resource audits and task-owned
cleanup passed. See the [completion report](p2/REVIEWED_ALIASES.md) for evidence
and the separate real-catalog relevance and release validation scope.

**Phase 2 Step 5 development is complete.** Optional, conservative spelling
alternatives use eligible titles from the same filtered snapshot and preserve
original results and exact constraints. Persian/English customer controls require
explicit selection and a separate search; ordinary prices are unchanged. All 142
selected backend cases passed across verified runs, plus 97 customer tests and
build/static/browser checks. No new service or second engine search is required.
See [the feature and completion guide](p2/CONSERVATIVE_CORRECTION.md). Real-catalog
relevance, representative load and deployment remain separate qualification work.

**Phase 2 Step 6 development is complete.** V2 searches now offer any-word,
all-word, analyzed phrase, final-word prefix and bounded fuzzy matching, with
Persian/English customer controls and accepted-mode feedback. Defaults, V1,
exact constraints and prices remain unchanged. All 180 selected backend cases
passed across the main run and a corrected runner-mode continuation, including
64 new Step 6 cases. The customer panel passed 108 tests and static/build/browser
checks. See [the feature and completion guide](p2/TEXT_MATCHING.md). Real-catalog
relevance, engine CPU/capacity and deployment remain separate qualification work.

The [database diagnostics follow-up](p2/DATABASE_DIAGNOSTICS_FIXES.md) adds complete
billed V2 query capture and repairs the fixture, credential renewal and load
measurement tools. Focused engineering checks pass; full-size performance
qualification remains outstanding.

## Readiness and evidence

The foundation has substantial historical software qualification, but P1 release is still blocked. The recorded synthetic pilot did not meet its performance acceptance criteria. Real-customer qualification and regional deployment evidence remain outstanding. See the [pilot report](p1/PILOT_QUALIFICATION.md) and [release report](p1/P1_RELEASE_QUALIFICATION.md) for exact scope and results.

Later performance experiments and implementation changes are retained in the working tree. Historical pass counts must not be treated as verification of all those changes or of a future architecture.

## How to interpret older documents

- **P0** means the baseline and design phase. Its frozen contracts are inputs to the upcoming architecture review.
- **P1** means the implemented search foundation and its qualification work. A completed task does not imply production approval.
- **Research** contains intermediate drafting notes.
- **Evidence** contains results for particular revisions, datasets and environments.

Use this page for current project direction, the [roadmap](ROADMAP.md) for next steps, and dated reports for historical outcomes.
