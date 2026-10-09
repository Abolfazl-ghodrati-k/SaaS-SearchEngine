# P1 Task 5 public lexical search

## Task 18 rich profile extension

POST search uses only the active generation's immutable compiled artifact. Configured
fields include brands/models/categories/taxonomies/groups, explicit source priority,
typed attributes, identifiers, ranking/time signals and correlated offer/inventory
fields. Typed equals/in/exists/range clauses validate field kinds, numeric units and
scales, enums and range bounds. Numeric money queries require currency and scale.
One nested offer predicate governs filtering, sorting, selected offer and offer
facets, including freshness, availability and fulfillment in extended profiles.

Facets count distinct canonically verified eligible items before presentation grouping;
arrays are deduplicated per item. Category ancestor and direct membership use distinct
configured fields. Bucket-window completeness is explicit. Sorts support asc/desc,
missing last and final item-ID tie-breaking. The selected offer follows min/max of
the same qualifying offer set, with offer-ID ties.

Grouped requests use the generation's recipe and deterministic representatives. The
complete admitted PIT universe remains bounded to 1,000 candidates; larger matches
return an explicit admission error. Opaque durable pages bind generation, profile,
filters, sorting, grouping, tenant/source, credentials and PIT evaluation time. Each
replay rechecks canonical item/dependency/offer-set proofs; stale evidence fails closed.
Cursor lifetime is 120 seconds and each session is at most 2 MiB.
`SEARCH_CURSOR_LIMIT` defaults to 16 live sessions per source and admits 1–128.
The source lock enforces this limit atomically. Raising it requires an explicit
database storage/concurrency budget: the maximum is 256 MiB of session payload
per source before expiry. Local 100-source pagination load uses 128; ordinary
deployments retain 16 unless their measured campaign justifies an increase.
The preserved GET endpoint retains its fixed 20-candidate contract below.

Operator `source_search_policy` controls source admission without changing serving
ownership. A denied source receives 403 `TRAFFIC_NOT_ADMITTED`; other sources and
ordinary canonical authority remain independent. This is a local canary control;
production traffic admission requires the regional deployment qualification.

`GET /v1/search?q=<query>` is the first public search endpoint. It uses the existing bearer credential. Tenant, generation, and physical-index selection are server-owned; they are not accepted as request parameters.

For each request, the API authenticates the source and resolves at most one PostgreSQL `search_generation` row whose state is `active` and whose seed is complete. No active row returns `200` with `{"items": []}`. The resolved generation ID is retained for the whole request, including visibility validation, so an activation change affects only later requests.

The private adapter queries only that generation's concrete `sp-title-v1-<generation>` index. Candidate production is an analyzed `match` query on `title`. Mandatory filters require the authenticated tenant, `lifecycle=active`, and `searchable=true`. Results sort by `_score` descending and `item_id` ascending. The API then requires exact matching PostgreSQL `visibility_progress` evidence for generation, tenant, item, incarnation, canonical revision, projection revision, and materialization hash. It also confirms that the matching canonical revision and incarnation are still active before returning the item.

The public response is intentionally small:

```json
{
  "items": [
    {"item_id": "item-123", "title": "Example title"}
  ]
}
```

OpenSearch transport errors, missing active indexes, timeouts, and shard failures return `503 SEARCH_UNAVAILABLE`; they never become a successful empty response. Missing or invalid credentials retain the existing `401 AUTHENTICATION_FAILED` response.

The lifecycle migration permits the frozen `active`, `unpublished`, and `tombstoned` values. Canonical create still produces only `unpublished`; Task 5 adds no publish mutation. Only an active materialization is emitted as searchable.

Run all checks with:

```powershell
docker compose up --build -d --wait
docker compose --profile test run --rm tests
./scripts/search-restart.ps1
```

## Task 18 current contract qualification

The preserved GET request accepts exactly one `q` parameter. Unknown filters,
sorts, cursors, limits, fields or tenant/generation selectors and repeated `q` reject
with 400 `INVALID_SEARCH_QUERY`; they are not silently ignored. Length/missing-query
schema failures retain the existing 400 envelope. Input is plain match text, not
an engine query DSL. There is a fixed **20-candidate** window, no cursor, totals or
refill guarantee, and current canonical postfiltering can return fewer results.

