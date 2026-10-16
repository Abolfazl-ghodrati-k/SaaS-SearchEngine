# P1 final release qualification

> Historical release decisions and execution evidence. For current architecture-review priorities, the working-tree schema and the testing pause, see [project status](../STATUS.md). Passing counts below apply to their recorded checkpoints.

## Task 18 final decision — 2026-10-08

**Software capability parity is QUALIFIED at schema `0061`. P1 RELEASE BLOCKED:**
the actual managed regional production campaign and literal chosen-customer pilot
require external environments/access not supplied to this workspace. All
repository-solvable implementation and functional qualification work is complete.
The [current matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) is **23 qualified
P1 / 1 external release campaign blocked / 2 explicit post-P1**, superseding the
inherited 12/12/2 matrix. No Task 19, commit, staging or destructive worktree reset
was performed.

### Executed software gates

| Gate | Result |
|---|---|
| Starting exact full baseline at `0041` | 752 passed, zero failures/skips/errors |
| Successful focused executions | 26 executions, 768 passing test executions; overlapping tests are not unique cases |
| Final combined regression, 48 suites | 675 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1621.27 s; total command 1645.665 s |
| Exact final full Docker command | 862 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1755.58 s; total command 1792.948 s |
| Formatting and lint | Ruff format/check passed; separate qualification-harness checks passed |
| Strict typing | mypy passed, 124 production source files |
| Resource ownership | Both final session audits passed; no added/removed tenant, generation, database or owned physical index; no leaked client sessions or worker children |

The exact full command was:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

Full raw logs, exact argument vectors and runtimes are
`task18-evidence/finish-combined-regression-2.{log,json}` and
`finish-full-gate-4.{log,json}`. Upstream Starlette/AnyIO deprecation warnings
are retained. Earlier failing executions, including the concurrent-controller
session audit failure in focused run 64, remain evidence; neither final run overlapped
qualification controllers. The final runtime image byte-matches all 285 workspace
source/test/migration files (`finish-final-runtime-image.json`).

### Retained activation-race diagnostic limitation

The first exact full attempt observed one activation-versus-mutation race failure.
It was interrupted for diagnosis; a teardown audit then obscured the original
traceback. Exactly two interrupted fixture tenants were cleaned up with unrelated
tenants preserved. The unchanged case passed alone, all 22 activation tests passed,
the original 199-test ordering prefix passed, and 20 fresh-fixture race repetitions
passed with identical dependency inventories after each. The duplicate-selection
stress command actually executed only one case; its result is retained as one,
not twenty. The original failure's cause remains unconfirmed; no runtime correction
is claimed from those passing replays. Immediate failure traceback capture now
preserves diagnostics before the final summary. The earlier failure and cleanup
are retained in `finish-full-gate-1-interruption.json` and associated raw logs.
The final full gate above is a separate complete execution of the current image.

### Retained search-engine storage stall

The third exact full run timed out while creating a retirement fixture index and
reported cleanup timeouts. A later validation fixture also observed index construction
returning ENGINE_UNAVAILABLE and durable retry-wait. OpenSearch recorded a 10,010 ms
cluster-state disk write during the first interval; the engine remained running
without OOM/restart and later requests recovered. That run completed with 860 passed,
two failed, one cleanup error and two warnings
in 1,931.84 s (total command 1,971.180 s); its session resource audit passed.
The original five-second client deadline and all assertions remain unchanged.
Raw failure, engine and storage-pressure diagnostics remain in
`finish-full-gate-3.log`, `finish-full-gate-3-opensearch.log` and
`finish-full-gate-3-storage-diagnostic.log`. The final result above is a separate
complete run, not a retry hidden inside the failing test. Before focused re-verification,
the local test-engine process was restarted; all 46 pre-existing index names/UUIDs
and every data mount remained exactly identical (`finish-engine-recovery-1.json`).
Both affected modules then passed all 40 tests, zero failures/errors, in 162.73 s
(total command 172.167 s), with the original assertions and five-second deadline.

### Connector startup and planning verification corrections

The second full run captured concurrent SQLite WAL initialization returning BUSY
before a webhook worker could reach delivery processing. Both connector families
now honor the existing ten-second initialization window for that local BUSY lock
upgrade, retain WAL/FULL durability and close state connections on initialization
failure. Non-BUSY faults fail immediately. Deterministic real-SQLite checks exercise
transient contention, persistent contention/deadline exhaustion, fatal I/O and
routing failure cleanup. The old image failed all initial five checks; the corrected
path passes the expanded six checks. These unit diagnostics access only local
SQLite and HTTP mocks; final combined/full runs use real services and unchanged audits.

The planning and serving-baseline inventory tests now freeze their baselines after
their own search probes, which legitimately consume durable budget tokens. Every
unrelated tenant table is still compared byte-for-byte around the control operations;
no table or assertion was excluded. The original failed full runs and all subsequent verification remain
retained. Product admission limits, service deadlines and gates remain unchanged.

### Implemented and qualified behavior

Typed item/brand/model/taxonomy/category/group/offer/independent-inventory lifecycles,
incarnation-pinned canonical references, durable bounded reverse fan-out, configured
grouping and deterministic source priority/native version floors use ordinary
canonical receipts/journal/outbox and forced RLS. Generation-bound complete typed
filters, authorized eligible facets, deterministic sorts and same-offer correlation
are qualified with complete grouped PIT traversal, independent rebuild and retained
rollback. Historical analyzer/compiler/catalog artifacts keep their original meaning.

Atomic snapshot replacement covers the entire admitted old-plus-desired scope of at
most 1,000 distinct IDs, including removals and empty replacements, under canonical
scope/row/epoch fences. Object-backed bulk has checksummed owned manifests/chunks,
bounded asynchronous record transactions/outcomes and crash-resumable checkpoints.
Distinct NDJSON export, authenticated paginated REST and signed webhook authoritative
refresh adapters use public canonical APIs with SQLite WAL/FULL checkpoints. Real
SIGKILL, competing workers/writes, stale leases, source/tenant negatives and populated
migration/security roundtrips pass in the final gates.

Sequential migrations `0042`–`0061` preserve all 41 inherited migration files. The
last two address bounded generation proof lookups and materialization foreign-key
lookups without relaxing proofs, RLS, deadlines or ownership. The actual 20,000-root
rebuild/activation/retained rollback completed normally and reached zero visibility
backlog. Trace qualification includes an actual local OTLP HTTP/protobuf collector,
receipt correlation, bounded sampling/queues, privacy and collector-failure isolation.

### Actual local measurements and limits

| Measurement | Actual result | Decision |
|---|---|---|
| Warm one-pod 50-QPS search operations | Zero errors; each operation meets P95 <400 ms / P99 <800 ms | PASS for measured warm local profiles |
| Latest cold profile | P95 565 ms / P99 856 ms | FAIL |
| Object bulk / engine indexing / complete pipeline | 31.357 / 27.318 / 8.444 roots per second | PASS declared local 10 / 10 / 5 thresholds |
| 102-dependent fan-out | 11.846 s, zero outstanding | PASS declared 60 s threshold |
| 1,000-root atomic initial / replacement commit | 19.166 / 14.002 s | PASS declared 100 s threshold |
| Dominant-tenant fairness, 600 s at 50 QPS | 30,000 responses; zero errors/missed; P95 387.305 / P99 613.767 ms | PASS local diagnostic |
| Balanced 600 s at 50 QPS | Zero errors/missed; P95 576.307 / P99 1,011.762 ms | FAIL latency |
| Local 100/250/500-QPS and separate ten-replica 500-QPS campaigns | Frozen latency/error targets not met | FAIL, no scaling claim |
| Actual 600 s traffic during 20,000-root rollback | 30,000 responses; 28,034 unexpected errors; P95 5,004.219 / P99 5,006.333 ms | FAIL capacity; durable rollback subsequently converged |

The two-million-root/100-tenant physical corpus was actually constructed and used;
administrative seeding is not ingestion throughput. Raw failures, scheduler/error
accounting, resource samples, fixture correction and unchanged thresholds are in
[performance evidence](PERFORMANCE_RESTORE_HA.md). No deadline, error gate, replay
fence, test audit or offered load was weakened to produce a pass. The workstation
does not qualify production capacity under simultaneous rebuild/rollback traffic.

### Recovery and external release dependencies

