# Phase 2 relevance evaluation

An offline catalog/query/judgment exchange and scoring workflow. See the
[guide](../../docs/p2/RELEVANCE_EVALUATION.md) for commands, metric definitions and
human review, and the [investigation log](../../docs/p2/INVESTIGATIONS.md) for missing
evidence and product questions.

`datasets/persian-commerce-v1.json` is a **synthetic development fixture**: 18 products,
32 queries, 80 draft judgments, 12 query families, 20 development queries and 12 test
queries. It is not a real-customer baseline. All weights are illustrative and equal.

The executable code lives in `src/search_platform/evaluation/`; it does not import
the serving application or contact APIs, databases, brokers or search engines.
