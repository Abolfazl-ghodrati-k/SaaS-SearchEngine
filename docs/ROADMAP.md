# Roadmap

Updated: 2026-12-11.

## Phase 5 — product and query category intelligence

Start with Persian lexical search and the existing [category intelligence
design](research/architecture-core.md#15-category-intelligence). The first step
is a paired lexical benchmark that preserves categories and attributes supplied
by the source feed. Measure category coverage in the actual index before
using the benchmark to judge query prediction.

Predict query categories from shared Persian vocabulary and each tenant's
indexed taxonomy. Use confident predictions as bounded ranking boosts and
leave ordinary lexical retrieval available for uncertain queries or missing
categories. Preserve explicit filters and exact identifier behavior. Rank
color and size preferences using available product evidence. Test the same
behavior across two differently structured catalogs with their default
search configuration before testing optional tenant overrides.

## Phase 4 — hybrid search checkpoint

Semantic search is paused after the Persian pilots exposed irrelevant results
on expected-empty and broad queries. All hybrid switches default off.
Representative relevance review and sustained capacity remain open.

**Step 1: hybrid search foundation** starts with explicit enable/disable
settings. The [embedding evaluation foundation](p4/HYBRID_FOUNDATION.md) adds
default-off `SEARCH_HYBRID_ENABLED`, immutable embedding-space manifests,
bounded self-hosted encoder capture and an offline exact-cosine reference that
uses the existing relevance scorer. Public search remains lexical. Real model
qualification, asynchronous backfill, filtered ANN and live fusion are next work;
this foundation does not complete P4 or the P3 release gates.

**Step 2: asynchronous product embeddings** adds [generation-bound backfill and
updates](p4/ASYNCHRONOUS_EMBEDDINGS.md), immutable model binding, reusable content
cache, fenced retries and per-generation pause/resume. Both deployment switches
and the generation binding must enable work. Migration 0105 is required. No
lexical indexes, serving routes or billing behavior are changed. Vector indexing,
filtered ANN and live fusion are subsequent work; CPU/model and capacity
qualification remain open.

**Step 3: generation-compatible vector indexing and filtered ANN** adds
[private paired vector indexes](p4/VECTOR_RETRIEVAL.md), model/compiled-contract
binding, monotonic placeholder/vector/tombstone publication, and a bounded
internal ANN candidate generator. `SEARCH_HYBRID_VECTOR_ENABLED` defaults off.
Migration 0106 is required. [Independent QA](p4/QA_FOLLOWUP.md) passed 42/42 vector
tests on PostgreSQL 17.9/OpenSearch 3.8.0 and an isolated real-model CLI/ANN flow.
The Step 2 credential fix passed all 32 tests on PostgreSQL 17.9 with SCRAM.

**Step 4: private query runtime** adds [query encoding, RRF and lexical fallback](p4/QUERY_RUNTIME.md)
with bounded asynchronous execution, canonical revalidation and independent
`QuerySettings`. `SEARCH_HYBRID_QUERY_ENABLED` defaults off. Independent QA
passed the live private SDK flow with PostgreSQL 17.9, OpenSearch 3.8.0 and
multilingual-e5-small.

**Step 5: public bounded hybrid search** adds [an opt-in endpoint](p4/PUBLIC_HYBRID_SEARCH.md)
on schema 0107. It serves one bounded page with prepaid billing, durable replay,
cross-instance admission and application-role canonical proofs. Independent
functional QA passed with the real model and two API replicas. Representative
relevance and sustained capacity remain open.

**Step 6: Persian relevance qualification** completed the [Digikala pilot](p4/PUBLIC_HYBRID_SEARCH.md#digikala-pilot-results)
on 655 products and 94 queries. Runtime QA passed. The draft judgments show
ranking gains over lexical search and a trade-off between relevance and
empty-result accuracy at the tested score floor. Human review and release
thresholds are required before choosing a serving policy or moving to the
sustained load gate.

## Phase 2 development assignment — 2026-11-16

The owner selected P2 Step 1: the [relevance evaluation foundation](p2/RELEVANCE_EVALUATION.md).
Offline tooling and a synthetic Persian starter collection are implemented; real-catalog
queries and human-reviewed judgments remain pending. See the [investigation log](p2/INVESTIGATIONS.md).
This assignment does not establish production readiness or complete the wider P2 milestone.

The owner subsequently assigned [Step 2: Persian normalization](p2/PERSIAN_NORMALIZATION.md).
Existing analyzer 1.1 rules are consolidated with compatibility and real-engine
verification; real-customer relevance evidence remains a separate requirement.

The owner then assigned [Step 3: exact identifier protection](p2/EXACT_IDENTIFIERS.md).
The optional request contract constrains declared SKU/model values and retains typed
size/unit filters. Automatic free-text intent detection remains outside this delivery.

The [Step 3 customer billing follow-up](p2/CUSTOMER_BILLING_VERIFICATION.md) verifies
protected prepaid searches and fixes malformed-Unicode billing input. Its focused
gate passes.

**Step 4: reviewed aliases — development complete, 2026-11-20.** The
[completion report](p2/REVIEWED_ALIASES.md) records the complete customer review,
history/restore, import/export and diagnostic workflows, 157 verified backend
cases, 87 customer tests and browser verification. Representative real-catalog
relevance evaluation remains separate work.

**Step 5: conservative spelling alternatives — development complete, 2026-11-20.**
The [feature guide](p2/CONSERVATIVE_CORRECTION.md) records opt-in empty-result
assistance, scope and identifier protection, bounded abstention, explicit
customer selection and unchanged pricing. All 142 selected backend cases passed
across verified runs, plus 97 customer tests and build/static/browser checks.
Migration 0096 is required before deployment. Automatic rewriting and
representative relevance/load qualification remain outside this delivery.

**Step 6: explicit text matching — development complete, 2026-11-24.** The
[feature guide](p2/TEXT_MATCHING.md) records the five V2 modes, bounded prefix and
fuzzy behavior, preserved default/identity semantics, pinned journeys and bilingual
customer workflow. All 180 selected backend cases passed across verified runs,
including 64 new cases, plus 108 customer tests and static/build/browser checks.
Migration 0097 is required before deployment. Representative relevance, engine
CPU/capacity and rollout remain separate qualification work.

**Step 7 — search explanations and diagnostics.** The first implementation
adds [search explanations](p2/SEARCH_EXPLANATIONS.md) for V2 matching, reviewed
aliases, scoped empty results and spelling assistance, with redacted trace
attributes for operators.

**Step 8 — public-catalog relevance pilot completed, 2026-11-25.** The
[comparison](p2/PUBLIC_CATALOG_PILOT.md) used 655 real Digikala listings,
36 Persian queries and 736 automated judgments. The current any-words default
led the strict all-words candidate and the independent SQLite reference. Keep
the current default and the explicit precision controls.

**Step 9 — paid-search benchmark implemented and run, 2026-11-25.** The
[benchmark report](p2/PUBLIC_CATALOG_PILOT.md#step-9-paid-search-load) records
one passing 60-second window at 50 offered QPS across two prepaid tenants.
Other attempts saturated at 50 QPS, so the two-window acceptance gate remains
open. Migration 0098 adds the pending-reservation index used in the benchmark.

The paid-search functionality follow-up adds worker recovery for expired
reservations and immediate cleanup of new V2 contexts on known failures.
It preserves same-key replay of a settled response. Apply migration 0099 for
background recovery. See the [billing and recovery guide](p1/ACCOUNT_BILLING.md#search-charging-and-recovery).

## Current priority: approved Kafka/OpenSearch migration

The architecture is approved and implementation/qualification is authorized. Follow
the [ordered T00–T16 migration tasks](architecture/kafka-search-migration/TASKS.md)
and [progress/evidence ledger](architecture/kafka-search-migration/PROGRESS.md).
PostgreSQL remains canonical; existing durable publication and generation lifecycle
are retained. Kafka delivers changes to asynchronous workers; an experimental
OpenSearch snapshot path is disabled by default until security, correctness,
recovery, coverage and frozen performance gates pass.

Historical volumes and evidence remain preserved. Qualification uses a separate
isolated environment. Failed and repaired test results are retained in the ledger.

## Delivery baseline

| Area | Recorded state |
|---|---|
| P0: baseline and design | Completed for the previous architecture; retained as design history |
| P1: search foundation | Implemented in substantial part; release remains blocked |
| Production and customer qualification | Outstanding; historical synthetic pilot performance gate failed |
| Architecture changes | Kafka/OpenSearch migration approved; implementation and qualification in progress |
| Testing | Authorized migration qualification active; cutover not qualified |

## Longer-term plan

The earlier phase plan includes Persian lexical relevance, production migration, semantic retrieval, category intelligence, behavioral ranking, personalization, agent integrations and measured tenant scaling. Those phases remain planning context; their order and scope should be reviewed after the architecture decision.

The [historical roadmap](ROADMAP_HISTORY.md) preserves phase identifiers, dependencies, amendments and detailed acceptance gates. It should not be read as an instruction to restart the old test campaign. See [project status](STATUS.md) for the current baseline.
