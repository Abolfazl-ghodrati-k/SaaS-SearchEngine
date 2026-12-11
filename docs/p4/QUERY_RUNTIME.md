# P4 Step 4: private query embedding, fusion and lexical fallback

Implemented: 2026-12-10. This adds an asynchronous, bounded query SDK over the
[Step 3 vector resources](VECTOR_RETRIEVAL.md). It encodes the query, runs lexical
and semantic branches concurrently, rechecks canonical evidence and combines
verified candidates with weighted reciprocal rank fusion (RRF).

Step 4 delivered the private SDK on schema **0106**. The
[Step 5 serving adapter](PUBLIC_HYBRID_SEARCH.md) adds the public endpoint
and application-role metadata reads on schema 0107.

## Settings and result scope

The SDK uses `QuerySettings` from `configuration.hybrid_query`. The serving
application also accepts these settings. `SEARCH_HYBRID_QUERY_ENABLED` defaults
to false. Semantic fusion requires the hybrid and vector switches plus the
encoder URL. The [operator environment template](../../.env.hybrid-query.example)
can be exported by hand for the private SDK.

| Setting | Default | Meaning |
|---|---|---|
| `SEARCH_HYBRID_QUERY_ENABLED` | `false` | Permit semantic query work in this private SDK |
| `SEARCH_HYBRID_QUERY_TIMEOUT_MS` | `800` | Overall await deadline, 50–5000 ms |
| `SEARCH_HYBRID_SEMANTIC_TIMEOUT_MS` | `200` | Semantic branch await budget, 5–2500 ms |
| `SEARCH_HYBRID_METADATA_TIMEOUT_MS` | `50` | Optional metadata wait, 1–500 ms |
| `SEARCH_HYBRID_VERIFICATION_RESERVE_MS` | `100` | Time reserved after retrieval, 5–1000 ms |
| `SEARCH_HYBRID_QUERY_CONCURRENCY` | `4` | Concurrent operations per shared SDK instance, 1–32 |
| `SEARCH_HYBRID_LEXICAL_CANDIDATES` | `300` | Lexical branch bound, 1–1000 |
| `SEARCH_HYBRID_FUSED_CANDIDATES` | `300` | Final candidate bound, 1–1000 |
| `SEARCH_HYBRID_RRF_CONSTANT` | `60` | Rank denominator constant, 1–200 |
| `SEARCH_HYBRID_SEMANTIC_WEIGHT` | `0.7` | Semantic contribution, 0–5; zero skips semantic work |
| `SEARCH_HYBRID_SEMANTIC_MIN_SCORE` | `0` | Optional inclusive floor on the raw ANN score before canonical verification and fusion |
| `SEARCH_HYBRID_REQUIRE_LEXICAL_MATCH` | `false` | Wait for a lexical candidate before encoding. Keep semantic ranks only if a lexical candidate passes final canonical verification. |
| `SEARCH_HYBRID_LEXICAL_MIN_TERMS` | `1` | Require up to this many matching analyzed terms in a field. Single-token and exact identity queries keep their existing matching rules. |
| `SEARCH_HYBRID_EXACT_SKU_PREFIXES` | `[]` | JSON array of case-sensitive SKU prefixes ending in a hyphen |
| `SEARCH_HYBRID_VERIFICATION_BYTES` | `4194304` | Canonical catalog payload bound, 65536–8388608 bytes |

The verification reserve and optional metadata wait must fit within the request
deadline. Existing ANN count/time/response-byte limits and encoder response-byte
limits also apply. Settings are read when constructing the SDK. Share one
retriever, backend and repository per event loop to apply the concurrency limit
across requests. Excess operations fail immediately rather than queueing.

`HybridResult` contains bounded canonical item IDs/titles, RRF scores, lexical
and semantic ranks/raw scores, generation ID, accepted candidate counts and a
redacted semantic status. Statuses distinguish disabled/unsupported, unavailable,
timeout, stale, empty, below the score floor, no lexical match and used. Counts describe verified candidate lists; they
are not catalog totals. No probability, exhaustive recall or relevance confidence
is inferred from RRF or engine scores.

The first SDK contract supports ungrouped `ProfileSearchRequest` queries against
managed catalog profiles. Cursor, facet, explicit-sort and grouping operations
are rejected; their existing public API paths remain unchanged. V2 contextual
policies, aliases and explicit text modes are not silently reinterpreted here.
Protected identifiers use lexical retrieval and exact canonical checks while
skipping query inference/ANN entirely.

## Execution and fallback

The SDK snapshots caller request/claims before awaiting. It preserves which
numeric range bounds were explicitly supplied. Lexical retrieval and
query-embedding → metadata validation → filtered ANN start concurrently under
one absolute deadline. Encoding uses the pinned manifest's query prefix and model
ID, NFC/trimmed text, finite nonzero vectors and L2 normalization. Incompatible
models/dimensions, malformed responses, redirects, compressed responses and byte
overflow fail the optional branch.

Semantic timeout, dependency outage, unavailable vector resources or invalid
semantic evidence leave the already-retrieved lexical branch available. There
is no second lexical request or second paid API request. A canonical payload
overflow caused by the combined candidate set permits one proof-only retry on
the lexical list, within the original deadline. Authentication, generation or
suppression changes fail closed. Lexical failure and missing/expired final proof
never become semantic-only success.

