# Phase 2 Step 6 — explicit text matching

Date: 2026-11-24. **Step 6 development is complete.** The
[completion evidence](evidence/text-matching-20261124/README.md) records verification
and cleanup; this does not qualify a production release.

Customers can choose how a V2 search matches text: any word, all words, words in
order, a final-word prefix, or limited typo tolerance. The choice is explicit;
an empty result does not trigger another mode or automatically rewrite a query.
No administrator configuration or dictionary is required for these controls.

## Request and matching behavior

First-page POST `/v2/search` accepts optional `text_mode`:

| API value | Customer label | Analyzed-field behavior |
|---|---|---|
| `any_words` | Any word | Existing OR text matching; unchanged default |
| `all_words` | All words | Every analyzed word must match within one configured text field; order is unrestricted |
| `phrase` | Words in order | Analyzed words remain adjacent and in order, with `slop: 0` |
| `last_prefix` | Last word starts with | Ordered phrase matching with only the final analyzed term treated as a prefix; at most 16 expansions |
| `fuzzy` | Limited typo tolerance | All words must match within one field; only the first two eligible words may use bounded one-edit matching |

For example, `{"q":"galaxy phon","text_mode":"last_prefix"}` can match
`galaxy phone` and `galaxy phonetic`. It does not prefix-expand `galaxy` or
reverse the word order. Phrase matching uses the generation's existing language
analyzer: Persian normalization still applies, so this is not letter-for-letter
equality. The implementation uses the documented OpenSearch 3.8
[match](https://docs.opensearch.org/3.8/query-dsl/full-text/match/),
[match phrase](https://docs.opensearch.org/3.8/query-dsl/full-text/match-phrase/)
and [match phrase prefix](https://docs.opensearch.org/3.8/query-dsl/full-text/match-phrase-prefix/)
queries with the limits below.

Each compiled text field is an alternative. `all_words` and `fuzzy` do not
combine a word found only in the title with another found only in a different
field. Nested text fields retain their configured attribute/offer predicates.
Configured keyword fields continue to receive an exact term clause containing
the complete original NFC/trimmed query in every mode; they never receive alias,
prefix or fuzzy variants.

## Bounds and protected intent

The existing 256-character query limit remains. Every nondefault mode requires
one to eight whitespace-delimited words in the original query. The default
retains its previous validation rules.

Prefix and fuzzy eligibility share the conservative Step 5 word guard: 4–32
letters, either entirely ASCII Latin or entirely Arabic/Persian letters in the
supported Unicode range. Numeric, punctuation/code, mixed-script and known
measurement/capacity unit tokens are ineligible. Prefix requests require an
eligible final word. Fuzzy requests require at least one eligible word.

Fuzzy matching allows one insertion, deletion or substitution, keeps the first
two analyzed letters, disables transpositions and uses at most 16 expansions
per selected word per text field. The first two eligible word occurrences are
selected, even when already spelled correctly. Remaining words use ordinary
analyzed AND matching. Prefix/fuzzy limits can deliberately miss completions or
alternatives; the feature does not promise exhaustive recovery.

Explicit `protected_identifiers` cannot be combined with `last_prefix` or
`fuzzy`; the request is rejected. `any_words`, `all_words` and `phrase` retain
the [existing identity contract](EXACT_IDENTIFIERS.md): exact identifiers and
structured filters select eligible products, while query text ranks that set.
No mode infers identity intent from arbitrary text or converts numeric units.
Use the declared identifier and typed filter contracts for those guarantees.
Tenant, lifecycle, source, category, suppression, frozen offer time and correlated
structured filters retain their existing authority.

## Aliases, spelling alternatives and response metadata

Reviewed aliases remain active for `any_words` and `all_words`. Their existing
one-hop bounds remain: at most eight selected rules and two complete alternative
queries, each at most 256 characters. The eight-word request guard applies to the
original query; an approved alias can produce a longer alternative. Phrase,
prefix and fuzzy modes use only the original query. `query_interpretation` is
returned only when an alias expansion was actually compiled.

[Step 5 spelling alternatives](CONSERVATIVE_CORRECTION.md) are available with
`any_words` only. The customer panel disables that option and omits its flag in
other modes. A direct API request with a nondefault mode and
`suggest_corrections: true` performs no candidate collection and reports
`query_correction` as abstained with reason `unsupported_query`.

Nondefault hit responses include optional metadata such as:

```json
{
  "text_matching": {
    "mode": "all_words",
    "aliases_applied": true,
    "text_role": "eligibility"
  }
}
```

`text_role` is `ranking` when protected identifiers determine eligibility.
Default responses omit this metadata. The customer panel displays the accepted
mode with the results, so changing the form does not relabel older results.
Controls and explanations are provided in Persian and English.

## Journeys, compatibility and migration

The nondefault mode enters the normalized request and query fingerprint. V2
hit/facet continuations restore the original saved request, compiled generation
and policy; clients send only the opaque cursor. They cannot replace a mode or
other search parameters alongside that cursor. Later alias publications do not
change the pinned journey. Existing replay, release and expiry rules remain.

Omitted mode and explicit `any_words` are excluded from normalized serialization,
preserving existing default request shapes and fingerprints. V1 request
contracts and behavior remain unchanged and reject the new request field.

Migration **0097**, after 0096, adds a strictly typed optional string enum to the
existing SQL contextual authority. It preserves validator privileges, invoker
mode and search path. Downgrade requires draining every session and lease
containing `text_mode`, including expired rows and explicit default values, then
restores the preceding function definition. The source requires schema 0097;
plan the environment migration before deploying it. No deployment is performed
by this development step.

## Customer cost and verification boundary

Changing a mode updates the free quote. It does not execute a search, debit the
wallet or discard the accepted result's pinned mode. The customer explicitly
runs a new search to apply the change. An executed search uses the ordinary
existing tariff; mode selection adds no surcharge. Query words, page size,
filters and requested facets retain their existing price calculation. Identical
billed retries retain their stored response and charge; changing a request
requires its own idempotency key.

The mode changes query construction within the existing search path. It adds no
SQL statement, engine round trip, service, model, index or reindex requirement.
Existing grouped-search and facet paths keep their own established call patterns.
Bounded expansion still consumes engine CPU; this is not a zero-cost or measured
latency/throughput claim. Existing admission, deadlines and response limits remain.

Regression coverage is implemented for default compatibility, strict mode
validation, identifiers/units, ordering and expansion limits, aliases, scoped
filters, tenant/suppression boundaries, pinned continuations, and prepaid price,
replay and rejection behavior. All **180 selected backend cases** passed across
verified runs, including **64 new Step 6 cases**. The main run passed 171 before a
legacy test ran under the wrong runner mode; the unchanged nine remaining cases
passed in their intended mode. Application, migration and test sources did not
change between runs. The customer panel passed **108 tests**, static checks, a
production build and Persian/English desktop/mobile browser verification.
Representative real-catalog relevance judgments, bounded expansion
coverage, production-shaped load/capacity and production rollout remain separate
qualification work; this guide does not establish overall Phase 2 acceptance.