Serving additionally compares each title with current canonical metadata. Invalid
candidate types/identities, duplicate hits and oversized responses fail with
503 `SEARCH_UNAVAILABLE`. Mutation/create remains unpublished until atomic
publication or the supported lifecycle `set_visibility(active=true)` transition;
both use canonical durable work and do not acknowledge immediate engine visibility.

The Task 18 continuation reconciles tenant-wide public retrieval with source-owned
canonical reads. A bounded private PostgreSQL serving-proof function checks at most
100 candidate IDs in one query, requires current authenticated tenant/source credentials,
and returns current active canonical/visibility proof plus title. Canonical reads
remain source-scoped. The server-selected generation stays pinned throughout a request.

Analyzer semantics are generation-specific. New generations/compilations default to
version 1.1 (`catalog_text_v2`), with correctly escaped ZWNJ-to-space mapping, NFC,
standard tokenization and the existing digit/Arabic/Persian filters. Space, ZWNJ,
repeated and mixed whitespace behave equivalently. Historical version 1.0 generations
keep their original joining behavior; moving them to 1.1 requires managed rebuild,
catch-up, validation and activation. Rollback retains the target's original semantics.

The following Task 18 continuation adds a separate compiled request to the same
search resource. The GET contract above retains its fixed title semantics.

## Historical title-profile execution — 2026-10-04

This section records the inherited title/identifier slice. The current rich profile
extension above supersedes its statements about missing catalog capabilities;
its retained title artifact and cursor semantics remain supported.

`POST /v1/search` executes the immutable artifact of the server-selected active
managed generation. An unmanaged generation returns `409 COMPILED_PROFILE_REQUIRED`.
Publication of a registry head or activation intent alone does not change serving.
The API verifies the stored plan/artifact binding and pins the generation resource.
Both analyzer/compiler 1.0 and 1.1 retain their own artifact interpretation.
The existing conservative planning policy requires construction, B/C/D and activation
to change this profile. Serving-baseline capture continues to describe the fixed GET
runtime; it does not fabricate compiled-runtime baseline admission.

Example, for a registry with a logical `identifier` bound to `item_id`:

```json
{
  "q": "example",
  "filters": [{"field": "identifier", "operator": "in", "value": ["a", "b"]}],
  "facets": ["identifier"],
  "sort": {"field": "identifier", "direction": "asc"},
  "size": 2
}
```

The closed body admits up to 16 filters and 16 unique facet names. `q` is NFC,
trimmed, nonblank, and at most 256 characters. Body bytes are bounded at 16 KiB before
JSON parsing. Query-string parameters and engine DSL reject. Field names must occur
in the generation's compiled capability. Current registry schema 1.0 supports
weighted analyzed `title` and optional weighted exact `item_id`; only `item_id` may
filter, facet or sort. String `equals`, bounded string-list `in`, and strict boolean
`exists` compile deterministically. Numeric/range fields and richer entities remain
unimplemented P1 requirements. An `exists` boolean is not a boolean-valued catalog field.

Default order is score descending, item ID ascending. Configured identifier order
supports ascending/descending. Size defaults and maximum come from the artifact
(1–100). Text, offer and inventory sorts are not advertised.

