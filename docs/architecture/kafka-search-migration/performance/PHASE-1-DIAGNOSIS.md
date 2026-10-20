# Phase 1 — search latency diagnosis

Date: 18 October 2026. Scope: diagnosis and implementation planning only. No Phase 2 optimization, architecture change, schema change, cutover or final qualification campaign.

Evidence root: [phase-1](../evidence/phase-1/). Reproduce analysis with `.venv/bin/python -m qualification.kafka.phase1_analyze`. Original matrix, failures and preliminary two-process trial remain under [T14](../evidence/T14/). New measurements are **diagnostics**, not replacement capacity or SLO qualification results.

## A. Executive Finding

The indexed architecture removed full-catalog PostgreSQL verification from serving. The remaining path is still chatty: a normal first search executes **15 application SQL statements without a retained cursor, 20 with one, 18 on an ordinary continuation, and 2 on release**. Two independent authenticated control transactions fence engine I/O; a complete two-page operation plus release executes **40 application statements and five transactions/checkouts**. Warm pool pre-pings and transaction protocol operations are additional, as explained below.

Measured concurrency amplification occurs in control-plane round trips, pool queueing and application scheduling. It is **not explained by a large canonical query or connections held across OpenSearch**. Increasing one process's pool alone removes much queueing without reliably improving complete-operation latency. Holding the total connection budget at five while using two processes improves execution in the controlled samples. Process execution concurrency therefore matters independently of connection count. Pool contention is a contributor and amplifier, not a sufficient root-cause explanation.

The full timeline reproduced multi-second operations. A 2,884.6ms pagination operation consists of a 1,709.6ms first-page server request, 1,090.9ms continuation and 59.8ms release, plus client/network/validation overhead. Its first page contains 858.3ms pure pool queue wait and 537.0ms SQL round trips; OpenSearch reports only 20ms of search-engine `took` across its search calls. These intervals are nested and must not be added indiscriminately.

Historical clean-run stalls remain real. The 2,988ms one-user event and 2.1–2.6s burst were correlated to server logs but lack the new detailed timeline/resource probes. Their exact mechanism is **not proven** by the new contention reproduction. Earlier transaction-completion stalls belong to a different image and must not be relabeled as current commit-path failures.

<!-- MEASURED-TABLES -->

Initial full-timeline 5K samples (30/30/60s; logical operation milliseconds):

|Run|Users|Attempts|Correct|p50|p95|p99|
|---|---|---|---|---|---|---|
|a-u1-r1|1|27|27|121.2|246.1|339.4|
|a-u5|5|122|122|154.6|471.5|582.9|
|a-u15|15|409|409|1,094.2|2,310.1|2,662.5|

The separate light and process/pool tables in G prevent confusing detailed diagnostics with the old clean capacity matrix. All 15-user results below still fail the frozen gates.

<!-- /MEASURED-TABLES -->

## B. Environment Verification

- Starting Git revision: `1ce46714f4adfae4e709f2accf3020359f1a3a9c`; clean worktree before Phase 1. Production `src/`, migrations, dependency lock and Compose defaults remain unchanged.
- Frozen image: `sha256:c11c3d5b4d5dfa2be9fac8b7b74f27a8b8d91badf07cf172674649822d9003c7`. Every campaign checks all paths in the existing [source manifest](../evidence/T03/image81/source-manifest.json) against current bytes and verifies the actual API container image. Diagnostic modules are separately mounted and checksummed in each run's `result.json`; they are not claimed to be baked into the historical image.
- Schema: `0081`, queried before each run; zero other open client transactions at admission. No migrations, `ANALYZE`, statistics reset, retention collection or catalog changes in Phase 1.
- Host inventory verifies Ryzen 5 3500U, **four physical cores/eight SMT threads**, approximately 33GiB visible memory and Lexar NS100 SSD. Docker: 29.8.1, eight logical CPUs, 25,196,257,280 bytes RAM. Quotas share physical cores and are not reservations.
- Live limits verified via `docker inspect`: API 1.5 CPU/768MiB, PostgreSQL 1.25 CPU/1GiB, OpenSearch 2 CPU/3GiB, Kafka 1 CPU/1.5GiB. API pool maximum is per process with `max_overflow=0`, `pool_timeout=5`, pre-ping enabled. Database reports 64 max connections, 128MiB shared buffers and 8MiB work memory. PostgreSQL 17.9; OpenSearch 3.8.0; Kafka 4.1.2. OpenSearch JVM heap maximum is verified in observer node statistics, approximately 1GiB.
- Exact installed runtime packages: SQLAlchemy 2.0.52, Psycopg 3.3.5, FastAPI 0.141.1, Starlette 1.6.0, AnyIO 4.15.1, HTTPX 0.28.1, Uvicorn 0.52.4; Python image 3.12.13. Startup `phase1_identity` records actual PIDs and pool allocations.
- Three retained synthetic 5,000-product tenants; same fixture state, frozen targets, five cases and one-second post-operation think time. Workers, independent correctness audits and all other test services are stopped. Only retained PostgreSQL/OpenSearch/Kafka run between experiments.
- Driver: 0.5 CPU/512MiB except the explicitly labeled 1-CPU test. Observer: 0.25 CPU/256MiB in controlled runs; first one-user retry used the previous 0.125 CPU/128MiB overlay. Host sampler periodically reads `/proc` and cgroup counters. These costs and startup differences are declared, not silently mixed with the clean historical matrix.
- A first setup attempt (`a-u1`) exceeded the observer's 45s import allowance **before load started**. The stopped API and failed report are retained. The retry (`a-u1-r1`) completed; later startup allowance is 120s.

## C. Search Request Timeline

### Source-level call graph

```text
main.lifespan
  Settings -> database.build_engine (one QueuePool/process)
           -> OpenSearch (one persistent HTTPX Client/process)
RequestTelemetry -> HttpBoundary (bounded body, server request UUID)
  -> ApiRoleBoundary -> FastAPI validation + HTTPBearer
  -> canonical_acceptance.api.authenticate [sync dependency dispatched by AnyIO]
       -> tenancy.authentication.verify_bearer (JWT/claims locally)
  -> search.api.profile_search [sync handler dispatched by AnyIO]
       -> indexed.run -> execution_deadline + indexed._budget
          -> authenticated_transaction(compact=True), initial transaction
             -> measured_connect -> QueuePool + pre-ping -> BEGIN
             -> authenticate_source_context (live source authority + SET LOCAL context)
             -> indexed._authority (generation, suppression, source rollout)
             -> compiled_index_construction._verify_plan_binding
             -> compiled_index_construction._load_artifact
                -> lexical_registry_compilation_store.load_verified
                   -> _verify_registry -> reconstruct_normalized + digest
                   -> _compiled_registry_digest [existing pure-compilation LRU]
                   -> _response [Pydantic artifact validation + digest]
             -> profile.compile_query -> catalog_profile.clauses
             -> clock_timestamp, optional cursor/session/boundary/group restore
             -> acquire_search_budget -> COMMIT -> pool checkin
          -> freeze_time + tenant/security predicates
          -> PIT create (first page) -> indexed._json -> OpenSearch.request
             -> persistent HTTPX Client -> engine search -> bounded JSON parse
          -> profile._parse_page + total validation
          -> indexed._facets [bounded batched composite enumeration]
             [grouping additionally _group_totals/_group_page in OpenSearch]
          -> selected_offer / indexed response assembly
          -> authenticated_transaction(compact=True), final transaction
             -> live source auth + _authority again -> generation/security fence
             -> database expiry check
             -> optional cursor quota/advisory lock/session/boundary/group writes
             -> release_search_budget -> COMMIT -> pool checkin
          -> mark budget released only after successful commit
          -> ProfileSearchResponse construction
          -> finally: close newly unretained PIT
       -> _budget failure cleanup (separate authenticated transaction if needed)
  -> FastAPI response validation/serialization -> ASGI response -> telemetry cleanup
Required separate release HTTP:
  same JWT dependency -> search.api.close_search_cursor -> indexed.release
    decode/HMAC -> authenticated transaction -> owned session DELETE RETURNING pit
    COMMIT/checkin -> OpenSearch PIT close -> 204 -> response cleanup
```

