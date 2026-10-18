# Roadmap

Updated: 2026-10-17.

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
