# Phase 2 Step 5 — conservative spelling alternatives

Date: 2026-11-20. **Phase 2 Step 5 development is complete.**

Customers can opt into spelling alternatives for a V2 first search using
`suggest_corrections: true`. The default is off. The original query, results,
exact totals, facets and filters remain authoritative. Only an empty original
result can display an alternative. Selecting an alternative fills the query;
the customer reviews its quote and explicitly runs a separate search.

The customer playground provides Persian and English labels, a visible opt-in,
and an empty-result card. It does not require an administrator or a manually
maintained spelling dictionary. Reviewed phrase aliases remain a separate,
explicitly published configuration workflow.

## Safety and abstention

This first implementation considers existing title words in the same pinned
index snapshot. It copies the compiled tenant, lifecycle, structured filters,
category, correlated nested predicates, frozen offer time and item suppression
scope into a filtered global aggregation. The original lexical query remains
untouched. Candidates use the existing strict tenant/item/projection identity
parser; incomplete shards, timeouts and malformed candidate envelopes fail
closed. Admission and finalization retain their existing suppression checks.

The ordinary engine term suggester is unsuitable because its vocabulary is not
restricted by a query in the same request. See the primary [OpenSearch
documentation](https://docs.opensearch.org/latest/search-plugins/searching-data/did-you-mean/).
This implementation collects words only from documents matching the copied
scope, rather than returning terms from an unrestricted dictionary.

| Bound or condition | Behavior |
|---|---|
| First search, grouping `none`, searchable title field | Eligible for candidate collection |
| Explicit protected identifiers | Abstain for the entire query |
| More than eight whitespace tokens | Abstain |
| Target words | First two eligible words; 4–32 letters; ASCII Latin or Arabic/Persian script |
| Numeric/code/punctuation/mixed-script tokens and known units | Never replaced |
| Candidate matching | One insertion, deletion or substitution; first two letters unchanged; at most 16 term expansions |
| Other query words | Required by an analyzed AND title match |
| Candidate document window | At most 16 titles per target; overflow abstains |
| More than one qualifying replacement for either target | Abstain for the entire query |
| Output | At most two alternatives, each changing one original span |
| Positive original results | Preserve results; report `results_present` |
| Hit/facet continuations | No new correction work or correction metadata |

Replacement spans are taken from the original NFC/trimmed query; other characters
are preserved. Candidate words must pass the same script, unit and length guards.
No automatic correction, recursive expansion or combination of replacements is
performed. Punctuation, transpositions and errors in the first two letters can
therefore deliberately produce no alternative.

The API returns optional `query_correction` with `automatic: false`, a
`suggested` or `abstained` status, a reason and bounded `{q, original,
replacement}` suggestions. Reasons distinguish protected/unsupported queries,
positive results, no candidates, ambiguity and candidate overflow. The reason
`unique_single_edit` means each offered alternative has one qualifying
replacement for its target word within the bounded candidate set. Two
different target words can each have an alternative. The expansion bound
prevents a claim of global vocabulary uniqueness.
There is no calibrated probability or percentage confidence.

## Cost and compatibility

No new service, index, reindex, model, database lookup or second engine search is
introduced. The opt-in adds a filtered aggregation to the existing search request.
It is evaluated even when that request eventually has positive results. Term
expansion and response windows are bounded; matched-document CPU is still
subject to the existing execution deadline, admission and byte limits. This is
not a claim of zero additional engine cost or measured production throughput.

The search quote and ordinary search price stay unchanged. Clicking an alternative
does not execute a search or debit the wallet. Explicitly running the selected
query is a new ordinary billed search with its own idempotency key. Existing
cached billing responses replay their stored metadata without another engine call.

False/default flags and absent correction metadata are excluded from serialization,
preserving old normalized requests and response shapes. V1 behavior is unchanged.
Migration **0096**, after 0095, adds only a strictly typed optional request flag
to the existing SQL authority. Validator ACLs, invoker mode and search path are
preserved; downgrade requires draining all sessions and leases containing the
new key, including expired ones. Plan an environment migration before deploying
the new source.

## Verification boundary

All **142 selected backend cases** passed: 136 in the main run and six in a
corrected continuation. All 66 new feature cases passed. The continuation
repairs an old test that traversed an intentionally irreversible migration before
reaching the downgrade guard it intended to test; no application or migration
input changed between those runs. Earlier test-harness failures remain retained.

The customer panel passed **97 tests**, formatting, architecture, type checking,
lint and its production build. Persian and English browser checks verified
keyboard interaction, zero search requests and wallet debit on selection, and a
separate explicit billed search. Screenshots were visually inspected, with no
console or page errors. Original dependency audits passed; task-owned resources
and credentials were removed, and six existing containers were preserved.

See [completion evidence](evidence/conservative-correction-20261120/README.md)
for source identities, logs, limitations and cleanup. Real-catalog typo/clean-query judgments,
representative search/suggestion load and production rollout remain separate
qualification work. Conservative abstention is intentional; this delivery does
not establish automatic correction or a production relevance improvement.