Relevant source anchors: `main.py:32`, `infrastructure/telemetry.py:69`, `infrastructure/http_boundary.py:14`, `canonical_acceptance/api.py:31`, `tenancy/authentication.py:30,80`, `infrastructure/database.py:61`, `search/api.py:53`, `search/indexed.py:468,483`, `configuration/compiled_index_construction.py:50,77`, `configuration/lexical_registry_compilation_store.py:135`, `search/profile.py:41,318`, `infrastructure/opensearch.py:26,142`. Line numbers refer to the frozen source; names are the authoritative lookup keys.

The GET branch is `search.api.lexical_search -> indexed.lexical`: local normalization, initial compact auth + generation/suppression/rollout + budget, **one title-search engine request**, result validation, final compact auth + generation/security comparison + budget release. Source count: ten application statements/two transactions with a generation; six/one when no generation exists. It does not load the profile artifact, construct product proofs or persist a cursor. GET and grouped POST paths were reviewed; the diagnostic load times ordinary ungrouped POST, not those additional variants.

### Timing boundaries

- Driver monotonic scheduled time is the end of the preceding logical operation plus one second; first scheduling anchor is the shared load-window start. Actual operation start occurs after each client's construction. UTC anchors and HTTP offsets correlate clocks; **monotonic values from different processes are not subtracted**. Clock synchronization/network one-way latency is not assumed.
- `Timeline` begins when the ASGI request enters the application, not when the socket reaches the kernel. Uvicorn/socket admission before ASGI is part of the client-minus-server residual; exact network/admission separation remains unavailable. Public budget admission is the measured `acquire_search_budget` statement, which occurs late in the initial transaction.
- `pool_queue_get` measures the installed QueuePool queue's actual `get`, including fast nonblocking attempts. `checkout_including_pre_ping` wraps `Engine.connect`: queue wait **plus** liveness ping and any new connection/setup. They are nested, not additive. Original `pool_waiting_checkout` classifies saturation at acquisition start and includes its subsequent checkout work; it is not the same boundary as pure queue time.
- `sql` spans begin before cursor execution and end after the DBAPI call; they include client/runtime/network wait, first-statement implicit transaction start, and instrumentation dispatch. They do not equal server CPU. Row counts are DBAPI affected/returned counts before application materialization.
- `connection_hold` is checkout-event to checkin-event, excluding preceding pre-ping. `transaction_body_until_commit` starts at SQLAlchemy begin event and ends at commit event; analysis pairs it with DBAPI commit completion for `transaction_including_commit`. Original `transaction_body_ms` instead starts **after source authentication**; original `transaction_finish_ms` includes commit/rollback plus pool return. DBAPI rollback on an already-idle connection need not send SQL.
- OpenSearch wrapper covers the whole adapter call, response receipt and diagnostic extraction of `took`. Search-engine `took` omits client queuing, network, PIT operations and Python response handling. Their difference is a residual, **not measured network latency**. Facet and thread-work spans contain child SQL/HTTP/parse spans.
- Per-thread CPU clock measures executing CPU in the synchronous callable, not its elapsed waiting. Thread dispatch includes scheduling/limiter/GIL/OS delay. Runtime heartbeat measures observed event-loop wake-up lateness; it cannot distinguish a blocking callback, interpreter contention or OS scheduling alone.
- Result construction is measured partly by parse/offer spans and thread CPU. Validation/serialization, logging, dispatch and send are in an explicitly **unattributed outside-database/engine residual**; there is no invented serialization-only number. Response-start and completed-body markers bound actual ASGI response emission. A complete logical operation includes every page, assertions and required public release, excluding think time.
- All event lists are capped at 256; overflow counts are retained. No parameters, JWTs, PIT IDs, request/result bodies or customer secrets are logged. SQL fingerprints strip literals and bind names. Full traces and aggregate phases are joined by server-generated request UUID.

The generated evidence tables and representative outlier below use interval unions to avoid double-counting. Percentiles are computed independently and **must never be summed**. A p99 from tens of observations is effectively an extreme order statistic, not a stable tail estimate.

<!-- TIMING-TABLES -->

Measured **first-page** server stages, sums per request, milliseconds. Samples: 27 / 122 / 409 requests. The first one-user retry predates the pure queue hook, so that cell is unavailable, not zero.

|Stage (overlap applies)|1 user p50 / p95|5 users p50 / p95|15 users p50 / p95|15 users p99|
|---|---|---|---|---|
|ASGI elapsed|98.0 / 122.0|111.8 / 290.6|805.2 / 1,639.1|2,088.2|
|Cursor SQL round trips|28.4 / 44.9|37.8 / 133.7|323.1 / 622.1|735.2|
|Pure QueuePool queue|— / —|0.0 / 0.1|115.1 / 658.4|930.4|
|Engine.connect including ping|2.4 / 4.0|3.5 / 20.0|154.6 / 700.3|979.4|
|Connection hold|53.8 / 78.8|65.8 / 175.3|373.6 / 714.8|833.0|
|Transaction including commit|52.9 / 77.9|65.0 / 174.6|372.9 / 713.9|832.0|
|DBAPI commits|6.6 / 10.0|8.8 / 21.9|27.9 / 79.6|105.3|
|Artifact load + typed integrity|8.3 / 14.2|8.6 / 30.6|34.5 / 98.2|202.8|
|Query construction|0.3 / 0.5|0.3 / 0.5|0.3 / 0.7|18.4|
|Engine adapter|22.0 / 45.1|23.9 / 80.3|89.7 / 299.6|471.3|
|Search-engine took|6.0 / 18.0|6.0 / 21.0|7.0 / 26.0|36.0|
|Thread dispatch|1.2 / 2.2|1.5 / 8.7|18.3 / 91.4|163.6|
|Synchronous thread CPU|51.6 / 59.5|51.9 / 77.1|71.8 / 100.5|120.6|
|Held outside SQL/completion|18.2 / 21.8|18.5 / 29.7|21.3 / 54.0|122.6|
|Outside database/engine residual|10.3 / 12.4|11.7 / 32.3|65.6 / 202.3|258.6|

15-user request classes (p95 ms; independent percentiles):

|Class|n|ASGI|SQL|Queue|Hold|Adapter|Observed SQL-count frequencies|
|---|---|---|---|---|---|---|---|
|first_search|409|1,639.1|622.1|658.4|714.8|299.6|{"15": 104, "20": 305}|
|continuation|59|1,410.0|502.6|581.8|554.0|224.8|{"18": 59}|
|release|305|607.6|93.7|333.6|134.7|71.9|{"2": 305}|

<!-- /TIMING-TABLES -->

## D. PostgreSQL Query Inventory

Counts below are successful **application-visible SQLAlchemy cursor executions**, not internal statements executed inside PL/pgSQL functions. Grouped cursor persistence uses additional statements/executemany and is excluded from these ordinary ungrouped counts.

|Operation|Initial transaction|Final transaction|Statements|Transactions/checkouts|
|---|---:|---:|---:|---:|
|First page, no retained cursor|9|6|15|2|
|First page, new cursor|9|11|20|2|
|Continuation, next boundary inserted|11|7|18|2|
|Continuation, terminal page|11|6|17|2|
|Continuation, replayed existing boundary|11|8|19|2|
|Cursor release|2|—|2|1|
|Identifier logical operation|9|6|15|2|
|Moderate/broad/facets + release|9|11 + release 2|22|3|
|Two pages + release (timed pagination case)|9 + 11|11 + 7 + release 2|40|5|

Each warm checkout also performs driver-level **autocommit `SELECT 1` pre-ping**, bypassing SQLAlchemy cursor events. Fresh pool connections skip ping. Psycopg implicitly starts transactions and completes them with COMMIT; these protocol operations are outside the statement counts and measured separately. `dbapi_wait_count` is **not** query count: it also includes no-I/O generator operations such as autocommit changes and idle rollback. Exact wire/protocol packet counts were not captured and are not fabricated.

