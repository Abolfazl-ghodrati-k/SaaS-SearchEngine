# Roadmap

Updated: 2026-11-25.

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