After canonical validation, RRF uses `1/(k + lexical_rank)` plus
`semantic_weight/(k + semantic_rank)`, with ranks starting at 1 in the verified
branch lists. Raw BM25 and vector scores are retained separately. Duplicate IDs
are combined; conflicting verified revisions/incarnations fail closed. Ties use
lexical rank, then item ID. With no accepted semantic branch, lexical relative
order is preserved. Truncation happens after verification and fusion.

Cancellation drains the async branch tasks and closes active HTTP streams.
Upstream services may still finish computation after a client disconnect; the
encoder must independently bound CPU, queue and memory use. No automatic retry,
query-vector cache or inference microbatch is added in this step.

## Read-only proof boundary

`PostgresRepository` takes two separately supplied engines. The application role
performs existing authenticated authority and bounded canonical-proof reads. The
internal worker role reads existing model/resource/work metadata; no new grants,
functions or schema migration are introduced. This is an operator qualification
SDK. Do not put worker credentials into public API roles to expose it.

Preparation verifies the active managed generation and immutable compilation,
captures its version/epoch and suppression set, and derives active source scopes.
The optional model/resource lookup uses a separate bounded executor with a short
wait. It cannot consume the canonical-proof executor's capacity.

Final verification reauthenticates, checks the generation/source/suppression
fence, and reads the existing canonical candidate and catalog dependency proofs
in bounded groups. Candidates must match current incarnation, projection revision,
materialization hash and source. Semantic input hashes must also match completed
embedding work for the same model/control fence. Paused/stale vector metadata
drops semantic contributions while preserving verified lexical candidates.
Final witness deadlines report `timeout`, dependency errors report
`unavailable`, and a changed binding reports `stale`.

Root/attribute constraints and protected identities are rechecked against the
canonical catalog. Offer predicates are evaluated together on one current offer,
including currency, amount scale, stock verification and commercial validity.
Freshness is checked again using the verification transaction's time. A stale,
unpublished, deleted or dependency-invalid item is excluded.

Neither executor has an unbounded queue. Running synchronous SQL cannot be
stopped merely by canceling its async waiter; it retains its executor slot until
completion. Use the existing `build_engine` driver/server deadlines and await
`repository.aclose()` during teardown. The SDK's response deadline does not claim
that already-started database or upstream inference work stopped instantly.

## Operator integration example

Use only an isolated authorized fixture and existing verified bearer claims.
Construct the ordinary application engine and a separate worker engine with
`build_engine`, keeping their credentials private. No SDK call performs wallet
reservation, settlement or public response persistence.

```python
from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid.query_http import QueryHTTP
from search_platform.hybrid.query_runtime import HybridRetriever
from search_platform.hybrid.query_store import PostgresRepository

query_settings = QuerySettings()
repository = PostgresRepository(application_engine, metadata_engine, query_settings)
backend = QueryHTTP(application_settings, query_settings)
retriever = HybridRetriever(repository, backend, query_settings)
try:
    result = await retriever.search(verified_claims, ProfileSearchRequest(q="قلم قرمز"))
finally:
    try:
        await backend.aclose()
    finally:
        await repository.aclose()
# Supplied database engines and injected HTTP clients remain caller-owned.
```

For an isolated benchmark, call `retriever.search(..., capture_diagnostics=True)`.
The result includes ordered raw lexical and ANN item IDs and scores, the
semantic candidates above the score floor, both lists after canonical
verification, and the final ranked items with their RRF scores. It records
the vector space ID, applied floor and whether SKU routing was inferred. Use
`dataclasses.asdict(result)` to serialize the evidence and convert the
generation UUID to a string. Slice final items to the public request size
when aligning the trace with an HTTP capture. Earlier candidate stages are
provisional. Store these diagnostics with isolated QA evidence. The public
response carries only the existing verified fields.

The [Step 5 API](PUBLIC_HYBRID_SEARCH.md) uses the retriever through an explicit
bounded response contract and the existing billing and admission controls.
Representative relevance and sustained capacity still need qualification.

## Verification

On 2026-12-10, the selected new SDK and existing foundation/evaluation/routing/
text/identifier/normalization checks passed **306 tests**, with **33 existing
dependency-backed cases skipped**. This includes **51 Step 4 cases**, of which
**11 use isolated PostgreSQL 16.16**. Tests cover concurrent dispatch, model and
metadata failures, timeouts, cancellation, capacity after canceled SQL, exact
identifiers, numeric-range snapshots, canonical visibility and updates, revoked
credentials, generation/control changes, forged scope labels, RRF and a complete
query through synthetic HTTP services plus real canonical proofs.

Strict MyPy passed all **251 source files**; new-file Ruff lint/format and
`git diff --check` passed. The captured Steps 1–3 source, migrations, application
settings/schema declaration and test files remained byte-for-byte unchanged.
The [independent Step 4 QA rerun](QA_FOLLOWUP.md) passed all **185 hybrid tests**
on PostgreSQL 17.9 and OpenSearch 3.8.0. Antigravity also ran the private SDK
with a pinned multilingual-e5-small encoder and native OpenSearch requests.
It verified RRF, same-offer filtering, lexical fallback, protected identifiers,
the pause fence and canonical authority checks. All 10 audited billing and
cursor tables stayed empty throughout the isolated SDK run.