### Inventory, lifetime and reuse decisions

|Group|First/continuation/release count|Scope/purpose|Mutable or immutable; Phase 2 decision|
|---|---|---|---|
|`authenticate_source_context`|2 / 2 / 1|First statement in each compact transaction establishes tenant/source/principal/credential GUCs and validates current registration under invoker security.|Mutable authority; keep fresh. Its function performs four context settings plus a source-registration EXISTS. Do not cache credential validity or collapse initial/final revocation checks into one old result.|
|Active `search_generation`|2 / 2 / 0|Initial index/binding selection; final version/epoch/compiled-digest fence.|Mutable serving pointer. Preserve both temporal observations. Consolidate with other authority reads, never TTL-cache the active pointer.|
|`indexed_search_security`|2 / 2 / 0|Initial suppression terms; final exact suppression comparison.|Mutable security; immediate changes must fail closed. Consolidate reads, not stale-cache them.|
|`source_search_policy`|2 / 2 / 0|Initial and final rollout/admission policy checks.|Mutable source authority; same restriction.|
|`generation_plan`|1 / 1 / 0|Exact generation-plan provenance tuple comparison in initial transaction.|Binding fields are candidates for verified immutable reuse; plan's mutable lifecycle fields are not. Prove database immutability and retain all binding fields.|
|`lexical_registry_compilation`|1 / 1 / 0|Load exact artifact and compilation identity, version and digest.|Immutable-contract candidate, currently fetched/validated/hashed each request. Existing pure-compilation LRU does not cache these row reads.|
|`lexical_registry_revision`|1 / 1 / 0|Reconstruct normalized input, validate stored semantic digest and canonical compiler output.|Immutable-contract candidate. Integrity and corrupt-artifact rejection are obligations, not redundant checks to delete.|
|Clock now / expiry|2 / 2 / 0|Initial DB clock freezes snapshot validity; final DB-clock expiry fence.|Mutable time; combine with required metadata/cursor queries. Preserve database-time and fixed-expiry semantics.|
|`acquire_search_budget`|1 / 1 / 0|Last initial statement reserves rate/concurrency budget.|Mutable shared state. Internally validates source, locks singleton policy then tenant budget, expires old leases, checks capacities, updates tokens and inserts a lease. Shared lock persists through commit; function call is not a single internal table read.|
|`release_search_budget`|1 / 1 / 0|Last successful final statement; owner-scoped idempotent lease release.|Required mutable cleanup; retain commit-ack/failure cleanup semantics. Internal scoped DELETE; combine with final control/cursor work if proven equivalent.|
|Cursor session + boundary restore|0 / 2 / 0|Initial transaction reads owner-scoped session/expiry/provenance/hash then requested boundary.|Mutable owner/resource state. Required per continuation; preserve replay, fixed expiry and RLS. Grouped paths additionally load prior group keys.|
|Scoped advisory transaction lock|1 when new cursor / 0 / 0|Final transaction serializes quota/reservation for the tenant+source.|Mutable concurrency invariant. Hold is currently extended across cleanup/count/inserts/release/commit; consolidate its critical section.|
|Expired-session DELETE|1 when new cursor / 0 / 0|Final transaction opportunistic cleanup, constrained by forced owner/source RLS.|Mutable maintenance; evaluate batching only with quota/expiry regressions. Worker expiry already exists; removing this blindly can change behavior.|
|`indexed_cursor_count`|1 when new cursor / 0 / 0|Final transaction current source count across indexed, legacy and exact-snapshot cursors, all credentials.|Security-definer narrowly scoped helper revalidates live source; do not replace with an owner-only cache/count.|
|Session INSERT|1 when new cursor / 0 / 0|Persist owner, generation binding, request/security hashes, PIT and fixed lifetime.|Required durable ownership. No result bodies/canonical product snapshots.|
|Boundary INSERT / replay SELECT|1 when more / 1 or 2 when more / 0|Persist next `search_after` boundary, verify conflict replay exactly.|Required mutable replay consistency; can be one scoped database function without changing token/API semantics.|
|Session DELETE RETURNING PIT|0 / 0 / 1|Release transaction deletes only accessible owned session; children cascade.|Required resource/ownership operation. Engine close occurs after SQL commit/checkin.|

The final authority/expiry/cursor work happens **after engine results are available** and delays response completion. It is not gratuitous: it prevents serving through mid-request revocation, suppression or generation changes and persists cursor ownership. Optimize round trips and lock duration while retaining those checks.

