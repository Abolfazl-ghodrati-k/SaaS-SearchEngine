# Phase 2 Step 7 — search explanations and diagnostics

The first response from `POST /v2/search` includes a versioned `search_explanation`
derived from the accepted request, the compiled query, its exact indexed total and
the spelling decision. The customer panel keeps the explanation with those results
while browsing subsequent pages. Older responses and saved billing replays can omit
the field. The field is specific to the initial V2 response.

| Field | Meaning |
|---|---|
| `version` | `1.0` |
| `text_mode` | The accepted text mode, including `any_words` by default |
| `text_role` | `eligibility` when a lexical clause must match, or `ranking` when declared exact identifiers make text optional |
| `analyzed_matching` | The compiled profile has analyzed fields that use the selected text mode |
| `aliases_applied` | Reviewed alternate text was included in the analyzed clauses |
| `protected_identifiers`, `structured_filters`, `category_scope` | The accepted search used these kinds of constraints |
| `outcome` | `matches` or `empty`, determined by the exact total in the pinned indexed snapshot |
| `correction_reason` | The original first-search spelling decision, or `not_requested` |

`query_interpretation` supplies the reviewed alias expansions when the explanation
reports alias use. They describe the clauses sent to the engine. A scoped empty
result describes the set of items that satisfy the combined request. Per-result
clause attribution, isolated constraint tests and relevance confidence would require
separate evidence.

When requested, `query_correction` supplies the existing bounded alternatives and
reason. An `ambiguous` result means more than one qualifying replacement was found
for one of the examined words. Candidate overflow, unsupported input and an empty
candidate window have distinct reasons. Selecting an alternative prepares a new
query. The customer explicitly runs it at the ordinary search price.

Operators with the existing OTLP trace exporter can inspect `search.explanation.*`
on freshly computed first searches. The attribute allowlist consists of the fixed
enums and booleans in the table. Use the enclosing HTTP status when counting
delivered responses. The exporter uses its existing sampling policy, and billing
replay serves the stored response directly.

The explanation reuses the existing engine call, database statements and ordinary
quote under schema 0097. The Phase 2 roadmap tracks representative relevance and
capacity qualification.

Focused verification used isolated PostgreSQL and OpenSearch. An ungrouped
first search with spelling assistance used one engine search and seven SQL
statements. The prepaid test replayed the same body at the original price, with
one wallet debit and a redacted explanation on the original request span. The
customer demo was checked in English on desktop and Persian on mobile, including
the explicit step from selecting a spelling alternative to running a new search.