Actual local three-PostgreSQL/three-OpenSearch rehearsals exercised synchronous
receipt preservation and fenced promotion, replica/endpoint loss, API loss,
PostgreSQL interruption/reconnect, WAL/PITR and canonical-only restore plus managed
search reconstruction. A final actual `0061` dump/restore reproduced canonical,
configuration, ingestion/recovery and admission inventories in an isolated clone;
application budget acquire/release and compiled replicated provenance passed.
Host execution took 68.325 s. Backup SHA-256:
`bbc601485dcc0237fa3f992bec1dfe351ef3b96fb9d974c6f801ac6a87bf83b3`.
Only the isolated clone was dropped; all owned HA volumes remain retained.

The frozen Task 15 P1.4/Task 14 gates require a selected managed regional cell,
independent three-zone failure domains and separate API/worker/engine resources,
repeated warmup/steady runs, measured horizontal capacity, 24-hour soak and failures
under traffic. These cannot be established by container hostnames on this single
workstation. The final read-only input inventory still contains only the local
`docker-desktop` context, no supplied managed provider context, and no real-customer
source/query-adapter access (`finish-final-external-input-availability.json`).
Task 15 P1.5 requires that literal customer, not a synthetic substitute. Candidate
role/network/secret/object/trace configuration, source adapters, acceptance and
rollback runbooks are prepared in `qualification/task18/deployment` and
[CUSTOMER_PILOT.md](CUSTOMER_PILOT.md). No provider deployment or customer acceptance
is falsely claimed. These remain release gates within the frozen scope, dependent
on external ownership/access; functional capabilities were not moved to a new task.

### Preservation and evidence

All 1,005 inherited files remain present and recoverable from the hash-verified
original archive; all 521 inherited test functions remain present; migrations
`0001`–`0041` and the inherited staged set are unchanged. Final per-file hashes and
isolated diffs are `finish-preservation.json` and `finish-preservation-diffs/`;
the original archive SHA-256 is
`03df3413055346941fad5e99f25f3dc3a6a37036fef0cb063ccd51ba1628eeb0`.
Exactly 101 manifest-owned load tenants were cleaned up with unrelated tenant and
physical-index name/UUID inventories preserved. All passing and failed raw evidence,
the corpus manifest, backups and owned HA volumes are retained.

**Task 18 capability-parity blocker is CLOSED.** Regional production qualification
and the selected-customer pilot remain externally blocked P1 release gates.

## Historical qualification records — superseded by the final decision above

Qualification date: 2026-10-02. Schema head: `0038`. This is an audit of the
intentionally uncommitted repository, including Tasks 6–15. Historical task results
remain task-level evidence, not a substitute for the full P1 exit.

## A. P1 release status

**P1 RELEASE BLOCKED.** The implemented foundation is substantially tested, but the
declared release is larger than that foundation. These are release blockers:

1. **Incomplete P1 product and ingestion contracts.** The
   [living roadmap](../ROADMAP.md#p1--search-foundation-and-correct-catalog-projection)
   requires basic search/filter/cursor, catalog/category equivalence, full catalog and
   taxonomy, title/brand/model/filter/dedup checks, bulk bootstrap and restricted traffic.
   Public runtime search remains a title-only `q` request with a fixed 20-candidate
   bound and `item_id`/`title` results. It does not consume the compiled query manifest
   or expose the required filter/facet/sort/pagination profiles. Canonical runtime
   supports the item metadata/lifecycle platform-CAS slice, not the full native-mode,
   multi-entity/offer/inventory/group and object-backed bulk/import contract.
2. **Plan-bound drift recovery and abandoned-resource lifecycle are incomplete.**
   Each generation has one immutable catch-up target C and validation observation D.
   Ordinary writes beyond C/D safely produce `needs_catchup` or invalidate activation,
   but there is no public fresh catch-up/validation attempt for that same generation.
   Repeating POST recovers the existing resource. Rebuilding another generation is
   possible, but repeated abandonment is not qualified online recovery. Task 15 cleanup
   requires successful construction/activation/retirement provenance; it is not a
   reclamation path for never-activated cancelled construction.
3. **Required release qualification evidence is absent.** The narrower roadmap's
   product equivalence, measurements and restricted traffic gates are not evidenced.
   The [frozen handoff](../p0/TASK15_IMPLEMENTATION_HANDOFF.md#3-smallest-production-capable-p1-boundary)
   additionally makes native/bulk/object-backed ingestion, two distinct connectors,
   shared regional HA, Kubernetes role isolation, admission/resource bounds,
   PITR/canonical-only restore, production-scale load/failure campaigns and a bounded
   first-customer pilot explicit P1 exits. The repository's local correctness tests
   and historical P0 Task 09 engine benchmark do not satisfy those exits.
4. **The final real-infrastructure full gate is not green.** The latest complete run
   reports **600 passed, 5 failed, 1 teardown error**, exit **1**. Three failing cases
   and the teardown show OpenSearch `ReadTimeout` during index creation/deletion;
   two more fail at initial compiled construction returning false, before their
   rollback/validation assertions. Engine logs show delayed index initialization,
   including a roughly 7.7-second interval inside creation while the client budget is
   five seconds. Dependency availability under index churn is not qualified. A passing
   focused run does not waive these failures.

There is a **release-boundary mismatch**: the living roadmap places production
reliability/migration in P3, while the frozen P0 handoff places production operations
and a bounded pilot at the end of P1. This audit does not silently choose a smaller
boundary. Even the narrower living-roadmap P1 requirements are incomplete.

The scope mismatch was reported before implementation changes. Adding missing product
capabilities would be feature delivery, not a small qualification fix. Resolving drift
recovery needs an explicit attempt identity and immutable-evidence/provenance migration
across Tasks 10–12, plus safe cancellation/reclamation. Mutating existing C/D evidence,
using legacy bypasses, or weakening cleanup ownership is unacceptable. Production
campaigns require a selected deployment, resources, source fixtures and operating
criteria; they cannot be manufactured by passing local tests. These are explicit
technical reasons for leaving the release blocked.

For blocker 4, inspected the exact tracebacks, engine/database logs, live JVM/GC,
thread-pool/cluster diagnostics and host pressure. No corresponding PostgreSQL failure,
engine OOM or thread-pool rejection was identified. The deeper scheduling/resource
cause is not established. No safe resource or timeout correction is qualified; changing
deadlines or retrying fixtures merely to turn this run green would hide the gate.
Compiled construction has a durable retry path; the two false returns were not captured
with their persisted error code before fixture teardown, so their precise subcause is
not asserted as proven. The dependency profile must be stabilized and the full run
repeated before this blocker can close.

Direct runtime evidence: [item/CAS contract](../../src/search_platform/contracts/acceptance.py),
[search API](../../src/search_platform/search/api.py),
[serving implementation](../../src/search_platform/search/service.py),
[immutable plan catch-up request](../../src/search_platform/indexing/catchup.py),
[immutable plan validation request](../../src/search_platform/indexing/validation.py),
and [post-C/post-D drift tests](../../tests/test_plan_generation_validation.py).

## B. P1 scope inspected

Inspected the living roadmap; architecture and P0 canonical, index, control-plane,
runtime, data-plane, physical architecture and implementation handoff contracts;
P1 ingestion/projection/snapshot/publication/recovery/visibility/reconciliation/search
documents; and the Tasks 6–15 planning, construction, rebuild, catch-up, validation,
activation, rollback, retirement and cleanup designs/qualification records.

Also inspected the implemented unversioned authoritative REST/webhook connector,
its SQLite transport leases/dedupe, public-API CAS refresh and snapshot reconciliation,
source fixture and integration tests. That supported connector slice is present;
the required full-shape/two-distinct-connector release evidence is not.

Inspected migration chain through `0038`, current database functions/policies/grants,
all public API registration and contracts, authentication/source authority, canonical
transactions, worker claims/completion paths, OpenSearch adapter, request-time serving,
generation evidence and physical-resource ownership. Reviewed relevant integration
tests and local startup/migration/restart scripts. Existing historical design documents
describe broader contracts; they are not evidence that those contracts are implemented.

No production deployment, source connector campaign or customer traffic was exercised.

## C. Architecture qualification

The installed foundation has a coherent PostgreSQL-authoritative architecture:

```text
authenticated mutation / publication / fenced snapshot apply
  → canonical state + receipt + journal + outbox in one PostgreSQL transaction
  → fenced projection claim → canonical dependency check → materialization/index intent
  → generation-bound external-version engine write → indexed progress
  → refresh/readback proof → visible progress
  → PostgreSQL-selected, resource-pinned search → current canonical/visibility join
```

The engine is a disposable retrieval projection. PostgreSQL owns canonical entities,
work scheduling, generation state, serving selection, rollback, retirement, cleanup
authorization and historical evidence. Engine observations establish physical identity,
structure, visibility or absence; they cannot select serving or invent deletion authority.
Registry head, activation intent and compilation are not serving pointers.

This supplies evidence for the implemented local foundation, not an overall release pass.
Missing runtime product profiles, the recovery gap and the failed full gate in A prevent
that stronger claim.

## D. Canonical and projection qualification

Acceptance atomically persists state, immutable receipt, journal and outbox. Exact
semantic retries recover their result; changed identity/payload conflicts fail closed.
Metadata/lifecycle CAS, source ownership, authority generation, scope epoch and
incarnation fences protect delete/recreate and stale events. Publications and snapshot
apply reuse canonical transaction semantics rather than writing directly to the engine.

Snapshot staging validates completeness before readiness. Apply has bounded durable
cursors, scope exclusion and authority/mutation checks; incomplete enumeration is
never deletion authority. Recovery/checkpoint reads are source-authorized. Reconciliation
reopens the ordinary projection/index/visibility paths and has explicit retry/quarantine
state rather than becoming a second canonical writer.

Claims are durable; dependency checks and monotonic revision floors reject stale
projection completion. Engine writes use external versions with incarnation/fence proof.
Visibility acknowledgement is distinct from accepted/indexed progress. Public search
joins each hit to current canonical revision/incarnation/lifecycle and exact visibility
proof, excluding unpublished/deleted/stale content even while the engine still has it.

A new real connection-termination test proves an interrupted acceptance leaves none
of the four atomic records, then converges with an identical retry. Existing tests cover
ordering, publication/snapshot races, scoped recovery and reconciliation faults. This
does not qualify missing native-mode or full catalog entity semantics.

The REST connector rereads authoritative source state and public canonical fences
instead of inferring chronology from webhook arrival. Confirmed source absence can
delete; source outages or incomplete enumeration cannot. Its SQLite state is transport
durability, not platform canonical authority. Existing connector tests cover shuffled
events, CAS refresh, response loss, cache loss, empty snapshots and public search.

## E. Generation lifecycle qualification

The managed path is:

```text
registry revision + activation intent
  → compilation + captured serving baseline + compatibility
  → immutable generation plan → constructed generation identity
  → compiled physical index creation / ownership proof
  → initial population B → bounded catch-up C → readiness observation D
  → fenced activation → active serving + retained predecessor
  → explicit rollback applicability R + canonical convergence + atomic serving swap
  → explicit retained-generation retirement → leased physical cleanup
```

Plan/resource identity and immutable artifacts prevent duplicate construction or
revision mixing. Activation rechecks D, canonical authority, placement, active serving
and generation versions at commit. Rollback catches up a specifically eligible retained
plan-bound target, then atomically changes serving and persists its result. Retirement
is terminal; physical deletion is separate. Cleanup preserves logical history.

Task-level tests exercise the transitions and their interactions. Existing tests use
some privileged legacy serving fixtures; their success does not claim a customer pilot
or a fully compiled configuration-driven query runtime. In particular, ordinary drift
has a safe stopping state but lacks the forward recovery/reclamation path described in A.

Historical evidence connects intent and registry revision to plan, compilation,
settings/mapping fingerprints and concrete generation identity; rebuild B, catch-up C,
validation D and activation record establish the original serving transition. Rollback
records retain R and source/target serving fences. Retirement and cleanup records retain
the logical target and external deletion observations. Cleaning an index does not erase
those records or authorize reuse of its identity.

Audited retry identities across the installed write/workflow surface:

| Operation family | Retry identity and required outcome |
|---|---|
| Canonical mutation | Tenant/source/event identity plus semantic request hash; same receipt, conflicting semantics rejected |
| Atomic publication | Tenant/source/publication identity and request semantics; one publication and one atomic set of effects |
| Snapshot create/chunk/complete/apply | Snapshot identity, chunk sequence/hash and completion manifest; exact duplicate recovers stored staging/apply result, changed immutable content rejected |
| Reconciliation scheduling | Existing tenant/item/generation repair identity; normal durable repair work reused, obsolete observations superseded |
| Registry publication | Publication identity, expected head and immutable registry semantics; no duplicate revision |
| Compilation / activation intent / compatibility analysis | Body identity, immutable input fingerprints and expected revisions; same resource, conflicting input rejected |
| Serving baseline / serving compatibility / generation plan | Body identity plus captured baseline/intent/artifact bindings; retry does not recapture a later boundary |
| Construction / physical creation / rebuild / plan-bound catch-up / validation / activation | Plan-scoped logical resource; optional header must match plan ID; retries recover the same resource and immutable B/C/D evidence, not a new attempt |
| Legacy activation/catch-up/validation | Explicit activation UUID or generation/boundary contract; legacy endpoints reject plan-bound bypasses |
| Rollback | Rollback UUID and explicit retained target; exact retry recovers durable result, conflicting reuse rejected |
| Retirement / cleanup | Required UUID header bound to tenant/generation and request evidence; one retirement/cleanup authority, stale or conflicting reuse rejected |
| Worker external projection/create/delete | Durable job plus attempt/fence and concrete resource identity; lost acknowledgement is reconciled, not blindly treated as success |

GET status/recovery operations are reads, not work scheduling. Tests across these
families cover exact/conflicting retries and concurrent creation/claiming where applicable.
The immutable plan-bound retry contract is precisely why retry alone cannot fix the
ordinary-drift blocker.

## F. Tenant isolation and security

Live schema audit found **112 platform table/partition relations**, **108 with forced
RLS**. The four reconciliation child partitions have no direct runtime table or column
grants; access goes through their forced-RLS parent. Every table accessible to either
runtime role is forced-RLS. `search_app` and `search_worker` are neither superusers nor
BYPASSRLS. Runtime roles cannot create objects in the platform schema.

All **11 SECURITY DEFINER functions** have private execute permissions and fixed
`search_path=pg_catalog, platform`. Contextual helper guards and tenant-qualified
keys/FKs/trigger bindings were reviewed. Cleanup's additional global retirement UUID
FK does not replace its tenant/generation binding and trigger-validated provenance.
Workers may enumerate placement metadata for scheduling; payload work requires the
transaction-local tenant context. These are trusted service roles, not customer DB roles.

The new route audit checks missing and invalid authentication for **all 55 public `/v1`
operations**. Existing tests exercise source activity/credential version, non-owning
sources, malformed UUIDs, closed request bodies, missing/cross-tenant resources, and
cross-tenant canonical/search/generation/rollback/retirement/cleanup misuse. Tenant
payloads and engine hits cannot establish authority. Intentional operation-specific
response semantics were preserved rather than cosmetically normalized.

## G. Concurrency and crash recovery

Reviewed claims using database-clock leases and `SKIP LOCKED` where applicable,
attempt tokens, version/fence predicates, takeover and stale-completion rejection.
Canonical locks, tenant lifecycle serialization and advisory resource locks coordinate
acceptance, activation, rollback, retirement, construction, search and cleanup.
Transient failures retain explicit retry state; exhausted or nonretryable failures
become explicit terminal/quarantined/invalidated states according to each workflow.

New real subprocess SIGKILL checks cover physical creation after the external side
effect and activation/rollback immediately before and after their commit boundaries.
Creation reclaim observes the same physical UUID; serving and durable operation results
remain atomic across kills; idempotent recovery yields one result. Lease expiry in these
tests is explicit and deterministic, rather than widening production deadlines.

Existing tests cover lost document acknowledgement, expired projection/index leases,
four-process projection claims, snapshot batch rollback/resume, reconciliation claim
races, retirement process crashes, cleanup process crashes around DELETE/readback,
stale creators, competing rollbacks, canonical drift and in-flight search pins.
Snapshot completion/reconciliation also have transaction/fault-injection evidence;
this report does not claim every possible infrastructure interruption has been tested.

## H. Serving qualification

Real PostgreSQL/OpenSearch tests exercise tenant lexical matching, deterministic ordering,
visibility exclusion, generation switch/request pinning, rollback and cleanup concurrent
with a pinned search. The active PostgreSQL row chooses the concrete generation index.
After acquiring a shared resource pin, search rechecks active serving; cleanup takes the
exclusive resource lock. There is no serving alias assumption. Retired/cleaned targets
cannot reopen serving through the managed paths.

Engine absence, outage, timeout, partial shards and malformed observations fail closed.
The fixed defect in J prevents malformed HTTP 200 envelopes from masquerading as empty
successful search. No active generation intentionally yields an empty result; an active
generation with unavailable retrieval yields `503 SEARCH_UNAVAILABLE`.

Physical resource distinctions are enforced as follows:

| Resource observed | Managed destructive behavior |
|---|---|
| Owned compiled index with matching mapping/settings, owner metadata, concrete name and captured UUID | May delete only with eligible PostgreSQL retirement/cleanup authority and exclusive resource pin |
| Legacy/manual index or missing creation/activation provenance | Reject managed cleanup; name shape alone is not ownership |
| Replacement under the same name or changed metadata/settings/mapping | Reject conflict; never adopt an unrelated incarnation |
| Unexpected aliases | Reject destructive ownership proof |
| Already absent | Complete only from durable managed authorization plus explicit exact-name absence observation |

DELETE acknowledgement is followed by absence reconciliation. Tests cover malformed
absence, conflicting delete responses, unavailable observations and worker death after
the external side effect. Out-of-band administrative replacement cannot be atomically
fenced by PostgreSQL; external write credentials must be restricted to the managed path.

The final live test-volume inventory has **33 logical generations**: **25 present
physical indexes** (11 compiled plan-bound, 14 legacy) and **8 creating identities with
no index yet**. Read-only verification checked every present index against its expected
PostgreSQL-bound artifact/ownership or fixed legacy mapping/settings, including absence
of aliases, and recorded its physical UUID. No remaining physical platform index lacks
a logical reference. This inventories the retained test volume, not a production estate.

An initial inventory found one empty legacy index from this run's timed-out
`missing_hits` fixture creation after its ordinary teardown had removed the logical row.
Its exact name/generation came from the failure trace. After checking expected legacy
mapping/settings, UUID, no aliases, zero documents, no PostgreSQL reference and no
pending engine task, the isolated test fixture resource was deleted and exact-name
absence verified. No other retained index was deleted. This fixture cleanup does not
authorize general legacy or abandoned managed-generation cleanup through Task 15.
See [physical proof](release-evidence/physical-proof.json) and
[fixture cleanup](release-evidence/fixture-cleanup.json).

This is title-search foundation qualification; filters, same-offer semantics, facets,
sorts, cursor/PIT behavior and compiled runtime configuration remain release blockers.

## I. Migration qualification

Historical migration definitions and head `0038` were not changed. Fresh isolated
database migration to head passes. A new populated upgrade starts at `0028`, provisions
a tenant/source and accepts a real app-role mutation, then upgrades to head and checks
exact canonical/receipt/journal/outbox JSON equality.

The fresh schema is compared against an empty `0038 → 0028 → 0038` round trip and the
populated upgrade. The inventory includes relations, columns/defaults/ACLs, constraints,
indexes, RLS policies, function definitions/ACLs and triggers. Task 15 tests separately
exercise fresh install, `0037 → 0038`, empty `0038 → 0037 → 0038`, runtime privileges
and refusal to downgrade away cleanup evidence. Other generation tests cover their
evidence-preserving downgrade guards. Refusal is the safe expected outcome.

Scratch databases are uniquely named and dropped after the test; existing dependency
volumes are retained. These development downgrade tests do not authorize production
evidence deletion or certify arbitrary populated downgrades.

## J. Defects discovered

| Classification / defect | Root cause and impact | Fix and regression evidence |
|---|---|---|
| REQUIRED FIX — malformed search observation accepted | `lexical_search` defaulted missing response members, allowing HTTP 200 `{}` or missing `hits` to become empty success. This concealed retrieval corruption/unavailability. | Require a JSON object, typed timeout/shard metadata, hit-list structure and object hits before existing source checks. Public API returns 503. Seven parametrized regressions corrupt actual engine responses; all failed before the fix and pass afterward. |
| REQUIRED FIX — fresh migration test environment incomplete | The Compose test process did not receive `WORKER_DB_PASSWORD`, required by historical role migration `0003`. Two standalone fresh-install tests failed before reaching their assertions. | Pass the existing environment setting into the test service. Both original migration tests pass without changing migration code or skipping checks. |
| REQUIRED FIX — static/document checks failed | Two P0 analysis scripts had formatting/import issues and an unused local; documentation inspection found Windows-1252 punctuation bytes in four P1 Markdown files. | Format scripts, remove only the unused local, and preserve document text in UTF-8. Traffic-analysis output matches the original exactly on the recorded fixture. Whole-repository static checks and UTF-8 inspection pass. |
| RELEASE BLOCKER — runtime contract gaps | Completed infrastructure milestones were broader in number than the actual public product/ingestion surface. Missing capabilities fail the roadmap exit, despite green implemented-subset tests. | Documented in A; no invented feature implementation or reduced release contract. Requires the declared product slices and their acceptance evidence. |
| RELEASE BLOCKER — plan-bound drift recovery gap | Uniqueness and immutable C/D resources allow only one attempt per generation. The safe stale result has no fresh-attempt public successor; never-activated cancellation lacks Task 15 cleanup provenance. | Preserved safety/evidence invariants; documented concrete gap. Existing post-C/post-D mutation tests reproduce `needs_catchup` and duplicate recovery of old D. Requires an explicit attempt/provenance/reclamation contract, not an in-place evidence rewrite. |
| RELEASE BLOCKER — unresolved release boundary and qualification evidence | Living roadmap and frozen handoff differ on production timing; neither the missing product gates nor required hardening/pilot evidence is supplied by local tests. | Recorded both boundaries without weakening either. Requires explicit scope reconciliation and actual applicable campaigns before a release claim. |
| RELEASE BLOCKER — final dependency stability gate failed | OpenSearch administrative calls exceeded the unchanged five-second read budget; initialization/teardown failed before the intended assertions. Two additional compiled setup attempts did not complete. The deeper resource/scheduling cause is not proved. | No deadline increase, fixture retry or infrastructure resize was used to manufacture a pass. Preserve the failed run, stabilize the measured dependency profile, then rerun the full gate. The existing failed cases remain regression gates. |

No authentication, RLS, lease, versioning, ownership or concurrency guarantee was
weakened. Two inherited deprecation warnings are NON-BLOCKING FOLLOW-UP dependency
maintenance; dependency constraints were not changed during qualification.

The first full run exposed one test-double incompatibility: the serving-contract query
capture returned `{"hits":{"hits":[]}}`, omitting actual engine timeout/shard metadata.
The response guard correctly rejected it. That test now wraps a **real engine request**
to an actual prepared index; all original mapping/query/filter/sort/limit assertions
remain. This strengthens integration realism instead of relaxing the guard or test.

## K. Tests

All commands ran from the repository root against the real Compose PostgreSQL and
OpenSearch test services, with a rebuilt image for the final full suite. No `.env` was
present, so the explicitly supplied `.env.example` is local qualification configuration.

Initial broad focused command:

```sh
docker compose --env-file .env.example --profile test run --rm tests pytest -q -p no:cacheprovider tests/test_generation_cleanup.py tests/test_generation_cleanup_migrations.py tests/test_generation_retirement.py tests/test_generation_rollback.py tests/test_plan_generation_activation.py tests/test_search.py tests/test_projection.py
```

Result: **137 passed, 2 failed, 0 skipped, 2 warnings**, exit **1**, **699.73 s**.
Both failures were the missing migration credential described in J, not ignored
assertions. Both tests passed in the corrected focused run and are included in the
final suite.

Corrected focused command against current mounted source:

```sh
docker compose --env-file .env.example --profile test run --rm --no-deps -v "$PWD:/workspace:ro" -w /workspace -e PYTHONPATH=/workspace/src tests pytest -q -p no:cacheprovider tests/test_release_qualification.py tests/test_search.py tests/test_generation_cleanup_migrations.py
```

Result: **25 passed, 0 failed, 0 skipped, 2 warnings**, exit **0**, **85.60 s**.
Groups: 10 cross-cutting release tests, 13 search tests, 2 cleanup migration tests.
The 17 added cases comprise 7 malformed search cases, full-route authentication,
live RLS/definer privilege audits, schema/data upgrade checks, 5 worker kill cases,
and one terminated canonical transaction.

The seven malformed-response regressions also ran against the pre-fix image:
**7 failed**, demonstrating the original false-success defect. An intermediate local
patch placed a guard in a similar helper; Ruff detected the incorrect variable reference
and that patch was corrected before the passing focused run and full-suite image.
Development/red runs are not passing release evidence.

Final full command:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

This invokes the repository's test-service gate: Ruff formatting and lint over
`src tests migrations`, strict mypy, then `pytest -q -p no:cacheprovider`. It includes
the unchanged four-process projection concurrency/deadline checks, all existing
generation/canonical/snapshot/reconciliation/security tests and the new regressions.
Exact final result is recorded in O.

The first full run was **604 passed, 1 failed, 0 skipped, 2 warnings**, exit **1**,
**1240.52 s (20:40)**. Its sole failure was the incomplete serving-contract test double
described in J. After correction, the focused command below passed **14 tests**,
**0 failed, 0 skipped, 2 warnings**, exit **0**, **46.68 s**:

```sh
docker compose --env-file .env.example --profile test run --rm --no-deps -v "$PWD:/workspace:ro" -w /workspace -e PYTHONPATH=/workspace/src tests pytest -q -p no:cacheprovider tests/test_serving_baseline.py::test_contract_matches_real_mapping_and_query_builder tests/test_search.py
```

The final full run uses a newly rebuilt image containing that correction, not a rerun
of only the failing test. It exposed the dependency stability blocker in A and reports
**600 passed, 5 failed, 0 skipped, 1 error, 2 warnings**, exit **1**, **1455.01 s (24:15)**.
Failed runs remain part of this record. The failed cases are:

- `tests/test_generation_rollback.py::test_rollback_is_durable_idempotent_and_canonically_caught_up`
- `tests/test_generation_rollback.py::test_physical_index_identity_and_structure_fail_closed[settings-GENERATION_SETTINGS_MISMATCH]`
- `tests/test_plan_generation_validation.py::test_post_c_authority_and_topology_changes_are_invalidated[authority_generation]`
- `tests/test_search.py::test_malformed_engine_response_never_becomes_empty_success[missing_hits]`
- `tests/test_search.py::test_malformed_engine_response_never_becomes_empty_success[invalid_hits]`

The teardown error belongs to the last case. No test was skipped, removed or retried
inside a fixture to mask these outcomes. Subsequent read-only diagnostics do not
replace this full-suite result.

Historical P0 Node/PowerShell performance campaigns and P1 manual PowerShell restart
scripts were inspected, not reclassified as newly executed production campaigns.
No separate hosted CI workflow is present; the Compose test-service gate was executed.

## L. Static verification

Additional complete-repository command:

```sh
docker compose --env-file .env.example --profile test run --rm --no-deps -v "$PWD:/workspace:ro" -w /workspace -e PYTHONPATH=/workspace/src tests sh -c 'ruff format --check . && ruff check . && mypy'
git diff --check
```

Final result: **276 files already formatted**, Ruff lint **passed**, strict mypy
**95 source files passed**, and `git diff --check` **passed**. UTF-8 decoding of all
**69 documentation Markdown files** passed; the P0 traffic analyzer's fixture output
was byte-for-byte identical before and after the formatting/unused-local cleanup.
The project strict configuration remains unchanged; no excludes or relaxed types
were added. Whole-repository checking covers the older P0 analysis scripts in addition
to the standard test-service paths.

## M. Documentation and operational readiness

Added [operating instructions](OPERATIONS.md) for dependency order, migration/head
checks, API and worker roles, local provisioning/revocation, canonical recovery,
snapshot completion/apply, serving/rollback/retirement/cleanup, diagnostics, retry and
terminal states, resource ownership, safe volume retention and remaining production
gates. API readiness verifies PostgreSQL/schema, not OpenSearch search availability.
Example credentials/TLS are explicitly local-only. There is no general force-success
or terminal-work reset API, and no qualified production backup/restore procedure.

Updated the living roadmap and README to link the blocked decision and runbook;
updated generation-planning diagram/head references to current implementation; repaired
document encoding. Historical task-specific notes remain historical, rather than
rewriting their original boundaries as present release claims.

An operator can run and diagnose the implemented local foundation with these
instructions. That does not establish production HA, secret distribution, admission,
recovery objectives, restored backup correctness or a measured operating envelope.

## N. Known limitations

Only these are non-blocking for the intended lexical foundation boundary:

- Future Persian relevance, semantic/hybrid retrieval, recommendations, image search,
  conversational/agent products and dedicated/multi-region placement remain later phases.
- Retirement and cleanup are explicit operations. An automatic retention count or TTL
  was not authorized and is not needed to claim the existing explicit cleanup contract.
- Legacy/replacement resources with uncertain provenance are rejected for managed
  rollback/cleanup. Safe refusal is intentional; it is not permission to delete by prefix.
- Existing Starlette/httpx and AnyIO deprecation warnings need dependency maintenance.

Missing P1 capabilities, online drift recovery, abandoned managed-resource reclamation,
production evidence, dependency stability and the release-boundary mismatch are blockers
in A, not limitations.

## O. Full-suite result

Latest complete run: **600 passed; 5 failed; 0 skipped; 1 teardown error; 2 warnings;
exit code 1; pytest runtime 1455.01 seconds (24:15)**. Compose startup and static preflight
are outside that pytest runtime. The error is additional teardown failure
on an already failing case, not a 606th test; **605 tests** were collected. The failed
cases and setup/teardown causes are recorded in K and A.

Environment: Python **3.12.13**, PostgreSQL **17.9**, OpenSearch **3.8.0**;
FastAPI **0.141.1**, Pydantic **2.13.5**, SQLAlchemy **2.0.52**, psycopg **3.3.5**,
Alembic **1.20.0**, httpx **0.28.1**, pytest **9.1.1**, Ruff **0.16.7**, mypy **1.20.2**.
The two inherited warnings concern Starlette's httpx TestClient integration and the
AnyIO BlockingPortal alias. They are not application/test failures.

Passing focused/static logs, both full-run failure records and preservation hashes are retained in
[release evidence](release-evidence/). The final image's adapter, serving-contract test,
release tests and crash probe were checked against the working files by SHA-256.

## P. Worktree preservation

Initial dirty paths and content hashes were captured before editing. Existing Task
6–15 source, migrations `0037`/`0038`, tests and design records remain intact. Shared
README/roadmap edits add the qualification outcome; the OpenSearch adapter change
adds only the lexical-response guard alongside inherited Task 15 work. Final hash
comparison is recorded in the qualification evidence.

All **32 initially dirty files** still exist. **28 are byte-for-byte unchanged**;
README/roadmap add qualification status, the adapter adds a response guard, and the
serving-baseline test retains its assertions while capturing a real engine response. The two
uncommitted retirement/cleanup migrations retain their original hashes. Added release
regressions do not modify the inherited Task 6–15 test contracts.

No reset, stash, destructive clean, commit, migration rewrite, dependency-volume
deletion, concurrency reduction, deadline increase, test skip or guarantee relaxation
was used. The worktree remains intentionally uncommitted.

## Q. Final P1 qualification decision

**P1 cannot be marked release-qualified. P1 remains IN PROGRESS.** Tasks 6–15 remain
COMPLETE at their existing boundaries. Close the explicit product, drift recovery,
release-boundary and applicable operational/pilot gates in A, then qualify the resulting
full system. Passing focused checks do not waive the failed full gate or missing exits.

## Task 16 follow-up evidence

The [dependency/fixture investigation](FULL_SUITE_STABILIZATION.md) retains this
qualification's historical failed runs. An unchanged full reproduction subsequently
passed all 605 tests in 1064.36 seconds, with two warnings, exit 0 and no added
logical generation/index resources. The five exact historical failing cases also
passed in isolation. Reproduced ownership defects have targeted corrections; the
causal link between Docker runtime socket/memory buildup and the original engine
stalls remains unproven. These passes do not yet close blocker 4 or qualify P1.
Task 16's final matrix and decision are recorded in the follow-up document.

Task 16's final corrected full gate passed 616 tests (two warnings, exit 0,
1125.52 seconds), followed by an expanded 180-test confirmation (two warnings, exit 0,
287.37 seconds). Both session-end resource audits passed; post-run inventories retained
existing generation/index identities and no other client sessions or advisory/waiting
locks. Static verification passed. **Task 16 remains BLOCKED:** the original transport
instability was not reproduced and its cause remains unestablished. The unchanged
605-test original image also passed before these fixes. Blocker 4 and P1 release
qualification remain open; see the linked investigation for exact commands, ownership
corrections, resource measurements and limitations.


## Task 16B external environment boundary — 2026-10-03

**Task 16 remains BLOCKED; blocker 4 remains open.**
[Docker transport qualification](DOCKER_TRANSPORT_QUALIFICATION.md) attributes
continuing UNIX engine-socket accumulation to Docker Desktop 4.36.0's VM lifecycle
health-probe path, independently of repository test/services activity. A subsequent
global VM OOM killed the test OpenSearch container. This narrower external failure
does not reproduce the original five-second construction/deletion stalls. No supported
platform correction, bounded-resource qualification or two new full-suite passes
are established. The earlier 616-test and 180-test passes are not new Task 16B
qualification. Task 17 and other P1 blockers were not worked on; P1 is not
release-qualified.


## Task 16C upgrade qualification — 2026-10-03

**BLOCKED before installation.** The user authorized upgrading Docker Desktop and
confirmed that the agent should perform the installation. The actual host requires
administrator authentication (`sudo -n true`: password required). The official current
release package requests return HTTP 403 with an explicit country restriction; the
existing configured local proxy is unavailable. No package was downloaded/verified
locally, no upgrade was installed and Docker Desktop was not restarted.

The final 4.36.0 baseline records 136,956 retained engine socket pairs, lifecycle/daemon
FDs 137,048/137,049, combined RSS about 4.97 GiB and only 956 KiB free VM swap.
The current official release candidate is 4.93.0/build 240920; it remains uninstalled
and unqualified. New idle/service/CRUD observations, focused/generation qualification
and both full-suite runs await the actual upgrade. Static verification passed.

The [installation handoff and qualification sequence](task16c-evidence/INSTALLATION_HANDOFF.md)
retains exact baseline/version/access evidence and the official installation sources.
The revised completion gate permits qualification of a corrected, supported, bounded
environment with two green full runs on the same runtime even if the exact historical
request remains forensically unresolved. That gate is not yet satisfied. Existing
Task 16/16B measurements and original document contents are preserved; application
guarantees, deadlines and concurrency remain unchanged. Task 17 was not started.


## Full-suite attempt after closing host apps — 2026-10-03

At the user's direction, stopped eight other user application/background processes
and reran the unchanged full Compose test command without restarting Docker Desktop.
Host available RAM rose to about 18 GiB, but the Docker VM retained its roughly 8 GiB
allocation and approximately 5 GiB of daemon/lifecycle RSS. OpenSearch became healthy,
then a new global VM OOM killed its Java process. All 616 tests errored at session
setup before application assertions; zero passed/failed/skipped, two warnings, exit 1,
176.69 seconds pytest time and 594.89 seconds total command time. Formatting, lint
and strict typing passed. The session inventory's engine request failed after the kill.

Classified retained engine sockets increased 140,721 → 141,180. PostgreSQL retains
33 generations/60 tenants with no other client sessions or advisory/waiting locks.
The [reduced-contention evidence](reduced-contention-evidence/README.md) retains full
logs, new OOM/kernel evidence, resource samples and exact commands. Closing host apps
was insufficient for this VM allocation; no RAM/deadline/concurrency change or runtime
reset was applied. Task 16 remains BLOCKED and overall P1 release qualification is
not claimed.


## Expanded Docker resources and repeated full runs — 2026-10-03

At the user's direction, allocated all eight logical CPUs, 24 GiB RAM and 4 GiB
swap to Docker. Backed up the original host settings and restarted Desktop once
to activate them; persistent volumes were preserved. Docker reports 23.47 GiB
usable RAM. Desktop remains 4.36.0/build 175267, not an upgraded supported runtime.
The restart also cleared the accumulated socket population, so resource expansion
and runtime reset are confounded.

The unchanged full Compose command passed twice on the same runtime with **no
restart/reset between runs**: each had 616 passed, 0 failed/errors/skipped,
2 warnings, exit 0. Pytest times were 956.21 s and 925.19 s (total command times
988.30 s and 960.60 s). Both existing session teardown audits passed. Baseline and
post-run resource identities match: 33 generations, 60 tenants, 25 test-prefixed
index names/UUIDs and six PostgreSQL databases; no unexpected database clients,
advisory/waiting locks or surviving workers. OpenSearch remains healthy.

Minimum sampled VM available RAM was 20.46 GiB, with zero swap use. Nevertheless,
retained engine pairs grew 14 → 1,200 → 2,206 across activation and the two runs.
A further 300.206-second idle observation added 300 pairs (2,282 → 2,582;
0.9993 pairs/s). The old leak remains unbounded. Five transport cycles had no
errors; their maximum request time was 0.314 s under the unchanged five-second
budget. Whole-repository Ruff and strict mypy passed, and inherited work was
preserved. No application deadlines, retries, concurrency or assertions changed.

The [expanded-resource evidence](expanded-resource-evidence/README.md) retains
both full logs, socket ownership, periodic memory/FD samples, exact runtime
versions, transport timings and final inventories. Increased resources support
current development testing; they do not close the supported environment gate.
The allocation remains in effect. Task 16 remains **BLOCKED**; no overall P1
release qualification or Task 17 work is claimed.


## Task 16C supported environment qualification completed — 2026-10-03

**Task 16 COMPLETE.** This entry supersedes the earlier historical BLOCKED statuses
for the full-suite/dependency environment gate. It does not qualify the overall P1
release or begin Task 17. The [Task 16C qualification report](task16c-vpn-upgrade-evidence/QUALIFICATION_REPORT.md)
retains exact results, resource boundaries, causality limits and all raw evidence.

Docker Desktop 4.36.0/build 175267 remains the proven broken baseline: approximately
one retained engine pair per second, more than 136,000 accumulated pairs, about
4.97 GiB daemon/lifecycle RSS, exhausted VM swap and confirmed global OOM kills of
OpenSearch. More RAM allowed green runs but did not remove that leak.

The official, checksum-verified Docker Desktop **4.93.0/build 240920** upgrade is
installed on Ubuntu 24.04: Engine 29.8.1, Compose 5.5.1, kernel 7.0.14-linuxkit,
containerd 2.3.5, runc 1.5.1 and docker-init 0.19.0. The user's resource allocation
of eight CPUs, 24 GiB RAM and 4 GiB swap is preserved. Persistent volumes/data were
backed up and retained. The existing VPN profile was used only for the official
download and is now stopped, without global proxy/TUN changes.

The old lifecycle-server is absent. The actual engine path is now
`/var/run/docker.raw.sock`, primarily dockerd PID 244 ↔ initd PID 134. The old-path
probe was repeated and an all-process audit additionally covers the new path; it
is not sufficient to infer a fix from zero old-path sockets. Initial idle pairs
were 21 → 20 over 60.062 seconds with endpoint reuse/disappearance/replacement;
service-only pairs stayed 25 → 25 over 150.347 seconds. Uninterrupted qualification
recorded 18–28 pairs over
2766.608 seconds, minimum 20.285 GiB
VM available memory and zero VM swap use. No fresh HTTP-method trace establishes
whether `HEAD /_ping` remains; no official exact-bug-fix claim is made.

The historical five tests passed (20.38 s); all 272 generation tests passed
(644.55 s), and 11 lifecycle regressions passed (7.16 s). Each passed with zero
failures/errors/skips, two warnings and exit 0. Both unchanged full commands passed
with **616 passed, 0 failed/errors/skipped, 2 warnings, exit 0**: pytest
857.73 s and 872.38 s
(total command 883.04 s and 897.51 s).
The same VM boot ID and daemon/supervisor/OpenSearch process start identities
persisted; **no restart/reset/manual socket clearing occurred between runs**.
The final 300.001-second idle observation remained bounded,
where the old defect would add about 300 connections.

| Boundary | Engine pairs | dockerd FDs | initd FDs | dockerd RSS MiB | initd RSS MiB | VM available GiB | VM swap used KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before Run 1 | 25 | 79 | 175 | 130.65 | 192.99 | 20.752 | 0 |
| After Run 1 / before Run 2 | 25 | 79 | 175 | 132.05 | 193.03 | 20.803 | 0 |
| After Run 2 | 25 | 79 | 177 | 131.22 | 193.16 | 20.666 | 0 |
| After final idle | 25 | 79 | 175 | 132.14 | 193.17 | 20.737 | 0 |

Two five-cycle transport probes recorded 60 requests with
zero errors/timeouts under the unchanged five-second budget. All owned diagnostic
indexes were removed. Persistent identities remained exactly 33 generations,
60 tenants, 25 inherited test index names/UUIDs and six PostgreSQL databases;
PostgreSQL retained no other clients/advisory/waiting locks, session teardown audits
passed and OpenSearch remained healthy without an OOM kill.

The initial generation batch is explicitly retained as failed (271 passed, one
failed, pytest 2347.70 s). An independently recorded 1704-second host suspend
interrupted a 1704.522-second create request and produced a matching telemetry gap.
The single test subsequently passed (7.38 s), then the entire batch and both full
runs passed with a temporary sleep/idle/lid inhibitor. No test contract or persistent
power setting changed. Docker/dependencies were not restarted for this recovery.

The exact historical delayed PUT/DELETE request remains forensically unresolved.
The proven old platform leak/resource exhaustion/OOM and supported replacement's
bounded repeated qualification satisfy the revised Task 16C gate. The supported
project qualification environment is Docker Desktop 4.93.0/build 240920 with this
allocation; later supported releases must pass the same gate. Version 4.36.0 and
periodic restart workarounds do not qualify.

Whole-repository Ruff formatting/lint and strict configured mypy passed (286 files,
95 source files), as did the full-command preflight. Final `git diff --check` and
preservation evidence accompany the report. All 629 inherited files remain intact:
625 byte-identical and these four documents append-only with original prefixes
preserved. No application, tests, migration, Compose, timeout, concurrency, retries
or assertions changed; no reset/stash/revert/destructive clean/stage/commit occurred.

This closes only the P1 Task 16 supported test-environment gate. The other release
capability, drift recovery, restore, pilot and production qualification boundaries
retain their previous status and are not completed by two green test runs.


## Task 17 durable recovery and abandonment — 2026-10-03

Task 17 implements fresh immutable plan-bound recovery attempts and explicit
never-served abandonment with the existing Task 15 reclamation worker. See the
[design and final qualification](DURABLE_GENERATION_RECOVERY_AND_ABANDONMENT.md)
for exact results and the Task 17 decision, and [raw evidence](task17-evidence/)
for retained commands, logs and preservation checks. Task 16's supported test
environment remains qualified. This closes only the drift/reclamation blocker if
Task 17's focused/full/static gates pass; capability parity, performance, restore,
pilot and production-boundary reconciliation retain their prior status.

Task 17 final decision: **COMPLETE**. Exact full suite: 664 passed, 0 failed,
0 skipped, 0 errors, 2 warnings, exit 0; pytest 1017.9 s and command
1045.733 s. All 319 existing lifecycle regressions, 48 new tests,
whole-repository Ruff, strict mypy and preservation checks passed. This closes
only canonical drift/reclamation, without claiming overall P1 qualification.

## Task 18 search/catalog/ingestion capability parity — 2026-10-03

**Task 18 BLOCKED. Capability-parity blocker remains OPEN; P1 remains IN PROGRESS.**
The [dedicated capability matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md)
reconciles roadmap, frozen P0 handoff, public APIs, canonical storage, projections,
serving and existing/new qualification. Promised P1 features were not moved to later
phases merely because they are absent.

Task 18 implements four corrections: bounded streaming snapshot manifest completion,
explicit unsupported/duplicate search-parameter rejection, strict engine candidate
identity/type/duplicate/bound checks, and title equality against current canonical
metadata during serving. PostgreSQL canonical truth, source-owned reads, existing
queues, full-document projection, B/C/D provenance, retained rollback, retirement,
cleanup, Task 17 recovery/abandonment, RLS and immutable history remain authoritative.
No migration is added; schema head remains `0039`.

The actual public surface has 63 operations, item-only/title-only platform-CAS
mutation schemas and one search parameter (`q`). The runtime still does not consume
compiled filter/facet/sort/weight/cursor contracts. Catalog taxonomy/category,
brand/model, group/offer/inventory/same-offer/dedup families and native/bulk/object-backed
imports with two distinct full-shape connectors remain required, incomplete P1 work.
READY staging and bounded apply do not claim whole-catalog atomic serving publication.

Two new executable contract failures remain:

1. **Declared ZWNJ-to-space normalization:** published `می\u200cرود` does not match
   `می رود`. Actual mapping rule bytes contain a trailing space which OpenSearch
   strips. Real analysis yields one token; escaped rules yield the intended two.
   Safe correction needs versioned compiler/index semantics with backward verification
   and applicable forward migration qualification, preserving existing fingerprints.
2. **Tenant-wide versus source-scoped serving:** a different valid registered source
   in the same tenant receives no owner-source published hits because the serving
   canonical join applies source RLS. Canonical source-read isolation must remain;
   a qualified tenant-wide serving authority/read path is not implemented.

Both failing tests remain active. They are not skipped or xfailed. The new suite also
proves public create/publication/replace/patch/delete/recreate/visibility behavior,
independent incremental/managed-rebuild search equivalence, recovery/rollback search,
Unicode cases, malformed candidate failures, 20-candidate stable tie ordering,
concurrent real mutations/completion and SIGKILL durability boundaries. Those passes
qualify the delivered slice, not absent richer profiles.

Exact required full command:

```bash
docker compose --env-file .env.example --profile test run --rm tests
```

Result: **698 passed, 2 failed, 0 skipped, 0 errors, 2 existing warnings, exit 1**.
Pytest runtime **1087.90 s**; total command runtime **1112.876 s**. All **664 pre-existing
tests passed**; both failures are new Task 18 counterexamples. The separately captured
existing lifecycle/security/migration batch passed **116 tests, 0 failed/skipped/errors,
2 warnings, exit 0**, pytest **114.18 s**, total command **127.078 s**; see
[regressions.json](task18-evidence/regressions.json). The full release gate is not green.

Focused Task 18 runs: first **26 passed / 3 failed** (55.18 s); after correcting
new worker helpers, **34 passed / 2 failed** (70.72 s). No pre-existing assertions,
timeouts or timing limits were weakened. Whole-repository Ruff format/check passed
(**301 Python files**) and strict mypy passed (**98 source files**); `git diff --check`
passed. Raw failed runs, full output, analyzer probe, public contract, Task 18-only
source delta and inherited preservation are retained in [task18-evidence](task18-evidence/README.md).

This task closes no overall capability-parity release blocker. Required versioned
analyzer delivery, serving authorization reconciliation and broader product/ingestion
implementation remain open. Production/performance/restricted-traffic/restore/HA/pilot
evidence and the living-roadmap/frozen-handoff production-timing conflict also remain
open. Tasks 16 and 17 retain their prior COMPLETE status; these Task 18 product failures
do not retroactively reopen their qualified boundaries.


## Task 18 continuation — original blockers resolved, parity still blocked

This section supersedes the preceding Task 18 executable-failure and schema-head
statements. **Task 18 remains BLOCKED; P1 remains IN PROGRESS.** The capability-parity
release blocker is open because required product/ingestion rows are not implemented.
The two original executable failures are closed by implementation, with their tests
unchanged and active.

Independent pre-change reproduction: Unicode **3 passed / 1 failed**, pytest 17.54 s,
command 37.500 s; tenant/source authority **1 failed**, pytest 14.11 s, command 30.863 s.
Both exited 1 with zero skips/errors and two existing dependency warnings. Evidence
is retained in `task18-evidence/continuation-repro-zwnj.*` and
`task18-evidence/continuation-repro-authority.*`.

Migration **0040** adds bounded tenant serving proofs and immutable analyzer-version
provenance. PUBLIC and worker execution are denied for the serving-proof function;
canonical forced RLS and source-owned canonical reads stay restricted. Current
canonical title, incarnation, head, projection and visibility evidence remain required.
The fixed request stays resource-pinned across concurrent serving changes.

New analyzer/compiler semantics **1.1** use correctly escaped ZWNJ-to-space rules.
Space, ZWNJ, repeated/mixed whitespace and supported NFC/digit/Arabic/Persian behavior
are qualified at index/query time. New compilations default to 1.1; historical retry
identities retain their durable version. Existing 1.0 generation/artifact/fingerprint
and rollback semantics remain unchanged. Plan/construction/B/C/D/activation use the
same architecture. Populated upgrade, historical pending abandonment/cleanup, safe
old-version downgrade/reupgrade and new-provenance downgrade refusal are qualified.

The updated [Task 18 matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) explicitly
keeps configured fields/weights, filters, facets, sorts/same-offer behavior, cursor/PIT
pagination, richer catalog/taxonomy/groups/offers/inventory and reference fan-out,
native ordering, asynchronous bulk, object-backed imports, full-shape connectors and
broader atomic snapshot-scope serving **REQUIRED FOR P1 / BLOCKED**. None is moved to
a future task or labelled optional. Later semantic/prediction/personalization/
conversational/MCP/image features and explicitly deferred deployment tiers remain
**EXPLICIT POST-P1** under the roadmap/frozen handoff.

No full-suite pass can close those absent capabilities. Production/performance,
restricted traffic, restore/HA/pilot evidence and production-timing reconciliation
also remain required release work. Tasks 6–17 keep their previously qualified scopes.
Final run counts, runtimes and preservation are recorded below and in
`task18-evidence/continuation-qualification.json`. All failed runs remain available.

### Final Task 18 continuation executable qualification

Exact full gate:

```bash
docker compose --env-file .env.example --profile test run --rm tests
```

**715 passed, 0 failed, 0 skipped, 0 errors, 2 warnings, exit 0.** Pytest runtime
**1116.92 s**; total command runtime **1151.001 s**. The two warnings are the existing
Starlette/httpx and anyio deprecations. Raw output and exact command are retained in
`task18-evidence/continuation-full-final.log` and `.json`.

The unchanged original Task 18 cases plus new remediation cases: **51 passed**, zero
failures/skips/errors, two warnings, exit 0; pytest **156.30 s**, command **180.382 s**.
Relevant catalog/publication/snapshot/search/projection and Tasks 6–17 regressions:
**382 passed**, zero failures/skips/errors, two warnings, exit 0; pytest **1242.90 s**,
command **1267.155 s**. The final full gate covers the latest production code and
adapter-stub compatibility change; the earlier regression run preceded the typed
compiler-name preservation refinement, which the focused and full runs cover.

Retained failed full gate: **713 passed, 2 failed**, zero skips/errors, two warnings,
exit 1; pytest **1353.79 s**, command **1408.239 s**. The legacy outage test's injected
stub had a one-argument signature after version-specific verification gained a
second argument; its signature was corrected, preserving assertions and timing
bounds. The cleanup case failed in validation setup before its process checkpoint
because no work was claimable. Its cause remains unconfirmed; it passed in the
382-case regressions, targeted rerun and final full gate. No timing limit was changed.
Targeted cleanup/legacy-validation rerun: **31 passed**, zero failures/skips/errors,
two warnings, exit 0; pytest **81.87 s**, command **96.299 s**.

Whole-repository Ruff format/check passed on **304 Python files**. Strict mypy passed
on **98 source files**; the combined static command took **26.343 s**, exit 0.
`git diff --check` passed. No static configuration or exclusions were weakened.

Preservation: **562** inherited changed/untracked files have hash-verified recoverable
originals; **538** remain byte-identical, **24** contain authorized continuation
changes, and none is missing. The original 36-case file and SIGKILL probe, all 39
historical migrations and the staging area are unchanged. No stage/commit/reset/
stash/revert/clean operation was performed. Exact hashes are in
`task18-evidence/continuation-preservation.json`; the isolated implementation diff is
`task18-evidence/continuation-source.diff`.

**Executable blockers: closed. Overall Task 18 capability-parity blocker: open.**
The 14 required blocked matrix rows remain required and unimplemented/unqualified.
The green local gate does not qualify missing product capabilities or production
campaigns. Task 18 remains **BLOCKED**, P1 remains **IN PROGRESS**, and no requirement
is transferred or renumbered.

## Task 18 compiled search continuation — 2026-10-04

This amendment supersedes the preceding current-capability and schema-head claims;
the earlier run results remain historical evidence. **Task 18 remains BLOCKED and
its overall capability-parity blocker remains OPEN.** P1 remains IN PROGRESS.
Starting state was the green 715-test gate, schema 0040, analyzer/compiler 1.0/1.1,
and matrix 10 qualified P1 / 14 blocked / 2 explicit post-P1.

Migration **0041** adds bounded ephemeral source-private search sessions under forced
RLS. `POST /v1/search` executes the active managed generation's immutable artifact:
weighted analyzed title and exact identifiers, item-ID string filters, configured
identifier facets/sorts and opaque PIT-backed pages. Mandatory canonical proof stays
tenant-wide and source-authenticated; canonical reads retain source RLS. No worker or
PUBLIC cursor table access is granted. Existing migrations and lifecycle audit data
are unchanged. Live-session downgrade refuses; expired-session downgrade/reupgrade
preserves generation/provenance rows.

The exact ungrouped profile admits complete queries up to 1,000 engine candidates;
overflow is an explicit admission failure. Bucket enumeration completeness is distinct
from exact eligible item counts. Sessions bind current credentials, normalized request,
compiled digest and generation version/epoch, with 120-second expiry and a concurrently
serialized limit of 16 live source sessions. Continuations reverify canonical proof.
Generation changes are checked before recompiling and comparing the request, so weight
changes yield a stale cursor rather than a misleading query-mismatch response.

New real-service tests cover ranking/configuration boundaries, independent rebuild
and incremental/retained rollback equivalence for the supported subset, string filter
types/operators, stale canonical facets, explicit zero and incomplete bucket windows,
multi-engine-batch traversal, cross-tenant/source replay, concurrent replay/quota,
expired/stale cursors, engine corruption and genuine pre/post-commit SIGKILL recovery.
The new two-generation fixture removes only its successor dependencies before the
shared predecessor fixture; audit foreign keys and resource-audit assertions stay active.

The [current matrix](SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) has **12 qualified P1,
12 blocked and 2 explicit post-P1**. The configured fields/weights and explicitly
admitted ungrouped cursor rows now qualify. Numeric/range/boolean-valued richer
filters, multi-entity/offer/group facets, same-offer sorts, all richer catalog families,
reference fan-out/grouping, native ordering, whole-snapshot replacement, asynchronous
bulk, object imports, full-shape connectors and richer-profile parity remain required
and blocked. Item-ID `exists` booleans do not qualify boolean-valued catalog filtering.

Frozen handoff P1.4/P1.5 explicitly assigns deployed performance/traffic/restore/HA
and customer pilot campaigns to later P1 release gates. They remain P1 requirements,
and the corresponding matrix row remains BLOCKED while functional work remains
incomplete. Local correctness cannot qualify deployed/customer campaigns or settle
the pre-existing roadmap production-timing discrepancy.

Focused Task 18 run: **86 passed, 0 failed/skipped/errors, 2 warnings, exit 0**;
pytest **309.55 s**, command **320.222 s**. This run covers the original 51 cases and
35 new profile/migration cases before adding two explicit compiler-1.0 ranking cases.
Those additional cases are included in the subsequent regression and full gates.
Exact commands/output are retained in `task18-evidence/capabilities-focused-final.*`.

Retained new-profile development failures: first **19 passed / 1 failed** (wrong
delete fixture ID); second **25 passed / 2 failed** (illegal fixture lifecycle update
and observation of a non-serving adapter); third **31 passed / 3 failed** (reused
publication identity); fourth **34 passed / 1 failed / 3 teardown errors** (cursor
fence precedence and successor-baseline cleanup dependency). Tests were corrected to
use valid lifecycle/publication identities, and production cursor precedence was fixed.
No original assertion, timing budget, static configuration or resource-audit gate was
weakened. The fourth run's four owned tenants/six generations were removed with
explicit inventory checks; all unrelated resources were preserved. Raw failures and
`capabilities-fixture-recovery.{py,log}` remain available.

All 630 inherited modified/untracked originals remain hash-verified and recoverable in
`capabilities-baseline.tar.gz`. Final regression/full/static counts and exact preservation
are recorded in `task18-evidence/capabilities-qualification.json` and its linked logs.
Nothing was staged, committed, reset, stashed, reverted, cleaned or checked out over
inherited work. No Task 19 is defined or started.

### Final compiled-search continuation qualification

Exact full command:

```bash
docker compose --env-file .env.example --profile test run --rm tests
```

**752 passed, 0 failed, 0 skipped, 0 errors, 2 warnings, exit 0.** Pytest runtime
**1382.87 s**; total command runtime **1410.887 s**. The inherited 715 cases and
37 added profile/migration cases all pass. The current Task 18 files contain 88
cases (the original 51 plus 37 new cases). The two warnings remain the existing
Starlette/httpx and anyio deprecations. The suite's dependency resource audit passes.
Exact output and command are in `task18-evidence/capabilities-full-final.{log,json}`.

Relevant regressions and compiler compatibility: **138 passed**, 0 failed/skipped/
errors, 2 warnings, exit 0; pytest **198.41 s**, command **214.221 s**. The run covers
both compiler versions' ranking plus search/canonical lifecycle/publication,
rollback/configuration and migration regressions. The focused Task 18 run above
passed 86 cases; its subsequent two compiler-1.0 additions pass in these regressions
and the final full gate. No production source change followed those regressions.

Whole-repository Ruff format/check passes. The formatter reports **311 inputs**;
the retained lint file manifest contains **229 Python files**. Strict mypy passes
on **100 source files**. The full image's source/tests/migrations static gate also
passes on **223 files**. Host `git diff --check` passes. An earlier combined static
command ended at `git: not found` inside the test image after Ruff/mypy passed;
that failed command is retained, and whitespace verification ran on the host.
No static configuration/exclusion or test timing limit was changed.

Preservation: **630** inherited changed/untracked originals are hash-verified in
the recoverable baseline archive; **613** remain byte-identical, **17** have authorized
continuation edits, none is missing. All **40** historical migrations and the original
Task 18 tests/SIGKILL probe/remediation tests are unchanged. Initially clean tracked
files retain recoverable originals in Git, and the isolated implementation diff
includes their new edits. The staging area remains empty. Detailed hashes and the
current implementation diff are in `capabilities-preservation.json` and
`capabilities-source.diff`.

**Task 18 capability-parity blocker remains OPEN.** The 12 blocked matrix rows retain
their required P1 classifications. Green local execution qualifies the stated
implemented profile and preserves the baseline; it does not close missing catalog,
ingestion, connector, richer parity or operational/customer qualification.