Six read-only `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans ran as `search_app` after the same compact tenant authentication, not as a bypassing administrator. Server execution 0.063–0.278ms; planning 0.351–1.184ms. Reads were shared-buffer hits, zero shared-block reads; small generation table used a cheap sequential scan, other metadata used indexes. These are representative warm plans, not concurrent server CPU profiles or an excuse to change indexes. Volatile budget functions and cursor DML were not executed again under EXPLAIN, avoiding side effects. Per-fingerprint counts, returned/affected rows and p50/p95/p99 are in `analysis.json` and the generated inventory table.

**Zero normal request-time canonical verification:** all captured statements are control/cursor metadata above. No `canonical_item`, catalog dependency reconstruction, candidate-proof functions, full-result snapshot rebuild or canonical facet aggregation appeared in serving SQL. Canonical/materialization oracle reads occur in the driver **before timing**; worker-side canonical reads are outside the request path. Self-reported zero counters alone are not the evidence: source inspection and captured SQL agree.

<!-- SQL-TABLES -->

Fingerprint inventory for full A/u15, all first/continuation/release requests combined. SQL strings and full returned/affected row-count frequencies are retained in `analysis.json`; this table gives observed row-count values. These are client elapsed ms, not server plan execution.

|Statement group|Fingerprint|Executions|p50|p95|p99|Rows observed|
|---|---|---|---|---|---|---|
|authenticate_source_context(?,?,?,?)|`f798dd69b72b9c2a`|1241|21.5|74.2|118.2|1|
|search_generation|`1821b6d78273e85a`|936|11.7|46.2|74.7|1|
|suppressed_items indexed_search_security|`6fd910299f9c00ac`|936|9.3|43.9|82.6|0|
|admitted source_search_policy|`ad4db18877193583`|936|9.0|46.1|69.5|1|
|generation_plan|`cb25d3e032307c2b`|468|12.3|52.3|86.2|1|
|lexical_registry_compilation|`6459fb67d3bb598c`|468|12.0|47.5|79.3|1|
|lexical_registry_revision|`e3ccc4dbbf265fee`|468|11.6|46.3|76.5|1|
|clock_timestamp()|`2461f8bb8070d8f1`|468|9.3|44.0|80.4|1|
|acquire_search_budget()|`9da45359a6ff85c2`|468|11.8|60.2|125.5|1|
|clock_timestamp()<?|`4c751da2c9efdc8b`|468|8.8|43.6|70.7|1|
|pg_advisory_xact_lock(hashtextextended(?,0))|`23b44fbfefac1922`|305|10.5|77.5|134.4|1|
|DELETE indexed_search_session|`bf6a35f4166988e8`|305|9.5|43.2|74.0|0|
|indexed_cursor_count()|`8a543c64313efa9f`|305|10.3|43.3|64.5|1|
|INSERT indexed_search_session|`140e643f3c53c209`|305|9.5|46.0|71.7|1|
|INSERT indexed_search_boundary|`d36953f209d6ebfe`|364|9.2|46.3|77.5|1|
|release_search_budget(CAST(? AS uuid))|`4ff0e7ad2c351834`|468|8.2|42.8|81.8|1|
|DELETE indexed_search_session|`9e0c517bfb5e5cf7`|305|10.0|40.5|78.0|1|
|*,expires_at>clock_timestamp() AS live indexed_search_session|`48707e6f8945c7ca`|59|11.8|62.3|74.5|1|
|boundary indexed_search_boundary|`81406645bfba73f0`|59|11.0|48.6|79.1|1|

<!-- /SQL-TABLES -->

## E. Database Connection Occupancy

Full traces measure both queue time and checkout hold. The initial connection covers live authentication, metadata reads, typed/hash reconstruction and query compilation through admission commit. The final connection covers current authority/expiry and optional cursor persistence through release commit. A third authenticated transaction is exceptional budget cleanup when the final transaction fails. Ordinary release has one connection.

All fully traced requests show **zero overlap of connection hold with OpenSearch calls**. The existing architecture already fixed the most dangerous connection-across-engine-I/O pattern; Phase 2 must preserve it. Remaining held time outside cursor SQL and DBAPI completion is local processing/result decoding/SQLAlchemy lifecycle/scheduling, not evidence of hidden engine I/O.

Mean busy connections are obtained from the sum of checkout-to-checkin interval durations divided by the active operation wall window; this is checkout-event hold occupancy, not a sum of per-request percentiles. It excludes pre-ping slot reservation and untraced readiness checks, so it is a lower bound on complete pool-slot occupancy. A full pool can have many waiters in bursts even while its whole-run mean occupancy is below five. Acquisitions before slots exist include cold connections/pre-ping; they must not all be called queue wait. Overflow is configured at zero and actual startup pool sizes/observed backend counts are retained.

The five-to-ten connection intervention sharply reduces pool wait but does not reliably improve end-to-end latency. Longer client-observed SQL waits, interpreter scheduling and shared cursor/admission locks move the queue elsewhere. `pg_stat_activity` frequently samples **idle in transaction / ClientRead**, with occasional advisory/transaction/tuple/WAL waits. ClientRead means the server is waiting for the next client message; it does not identify whether that client is computing, descheduled or waiting for the GIL. Polling is approximately 250ms and cannot reconstruct every request's backend execution. Therefore SQL wall time is not attributed wholly to PostgreSQL execution.

No permanent pool changes were made. Recommendation: remove redundant exchanges/hold amplification first; do not ship pool=10 as the sole remedy.

<!-- OCCUPANCY-TABLES -->

|Run|Pools|Peak open app backends sampled|Mean held connections|Mean waiting (light estimate)|Checkout p95 ms|Hold p95 ms|Commit p95 ms|Blocked backend samples|
|---|---|---|---|---|---|---|---|---|
|a-u15|5|5|3.3|2.1|699.1|704.0|76.0|16|
|b-u15|10|10|4.6|0.1|127.9|954.0|102.9|40|
|c-u15|2+3|5|2.6|1.1|370.4|525.6|61.7|9|
|d-u15|5+5|10|3.2|0.2|178.7|814.4|79.5|32|
|a-light|5|5|3.4|2.2|685.6|718.4|76.1|14|
|b-light|10|10|4.4|0.1|164.0|914.8|101.6|26|
|c-light|2+3|5|1.6|0.6|242.8|238.9|34.8|2|
|d-light|5+5|10|2.6|0.1|94.5|521.5|69.0|10|

Hold/checkout/commit percentiles here pool **all search HTTP requests** (first and continuation), not releases. Mean hold/wait includes release requests across the active-operation window. Peak backend sessions include idle connections; they are not counts of concurrently executing SQL. Sampling may miss peaks. Light waiting aggregates include acquisition overhead in the saturated subset; full traces directly measure queue get. Initial/final transactions and idle rollback remain separately visible in raw traces.

<!-- /OCCUPANCY-TABLES -->

## F. Slowest 1% Investigation

[Historical outliers](../evidence/phase-1/historical-outliers.json) retain the clean 5K/u1 2,988ms operation, 5K/u15 2,204/2,105ms operations, and 50K/u5 2,609/2,119/2,099ms burst. Their HTTP components and original request UUIDs remain intact. The clean samples have no driver scheduling timestamps or per-statement traces, so their exact allocation to SQL, commit, OS scheduling, engine or pre-ASGI admission remains unknown.

[Older stage outliers](../evidence/phase-1/historical-stage-outliers.json) include a 3,056ms server request with 2,872ms transaction-finish time. Its image is **ff27f1e…**, not c11c3d5. That interval includes transaction completion and pool return and cannot retroactively be called a current measured slow COMMIT. No shared cause is established merely by temporal proximity.

New detailed traces repeatedly reproduce 2–3-second logical operations and individual slow requests under bounded 5K/u15 load. `analysis.json` retains the ten slowest operations **per run**, every HTTP request and correlated timeline, tenant, query type, UTC start, driver lateness, SQL/queue/hold/engine/CPU/cursor spans and nearest resource sample. The representative 2,884.6ms operation is `pilot-focused-20261015-khaneh`, pagination, 18 October 2026 12:53:53.637 UTC (16:23:53.637 Tehran); driver scheduling lateness 0.518ms.

Representative first-page UUID `57f287d0-f226-47af-aa48-c78212eb178a`:

|Mutually exclusive critical-path allocation|ms|
|---|---:|
|Acquisition outside checkout hold, including queue/pre-ping (interval union)|870.9|
|Checked-out connection hold, across two transactions|609.4|
|OpenSearch adapter calls outside connection ownership|167.4|
|Remaining ASGI/framework/Python/send time, interval-union residual|61.9|
|Server request elapsed|1,709.6|

Nested detail: queue 858.3ms; SQL 537.0ms; commits 51.5ms; held time outside SQL/commit/rollback 20.6ms; synchronous thread CPU 95.5ms; engine search `took` totals 20ms. These nested values explain the allocation but **do not add to the 1,709.6ms total**. Its final connection acquisition starts at 482.5ms and completes after an 858.2ms queue interval; the final fence/cursor transaction then retains the connection about 334.5ms. A following continuation has 305.8ms pure queue time, 517.0ms SQL round trips and 104.6ms engine-adapter elapsed. Release remains part of the logical operation (59.8ms server time).

This establishes an actual repeated contention/scheduling stall mechanism. It does not establish that every old 2–3s burst has that cause. Remaining targeted experiment: retain a bounded, low-cost slow-request ring with backend PID, actual SQL protocol/commit boundaries, cgroup deltas and host/VM scheduler timestamps, triggered when a current request exceeds 1s under the lighter tracer. A quiet-window repeat should distinguish client runnable delay from server wait. Do not rerun the full 50K/mixed/30-minute campaign just to seek an old rare event.

<!-- OUTLIER-TABLES -->

Recurring slow operations, not just one coincident event. Stage sums below span distinct HTTP requests of the logical operation; SQL/hold/CPU remain nested within one another. UTC date is 18 October 2026; dataset 5K/tenant and 15 total VUs throughout.

|Run|Tenant suffix|Case|UTC start|Operation ms|Driver late ms|Queue ms|Hold ms|SQL ms|Adapter ms|Sync CPU ms|
|---|---|---|---|---|---|---|---|---|---|---|
|a-u15|khaneh|pagination|12:53:53.637|2,884.6|0.5|1,164.1|1,188.6|1,060.9|278.9|179.9|
|a-u15|pars|pagination|12:53:53.593|2,830.2|1.7|722.3|1,054.2|923.8|744.7|380.0|
|a-u15|pars|pagination|12:53:53.437|2,815.8|0.2|978.7|1,156.3|962.5|258.4|199.5|
|b-u15|aria|pagination|12:55:24.130|4,173.3|0.1|0.2|1,886.6|1,607.2|1,956.7|217.6|
|b-u15|aria|pagination|12:55:24.261|3,966.1|0.2|346.1|1,764.1|1,494.5|1,363.9|264.0|
|b-u15|pars|pagination|12:55:24.268|3,756.6|0.2|41.6|1,698.8|1,504.1|1,392.2|274.7|
|c-u15|khaneh|pagination|12:57:21.699|3,057.3|3,199.1|266.1|845.8|704.0|477.3|291.0|
|c-u15|pars|pagination|12:57:46.427|2,398.2|0.2|470.4|1,231.9|908.8|445.5|185.9|
|c-u15|pars|pagination|12:58:13.959|2,369.1|5.2|446.9|1,109.3|911.7|624.6|181.0|
|d-u15|khaneh|pagination|12:59:40.097|2,714.3|0.1|116.4|1,435.2|1,115.6|553.2|207.9|
|d-u15|aria|pagination|12:59:40.168|2,693.7|0.1|19.9|1,761.4|1,533.7|493.3|205.6|
|d-u15|khaneh|pagination|12:59:33.302|2,352.0|3.1|194.3|1,277.7|1,044.1|438.2|205.4|

Each row retains full UUIDs, per-page HTTP intervals, cursor/release timings and a nearest host-pressure snapshot in `analysis.json`; nearest sample is context, not proof of instantaneous causality. Exact allocations to client transport or serialization are not invented.

<!-- /OUTLIER-TABLES -->

## G. API Process vs Connection Pool Experiment

A = one process/pool5; B = one process/pool10; C = two independently initialized processes/pools **2+3**, exactly five total; D = two processes/pools5+5. API 1.5 CPU/768MiB is the **one container total** in all cases, not per worker. No overflow. Startup identities verify the allocations and observed app backend counts verify effective connections. The slot allocator fails if a worker restarts unexpectedly, invalidating the trial rather than silently changing allocation.

Full timelines answer detailed attribution; lighter repeats disable monkey-patched timing, per-statement fingerprints and detailed ASGI trace JSON while retaining the application's original opt-in performance counters and the same bounded observer/sampler. They still are diagnostics, not clean release qualification. Within each regime, source image, dataset, queries, target gates and server resource limits are fixed. Short-run p99 values and process load imbalance require caution. C's independent 2/3 pools are not a dynamically shared global pool; its per-process saturation can differ even at the same total budget.

The intervention separates the old confound: C versus A changes process count without increasing connections; B versus A increases connections without changing processes; D versus B changes process count at ten total. Full-trace C improves despite slightly higher whole-host utilization than A; lighter C additionally benefits from lower observed host pressure. Absolute effect sizes are therefore confounded by temporal host variability. The two regimes support **material process execution/scheduling effects** and a measurable but insufficient queue-capacity effect. It does not prove that the GIL alone, rather than all per-process execution/dispatch/client resources together, explains the process benefit.

For Phase 3, retain a two-process candidate under the same total container ceilings and initially compare 2+3 against 5+5 after Phase 2, including connections for workers and the 64-connection server limit. Select a uniform practical production allocation only after replicated quiet-window gates and process-balancing checks; do not promote this diagnostic asymmetric allocator into deployment. No configuration has been adopted in Phase 1.

<!-- PROCESS-TABLES -->

Every controlled run has a 60s workload window, three 5K tenants and identical server ceilings. Full and light are separate measurement regimes, not eight interchangeable replicates.

|Run|Regime|Attempts|Correct|Operation p50 ms|p95 ms|p99 ms|Ops/s|
|---|---|---|---|---|---|---|---|
|a-u15|full|409|409|1,094.2|2,310.1|2,662.5|6.7|
|b-u15|full|390|390|1,143.8|2,319.3|3,516.5|6.3|
|c-u15|full|510|510|529.9|1,615.7|2,074.8|8.4|
|d-u15|full|516|516|455.3|1,819.5|2,128.4|8.4|
|a-light|light|405|405|1,072.6|2,270.7|3,006.8|6.6|
|b-light|light|411|411|1,059.8|2,021.5|2,628.9|6.6|
|c-light|light|628|628|269.7|832.3|1,143.9|10.2|
|d-light|light|577|577|366.0|1,146.3|1,453.2|9.4|

A→B: queue wait decreases, but full-regime median/throughput do not improve; light-regime median/throughput remain nearly unchanged, with a modest p95 improvement. A→C: lower latency at **the same five-connection maximum** in both regimes. B→D: two processes improve typical latency at the same ten-connection maximum. C→D shows no consistent tail benefit from more connections. Whole-host utilization differs (see J), so exact percentages of benefit cannot be assigned solely to process count. The full A vs light A p95 values are similar; today’s slowdown versus the older clean matrix cannot be attributed solely to the detailed tracer.

<!-- /PROCESS-TABLES -->

## H. OpenSearch Contribution

A persistent synchronous HTTPX client is created once per API process and closed at lifespan shutdown. Requests use a five-second timeout and shared connection reuse, not a new client per search. Installed defaults allow 100 connections/20 idle keep-alive connections; 15 users alone do not demonstrate HTTP pool-limit exhaustion. No direct HTTP pool-wait hook was captured, so absence of a limit bottleneck is not a measured zero queue claim.

The engine performs bounded PIT search, exact total and composite facet enumeration, plus PIT close. Source/category facets require an additional empty-tail enumeration for this fixture and are recomputed on each requested page; pagination performs two complete page paths. Engine `took` is generally much smaller than adapter elapsed during slow requests. Node samples record search thread-pool queue/rejections, cumulative query time, JVM heap and GC; these are compared as deltas, not cumulative values presented as per-request costs.

No evidence here establishes a dominant expensive Lucene plan or exhausted OpenSearch CPU/heap. Adapter wall time includes network, client/interpreter scheduling, HTTP handling and response processing. Its contribution grows under contention and is not zero. Separate PIT work and aggregation calls must remain accounted for. Potential future coalescing of hits/facet HTTP exchanges is subordinate to the measured control-plane work and must preserve completeness, byte caps and exact semantics.

<!-- ENGINE-TABLES -->

First-page adapter/search-engine timings are independently distributed sums per request. Node counters cover sampled steady intervals; coarse zero queue snapshots do not exclude brief queues. GC time is cumulative across collector types during the sampled interval, not a single pause.

|Full run|Adapter p50|Adapter p95|Engine took p50|Engine took p95|Queue max sampled|Rejections delta|Heap use range|Node GC time delta ms|
|---|---|---|---|---|---|---|---|---|
|a-u15|89.7|299.6|7.0|26.0|0|0|17–68%|41|
|b-u15|170.6|684.0|7.0|25.0|0|0|15–70%|81|
|c-u15|65.7|251.2|9.0|33.0|0|0|14–71%|100|
|d-u15|64.8|296.2|8.0|33.0|0|0|22–72%|91|

<!-- /ENGINE-TABLES -->

## I. Python Runtime and Concurrency

Authenticated dependencies and endpoints are synchronous `def` functions. Installed FastAPI dispatches them via `run_in_threadpool`; Starlette calls AnyIO `to_thread.run_sync`. Synchronous SQL and OpenSearch I/O run on worker threads, not directly inside an async endpoint. This is source-verified, not an assumption about framework defaults.

AnyIO's observed capacity is 40 tokens per process; at most 15 are sampled borrowed in the single-process experiments. Dispatch delays and loop wake-up lag grow under load, but token exhaustion at 40 is not observed. A borrowed-token snapshot is not a continuous maximum and a long dispatch interval can include interpreter/OS scheduling; it must not be labeled thread-pool starvation solely from elapsed time.

Per-thread CPU, artifact validation spans and the separately labeled CPU-clock profiler quantify Python work. A wall-clock profile would charge socket sleep to functions and misidentify CPU hotspots; the first sampled thread-clock profiler failed sanity checks and is rejected; the corrected single-user sanity probe uses a monotonic `time.process_time` clock with an accounting guard. Its scope is process-inclusive, not an exact concurrent per-request CPU budget. Profiling is explicitly separated from capacity comparisons. Six corrected single-user CPU profiles pass the accounting guard (106–176ms profiled process CPU including profiler overhead). Retained own-time samples are diffuse across driver adaptation, SQLAlchemy execution and diagnostic wrappers; they do not establish one dominant production Python function. Concurrent hotspot attribution remains uncertain. The original pure compiler cache already exists; do not recommend adding a duplicate cache of the same operation.

GC callbacks retain pauses above 1ms. No sampled GC pause establishes the entire seconds-long logical-operation cause; large wall pauses could include scheduling and need corresponding CPU-clock corroboration. Response validation/serialization and logging were not fully separated into individual CPU spans. The residual is reported honestly. Host-level scheduling and a single interpreter's execution concurrency are plausible contributors, not a proven single GIL-only causal chain.

<!-- CPU-TABLES -->

|Run|Borrowed thread tokens max sampled|1s-bin loop lag p95 ms|Loop lag max ms|GC pauses >1ms observed|GC wall pause max ms|
|---|---|---|---|---|---|
|a-u15|15|190.4|273.2|289|199.1|
|b-u15|15|169.0|245.2|329|160.6|
|c-u15|9|111.1|285.9|362|302.3|
|d-u15|8|157.6|616.3|370|410.1|
|a-light|15|129.5|267.3|300|241.0|
|b-light|15|168.8|354.6|308|359.1|
|c-light|8|60.8|254.2|279|263.3|
|d-light|8|96.3|255.8|284|274.3|

Separate corrected single-user process-CPU-clock sample: 6 profiled requests (one in five), with original aggregate phases retaining `phase1_cpu_profile_sample` to correlate profiles to request UUIDs. Only profiles passing nonnegative accounting and the measured process-CPU budget check are included. The process clock includes concurrent interpreter work and profiler overhead; it is not an estimate of unprofiled serving capacity. This table sums own CPU from each profile’s top-30 list and therefore is a **truncated hotspot sample**, not a complete exclusive CPU budget.

|Function location|Function|Calls in retained samples|Own CPU ms summed|
|---|---|---|---|
|~:0|<built-in method builtins.isinstance>|10748|23.6|
|psycopg/_cursor_base.py:275|_maybe_prepare_gen|261|16.6|
|src/search_platform/infrastructure/performance.py:72|record|483|12.1|
|~:0|<method 'get' of 'dict' objects>|5261|11.9|
|psycopg/connection.py:476|wait|173|11.6|
|psycopg/_cursor_base.py:583|_send_query_prepared|26|10.1|
|psycopg/_cursor_base.py:416|_execute_send|80|10.1|
|psycopg/_column.py:61|__getitem__|1492|9.6|
|httpx/_urlparse.py:273|<genexpr>|2354|9.5|
|src/search_platform/search/indexed.py:483|run|11|9.1|
|src/search_platform/infrastructure/database.py:33|wait|173|9.0|
|psycopg/_column.py:20|__init__|746|8.8|
|sqlalchemy/engine/base.py:1852|_exec_single_context|113|8.1|
|<string>:1|_generated_cache_key_traversal|20|8.0|
|~:0|<built-in method builtins.next>|954|7.0|

The first concurrent CPU profiling attempt (`cpu-sample`) produced negative total CPU accounting with a thread-local timer and cross-thread callbacks. All eight such profiles are **rejected**. Its traffic was correct, but its latency/hotspot figures are not used as backend evidence. Raw logs remain preserved; the corrected sanity run uses a monotonic process clock, low concurrency and an accounting guard. Stage-level same-thread CPU intervals in the earlier full traces are unaffected. Fine-grained concurrent CPU attribution remains a follow-up. Failure and correction are diagnostic-only. Costs in the truncated table are not unprofiled function costs.

<!-- /CPU-TABLES -->

## J. Docker and Host Resource Analysis

Host `/proc/stat` totals exclude the extra guest/guest_nice fields to avoid double-counting guest CPU. Cgroup CPU usage is expressed in one-core equivalents. `throttled_usec` and throttled-period fraction describe quota enforcement, **not host CPU utilization**; multi-thread throttled time cannot be read as a percentage of whole-host work. CPU PSI is runnable pressure, not a hardware clock or per-request attribution.

Steady operation windows are selected using driver UTC anchors. Container import, canonical oracle construction and initial provisioning are excluded from steady CPU/pressure conclusions. Resource sample cadence is bounded and contains gaps around Docker command execution; exact submillisecond scheduling is unavailable. The sampler and observer impose common diagnostic overhead. Container CPU counters include diagnostic shell probes; regular readiness health checks also share the API pool. Raw samples retain memory events, I/O counters and CPU/memory/I/O pressure for each service, including Kafka and the driver.

High host runnable pressure is present in the loaded samples even though the API is not continuously consuming its entire 1.5-CPU ceiling. Four cores/eight hardware threads cannot be treated as eight isolated full cores. API quota throttling also occurs; host scheduling pressure and quota exhaustion are separate measured facts. PostgreSQL/OpenSearch average CPU stay below their ceilings in these runs. Idle Kafka still consumes background CPU and sometimes exhausts its quota; temporal coincidence does not prove that Kafka causes search outliers.

The host has pre-existing swap occupancy, but timed page-in/out activity, memory PSI and SSD busy time are small in these samples. Average block-device read/write await is a whole-window aggregate and does not exclude individual tail I/O. No container OOM/pressure event is inferred from memory allocation alone. OpenSearch heap/GC observations use node stats; PostgreSQL aggregate cgroup CPU includes its diagnostic shell probes and does not identify an individual backend's CPU.

An initial unprivileged `ps` ran in a process namespace and could not inventory host activity. A separately authorized host view showed Docker's QEMU VM and desktop processes; CPU percentages there are lifetime averages, not interval samples. Therefore unrelated host activity is a known confound and is not falsely quantified as a current workload cause. Frequency snapshots are retained but do not prove thermal throttling. Reliable temperature/throttle counters were unavailable; no thermal diagnosis or hardware-upgrade prescription is made.

<!-- RESOURCE-TABLES -->

Steady interval counters (roughly 50–56s of each 60s load window; raw timestamps define the actual sampled interval). CPU values are core equivalents, host busy is logical-thread accounting, API throttle is cgroup time.

|Run|Host CPU busy|Host CPU PSI some seconds|API CPU|API throttled seconds|API throttled periods|PG CPU|OS CPU|Kafka CPU|SSD busy|SSD mean await ms|
|---|---|---|---|---|---|---|---|---|---|---|
|a-u15|77.2%|12.9|1.0|4.7|18.1%|0.2|0.2|0.4|5.6%|0.8|
|b-u15|78.0%|13.1|1.0|5.3|20.1%|0.2|0.3|0.4|5.6%|0.8|
|c-u15|80.6%|13.9|1.3|21.3|53.9%|0.3|0.3|0.5|6.4%|0.8|
|d-u15|80.6%|14.0|1.3|25.2|58.4%|0.3|0.3|0.4|6.5%|0.8|
|a-light|80.7%|14.2|1.0|4.0|19.6%|0.2|0.3|0.5|5.6%|0.8|
|b-light|78.7%|13.0|1.0|5.2|20.7%|0.2|0.3|0.4|5.5%|0.8|
|c-light|68.0%|9.2|1.2|21.3|44.1%|0.2|0.3|0.4|7.8%|0.8|
|d-light|69.6%|10.1|1.2|24.7|48.0%|0.3|0.3|0.4|7.2%|0.8|

Peak cgroup memory in MiB, host swap deltas in pages; these are diagnostic windows, not maximum capacity promises.

|Light run|API MiB|PG MiB|OS MiB|Kafka MiB|Driver MiB|Swap-in pages|Swap-out pages|Memory PSI full s|I/O PSI full s|
|---|---|---|---|---|---|---|---|---|---|
|a-light|106.2|962.4|1,860.9|573.2|83.5|9|0|0.0|0.1|
|b-light|108.0|988.7|1,860.7|562.3|83.5|51|0|0.0|0.1|
|c-light|216.4|971.8|1,861.2|570.5|84.5|1|0|0.0|0.3|
|d-light|214.4|989.2|1,862.2|569.2|84.1|7|0|0.0|0.2|

<!-- /RESOURCE-TABLES -->

## K. Benchmark Validity

- Complete operation includes all one/two search pages, correctness assertions, and actual authenticated release in a `finally` block. Each HTTP request is also timed separately and correlated to the server request ID. Failures, exceptions, assertion violations and release errors remain in latency/statistical populations and affect success. Frozen 400/800ms and >=99% gates remain unchanged, including tenant and case checks.
- Every tenant rotates within each virtual user. Query case is `sequence % 5`, with sequence increasing by user count: at five/fifteen users a given VU retains its case, while tenants rotate. This preserves the original mix mechanism but **completed** mix weights vary because slower cases complete fewer cycles. Per-case and per-tenant results are retained; identical offered scheduling does not guarantee identical completed proportions.
- One second is slept after each complete operation. This is **closed-loop interactive traffic**, not a fixed-rate 50-RPS test. Throughput is completions divided by total elapsed duration including startup/drain. Its maximum cannot be equated to a capacity limit. No coordinated-omission correction for an open-loop arrival process is claimed.
- Original harness did not record scheduling lateness or request UTC anchors. Phase 1 uses an append-only copy with these fields and per-HTTP offsets; original harness/evidence remain unchanged. First client construction can produce large lateness before the first operation starts; subsequent oversleep is measured separately. Startup lateness reduces effective traffic/window throughput but is not charged to backend latency. No retrospective historical lateness values are invented.
- Canonical/materialization expected rows and category facets are prepared **before** the timed window. Titles/identity are canonical; category expectations reuse materialization, so this is not a fresh independent dependency-reconstruction audit. Existing independent convergence evidence is retained and not replaced. No writer is active; these runs do not qualify concurrent mutations, offer validity, mixed ingestion or freshness.
- The 0.5-CPU driver must be judged during steady load, not its CPU-limited import/oracle preparation. The 1-CPU driver comparison changes only that cap; server settings remain fixed. Scheduling lateness and cgroup throttle data are retained to assess generator effects. A single alternate-driver run is diagnostic evidence, not statistical equivalence proof.
- Full detailed instrumentation and original aggregate performance counters can perturb execution. Comparisons are labeled by instrumentation regime; observations from today's shared host cannot silently replace the historical clean matrix. The old clean 2–3s stalls remain release failures even if a new short diagnostic does not reproduce their precise cause.

<!-- DRIVER-TABLES -->

|Driver comparison|CPU cap|Operation p95 ms|Ops/s|Steady lateness p50|p95|p99|max ms|Driver CPU cores|Driver throttled seconds|
|---|---|---|---|---|---|---|---|---|---|
|a-light|0.5|2,270.7|6.6|0.2|5.5|40.3|66.0|0.1|1.5|
|a-driver1|1.0|2,379.4|6.8|0.2|3.0|7.8|97.8|0.1|0.0|

The alternate driver does not remove the backend latency failure. Steady driver CPU is well below the 0.5-core cap, although short quota bursts occur. Initial-client lateness is kept separately in `analysis.json` and excluded only from the **steady lateness** column, not deleted from evidence. This supports generator scheduling not being the dominant cause in these samples; it does not establish historical generator behavior or rule out all client bias.

<!-- /DRIVER-TABLES -->

## L. Confirmed Root Causes

1. **Repeated control-plane exchanges and held connection time are substantial critical-path costs.** Fifteen/twenty/eighteen statements per search, many after the engine result, are measured. Warm metadata plans are inexpensive while loaded cursor round trips are much longer. Current code redundantly transports and reconstructs immutable metadata each page even though its semantic checks remain necessary.
2. **Bursty pool contention amplifies requests under concurrency.** Direct queue spans, hold intervals and fully correlated multi-second operations demonstrate it. More connections suppress that queue without consistently reducing complete-operation latency, so pool size is not the sole root cause.
3. **Per-process execution/scheduling materially affects performance independently of total pool count.** Same-container-budget C versus A and D versus B comparisons separate it from the original five-to-ten confound. The precise split between GIL, scheduler, parsing/validation and other process-local resources is not fully identified.
4. **Shared-host runnable pressure and some API quota throttling are real measurement conditions.** Their exact per-outlier causality is not isolated. They limit transferability of today's short comparisons and require controlled follow-up, rather than an unsupported hardware recommendation.

Canonical verification, holding connections across engine I/O, obvious metadata scan plans, exhausted 40-token thread capacity, OOM, or multi-second GC are **not established causes** of these runs. This does not prove they can never occur in other workloads.

## M. Unproven Hypotheses

- One universal cause for every historical clean multi-second burst; in particular, a current c11c3d5 commit implementation defect.
- GIL contention alone versus host/VM descheduling, per-process scheduling and Python work. Two-process intervention changes all process-local execution resources, not the GIL alone.
- HTTPX/OpenSearch connection acquisition or network latency as the residual between adapter time and engine `took`; no direct transport-pool queue/network timestamp instrumentation exists.
- Individual admission/cursor locks as the dominant cause. Blocking samples exist but do not explain all slow SQL wall time; ClientRead is more frequent and no continuous per-request backend mapping was captured.
- Thermal throttling, disk stalls or background Kafka as the cause of an old burst. Available counters do not establish these chains.
- A safe artifact cache that bypasses database immutability/tamper checks. It remains a design obligation to prove, not an optimization permission.

Bounded next experiments: quiet-window A/B/C/D replicated in interleaved order after Phase 2, slow-request ring/backend mapping, and transport timing only if the reduced control path leaves a material engine-adapter residual. No full expensive campaign is needed to finish this diagnosis.

## N. Prioritized Phase 2 Tasks

All impact figures below are **estimates**, not demonstrated improvements or promises to pass the targets. No task below has been implemented in Phase 1.

|Priority/task|Problem and evidence|Estimated impact / complexity|Modules and dependencies|Correctness/security risk|Required regressions and proof benchmark|
|---|---|---|---|---|---|
|1. Consolidate control-plane reads at each existing authority boundary|Six generation/suppression/policy reads per search plus separate clock and immutable reads; cheap server plans but expensive repeated exchanges.|High potential: remove roughly 4–8 client statements from 15/20 after a verified design; estimate 15–35% typical request reduction, potentially nonlinear queue benefit. Medium/high implementation complexity.|`search/indexed.py:_authority,run`, `tenancy/authentication.py`, narrowly scoped SQL helper if necessary. Preserve two temporal authority boundaries.|High if source context is evaluated after RLS or final live fence is lost. Use sequential authenticated invoker scope; do not trust optimizer evaluation order of GUC-setting CTEs.|Revocation/credential rotation, rollout denial, suppression and generation activation during engine I/O; forced RLS/tenant leakage; no canonical reads; no SQL connection during engine I/O; count assertions. Same 5K 1/5/15-user paired diagnostics plus per-case tails.|
|2. Consolidate final cursor mutation critical section|New cursor adds advisory lock, cleanup, cross-credential quota count, session/boundary writes and lease release in separate exchanges. Advisory blocking observed; final pool queue is directly present after result readiness.|High for broad/facets/pagination; estimate 10–25% cursor-operation reduction, not additive to task1. Medium complexity.|`indexed.py:run,release,_budget`, cursor SQL helpers/migrations0073/0074 semantics. Depends on task1 boundary design.|High: fixed expiry, all-credential/legacy quota counts, HMAC ownership, replay conflicts and commit-ack cleanup must survive.|Concurrent same-source quota, foreign credentials, repeated pages, last-page/release replay, failed/lost final commit, expired PIT, grouped boundaries. 5K/u15 fixed cases with release included and lock/hold traces.|
|3. Reuse verified immutable artifacts without caching mutable authority|Each page reads compilation/revision and reconstructs/hash-validates typed configuration. Pure compiler LRU already exists and is insufficient.|Medium; estimate avoid several ms CPU/hold per request and possibly 2–3 round trips only if immutability permits. Medium/high complexity.|`compiled_index_construction._load_artifact,_verify_plan_binding`, `lexical_registry_compilation_store.load_verified,_verify_registry,_response`, registry digest functions. After tasks1/2 interfaces stabilize.|High if partial keys, mutable active generation, corrupt stored data or cached authorization bypasses are accepted. Start with fresh-content-keyed validated-object reuse if necessary; removing reads requires proven immutable storage/invalidation. Include tenant, all provenance IDs/digests/compiler/schema/planning version and validated content in the design.|Cross-tenant same identifiers; corrupt artifact/input and unsupported compiler/schema still fail; activation/rollback/credential changes remain immediate; bounded cache/memory and thread safety. Cold/warm/eviction 5K/u1 and u15 CPU/hold/latency comparisons.|
|4. Reduce remaining connection hold only where measured|Local reconstruction/processing occurs while connected; existing engine I/O already has zero overlap.|Low/medium independent benefit; estimated single-digit to low-tens ms service time. Avoid adding another checkout/transaction merely to move tiny work. Medium design complexity.|`indexed.run`, artifact loading/query construction; dependent on tasks1–3.|Preserve invalid-request/admission charging, deadline and cleanup behavior; moving validation after admission can alter public behavior.|Invalid query does not consume different budget; failed commit/cursor cleanup; same number or fewer checkouts; compare hold interval union and CPU, not wall-time sums.|
|5. Validate two-process deployment candidate in Phase 3|Process effect persists with controlled total pools; pool enlargement alone is insufficient.|Potentially large observed benefit, but no final safe concurrency established. Low configuration complexity, medium resource qualification.|Uvicorn/Compose deployment in **Phase 3**, after Phase2 source freeze. Start with conservative combined connection budget; compare two-worker pool4/6 or10 practically, accounting for worker DB sessions.|Connection multiplication, memory growth, uneven connection distribution and shared 1.5-CPU quota.|Replicated interleaved A/B/C/D, actual backend maxima, worker restart/health and fixed ceilings; all frozen cohort/tenant gates. Do not adopt experimental 2+3 slot allocator.|
|6. Tighten benchmark provenance and low-cost slow-request capture|Old driver lacks schedule anchors; startup/client construction and host pressure confound throughput and rare-outlier attribution.|Measurement quality, not claimed backend latency improvement. Low/medium complexity.|`phase1_load`, original harness successor, telemetry/performance diagnostics. Keep historical workload/results immutable.|Do not hide failures/outliers, drop release cost, alter gates or label closed-loop traffic as fixed RPS.|Deterministic schedule/late-start/failure/release tests; start barrier/client preparation explicitly versioned; bounded trace overflow and privacy tests; quiet-host/driver-cap comparison.|
|7. Investigate engine HTTP exchange coalescing only after control path improves|Small engine `took` versus adapter elapsed; PIT, hits and exact composite facets need multiple calls per page.|Low/medium possible remaining benefit; estimate limited to measured adapter residual, not total latency. Medium complexity.|`indexed._json,_facets`, persistent `OpenSearch` adapter; depends on tasks1–4 measurements.|Preserve complete-shard checks, total/facet exactness, partial-result refusal, PIT snapshot and per-response/aggregate byte limits.|Nested/sparse facets, empty-tail enumeration, bytes/aggregation budgets, sort/pagination/grouping, error cleanup; installed OpenSearch API verification and same workload after change. No new HTTP client or broad cache without evidence.|

The plan intentionally does not add canonical product verification, weaken RLS, cache live authorization, change Kafka semantics or relax targets. Regression gates must compare the final source/image and keep the per-tenant/per-case outliers. Work estimates are not additive because the proposed changes overlap.

## O. Context7 Usage

See [targeted consultation](../evidence/phase-1/context7-notes.md). Exact versions were inspected before documentation use. One resolve and one narrow SQLAlchemy Core query addressed connection/transaction lifetime, pre-ping and process independence. Official SQLAlchemy connections/pooling pages plus installed interfaces were used; no library-wide retrieval, repeated query or invented Psycopg pool behavior. FastAPI/Starlette dispatch, SQLAlchemy ping/queue source and runtime worker identities answer remaining narrow questions locally.

## P. Focused Test Results

- Diagnostic/privacy/correlation/exception/overlap tests plus indexed pure regressions: `PYTHONPATH=.:src .venv/bin/pytest -q qualification/kafka/phase1_diagnostics_test.py tests/test_indexed_search.py tests/test_indexed_grouping.py tests/test_indexed_expiry.py -k 'not live'` — **26 passed, 1 skipped, 1 deselected**, exit0. The skip requires live dependencies; the deselected live grouping case was excluded deliberately. Two upstream Starlette/AnyIO deprecation warnings are retained.
- Initial overbroad local selection: **22 passed, 7 skipped, 1 environment setup error** from a live grouping fixture without required database/signing settings. It is preserved in `focused-tests.log`, not relabeled as an application failure or successful full regression. No dependency suite ran against retained catalog data.
- Ruff: `.venv/bin/ruff check src tests qualification/kafka/phase1_*.py` — PASS, exit0, [log](../evidence/phase-1/lint.log). Final formatting and focused rerun are recorded alongside final verification. Instrumentation tests live under `qualification/kafka/` and are invoked explicitly; the production image and standard regression collection do not require importing unbundled qualification scripts.
- The initial concurrent CPU profiling diagnostic is explicitly rejected for invalid accounting; corrected single-user process-clock profiles pass sanity guards. No rejected profile enters the hotspot conclusions. The interval-union regression additionally checks acquisition/hold overlap and SQL outside ownership.
- Real authenticated workloads exercise instrumented and lighter entry points with exact membership/title/order/totals/facets/generation/cursor assertions. Run exit2 means frozen latency gate failure; counts/statuses remain in every `load.json`. It is not a harness execution crash. No complete 40-minute suite, mixed ingestion or full-size campaign was repeated for this diagnostic-only change.

## Q. Worktree Preservation

Starting worktree was clean at the committed/pushed `1ce4671`. No reset, stash, branch switch, unrelated source edit or historical evidence rewrite occurred. Production source/migrations/lock/Compose hashes continue matching the frozen manifest. Changes are qualification scripts, focused instrumentation tests, this report and entries in the existing TASKS/PROGRESS ledger.

Synthetic search sessions/budget leases use the existing authenticated API and normal cleanup; no product/catalog mutations, customer source changes, retention collection or schema modifications were performed. Private fixture state and overlays remain in ignored `qualification/kafka/.runtime/phase1`; secrets were not copied into public evidence. Helpers use `--rm`; APIs/observers/drivers are stopped after each run. Final live service inventory and source-preservation checks are retained in `final-verification.json` and `final-runtime-inventory.txt`: all **355** frozen manifest paths match; three 5K tenants retain 5,000 active products each and revision sum10,000 each; zero indexed sessions, request leases or other open client transactions remain; forced RLS is true on the checked authority/generation/cursor tables; only healthy PostgreSQL/OpenSearch/Kafka are active. No Phase 2 branch, optimization, permanent pool/process defaults, commit or push is implied by this Phase 1 request.

## R. Phase 1 Completion Status

**COMPLETE as a bounded Phase 1 diagnosis and Phase 2 plan.** This is not a completed release/performance qualification and does not claim a universal explanation for historical rare stalls.

- 13 completed short diagnostic workloads, **4,591/4,591 correct operations**; 660 total scheduled traffic seconds. Two runs are explicitly profiler diagnostics, including one rejected CPU-accounting experiment, and do not provide clean backend latency evidence. One additional setup attempt failed before traffic and is preserved.
- All driver HTTP records correlate to original server aggregate request phases; every fully traced HTTP record also correlates to a bounded detailed timeline. Zero trace events were dropped. Full source call graph, actual SQL counts, scoped plans, pool wait/hold, repeated outliers, process/pool controls, driver-cap test and host/cgroup observations are preserved.
- Every 15-user configuration still fails the frozen latency gates. More connections alone are insufficient; two-process candidates need Phase3 validation after Phase2 source work. Precise process-benefit percentages remain confounded by host variability.
- Task1.5 remains **NEEDS_FOLLOWUP** only for the exact historical clean-run burst mechanism and fine-grained scheduling/commit attribution. Reproducible current contention traces are complete. This bounded uncertainty is allowed by the Phase1 acceptance instructions and is carried into the specific next experiment, not hidden by a completion claim.
- Final focused checks: 26 passed, 1 skipped, 1 deselected; lint and formatting pass. No production optimization, schema migration, hardware change, final deployment selection, commit or push was performed.

The authoritative subtask status/actions/evidence/findings/uncertainty/next-action entries are in the existing [TASKS ledger](../TASKS.md#p1--search-latency-root-cause-investigation-phase-1-only); milestone and preservation notes are appended to [PROGRESS](../PROGRESS.md). **Stop here. Phase 2 has not begun.**