The runtime opens one [OpenSearch PIT](https://docs.opensearch.org/latest/api-reference/search-apis/point-in-time-api/),
exhausts it with deterministic `search_after` in 100-candidate batches, then closes
only that PIT. Admission is at most 1,000 complete candidates. Overflow returns
`429 SEARCH_ADMISSION_LIMIT`, never a truncated successful total. Partial shards,
timeouts, malformed identity/revision/order evidence and transport errors return
`503 SEARCH_UNAVAILABLE`. Canonical verification uses bounded batches of the existing
private tenant-wide proof function under one PostgreSQL repeatable-read snapshot.
It excludes unpublished, deleted, invisible and stale candidates before counting.

`items`, `item_total`, `total_relation=exact`, `total_scope=canonical_verified_pit_matches`
and `total_unit=item` describe this complete admitted and verified snapshot.
`facets` contains count-descending/value-ascending buckets, limited by the artifact.
Each `facet_metadata` entry states item unit, snapshot scope, `relation=eq` for each
bucket count, and `complete=false` if the value enumeration exceeds its configured
window. Eligible item counts are exact; bucket enumeration completeness is separate.
The response also returns `generation_id`, `compiled_semantic_digest` and `next_cursor`.
Facet values currently are identifiers, with one count per distinct eligible item.
Multi-entity, offer and grouping facet semantics remain blocked in the capability matrix.

For continuation, repeat the same body with `cursor=next_cursor`. The opaque HMAC
token contains random session identity and authenticated page position; engine PIT,
query and index payloads are private. A source-private immutable PostgreSQL session
stores the complete ordered proof candidates (at most 2 MiB in database JSON text).
It binds tenant/source/principal/credential version, normalized request, generation
ID/version/epoch and compiled digest. Page replay is deterministic and allocates no
additional session rows. All cached candidates undergo current canonical verification
on every continuation. Canonical changes invalidate the session with
`409 SEARCH_CURSOR_STALE`; new items outside its original PIT do not enter its pages.

Sessions expire 120 seconds after the initial snapshot begins; expiry returns
`410 SEARCH_CURSOR_EXPIRED`. Changed queries, filters, facets, sort or size reject
with `400 SEARCH_CURSOR_MISMATCH`; malformed/foreign cursors use `400 INVALID_SEARCH_CURSOR`.
Serving changes invalidate continuations with `409 SEARCH_CURSOR_STALE`, including
an activation followed by rollback to the same generation. A read-committed,
source-serialized quota admits at most 16 live sessions per source; excess returns
`429 SEARCH_CURSOR_LIMIT`. A scan exceeding its lifetime returns `429 SEARCH_DEADLINE`.
Expired rows are reclaimed when that source creates another session. Generation or
source removal cascades only this ephemeral state. Cursor replay after missing state
does not restart or manufacture a successful empty page.

The finite admitted ungrouped profile is explicit. Required richer catalog,
same-offer correlation, grouped/offset profiles and complete richer-profile parity
remain P1 blockers in the [Task 18 matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md).

## Shared admission budgets (schema 0057)

GET and POST reserve the same database-fenced tenant/global search budget across
all API replicas. Operator-only `search_budget_policy` defaults to 100 requests/s
per tenant and 1,000 globally, with one second of token-bucket burst, 16 simultaneous
tenant reservations and 256 globally. All sources of a tenant share its allowance.
Runtime roles cannot inspect leases or alter policy; only narrow authenticated
acquire/release functions are executable by the app. Capacity/rate exhaustion
returns retryable `429 SEARCH_RATE_OR_CONCURRENCY_LIMIT`; source canary exclusion
still returns 403 before reservation. Database unavailability closes admission.

A completed or failed request releases its source-private reservation. Abrupt process
loss retains it conservatively until the five-minute database-clock expiry; the next
acquisition purges expired reservations under the global fence. Token consumption
persists after completion, so adding replicas does not increase a tenant's rate.
A cooperative 30-second request deadline is checked between bounded engine calls and
canonical proof pages and before returning; an in-flight dependency call may run to
its own five-second timeout before the deadline is observed. Deployment resource,
pool and dependency bounds remain necessary. Policies can be reduced for a pilot;
raising them requires a measured provider capacity/fairness campaign.

Each admitted API search now retains one bounded pooled connection through its
admission, canonical/PIT/cursor work and release. Admission still commits before
engine I/O; presentation/cursor storage and release use separate source-fenced
transactions. Holding the pool slot prevents new admissions from starving searches
that already own durable reservations, and avoids repeated pool checkout/ping work.
Canonical mutations retain the existing explicit shared-transaction rule. One-slot
concurrency, committed acquisition, fresh transaction context, cursor fences and
lease release are verified together with the richer query regressions.
