# Roadmap

Updated: 2026-10-16.

## Current priority: architecture review

Testing is paused. Review the existing implementation and retained performance findings before deciding the next architecture. The previous qualification environments have been removed, with data volumes preserved.

The next work is to:

1. Define which architectural problems need to change and the outcomes the new design must deliver.
2. Review ingestion, canonical storage, worker coordination, search serving and deployment boundaries against those outcomes.
3. Record the chosen design, tradeoffs, retained contracts and migration/recovery approach.
4. Break the approved design into implementation steps and update the affected guides.
5. Agree when qualification should resume and which checks apply to the changed design.

These are review steps, not a commitment to a particular technology or deployment model.

## Delivery baseline

| Area | Recorded state |
|---|---|
| P0: baseline and design | Completed for the previous architecture; retained as design history |
| P1: search foundation | Implemented in substantial part; release remains blocked |
| Production and customer qualification | Outstanding; historical synthetic pilot performance gate failed |
| Architecture changes | Planned; replacement design not yet selected |
| Testing | Paused by the project owner |

## Longer-term plan

The earlier phase plan includes Persian lexical relevance, production migration, semantic retrieval, category intelligence, behavioral ranking, personalization, agent integrations and measured tenant scaling. Those phases remain planning context; their order and scope should be reviewed after the architecture decision.

The [historical roadmap](ROADMAP_HISTORY.md) preserves phase identifiers, dependencies, amendments and detailed acceptance gates. It should not be read as an instruction to restart the old test campaign. See [project status](STATUS.md) for the current baseline.
