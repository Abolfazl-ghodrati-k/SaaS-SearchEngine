# Project status

Updated: 2026-12-11.

## Active work

**Phase 5 focuses on category-aware Persian lexical search.** The 50,000-product
Digikala baseline used standard `POST /v2/search` with no tenant-specific query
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
