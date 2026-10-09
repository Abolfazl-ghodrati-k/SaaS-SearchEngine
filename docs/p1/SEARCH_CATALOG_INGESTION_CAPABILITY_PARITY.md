# Task 18 — Search, catalog and ingestion capability parity

## Final Task 18 qualification — 2026-10-08

**Task 18 capability-parity blocker is CLOSED. P1 release remains BLOCKED on
unavailable regional deployment and chosen-customer acceptance inputs.** Schema head
is `0061`. The starting baseline was 752 passing tests at `0041`, with 12 qualified /
12 blocked / 2 explicit post-P1 rows. No Task 19 was created.

Current matrix: **23 QUALIFIED P1 / 1 BLOCKED external release campaign /
2 EXPLICIT POST-P1**. All repository-owned functional capability rows are qualified.
The frozen Task 15 P1.4/P1.5 and Task 14 production boundary remains authoritative;
neither the shorter local campaign nor failed capacity measurements waive it.

The combined 48-suite regression passed: **675 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1621.27 s; total command 1645.665 s**. The exact full
Docker gate passed: **862 passed / 0 failed / 0 skipped / 0 errors / 2 warnings; pytest 1755.58 s; total command 1792.948 s**. Both unchanged dependency/session/child
resource audits passed. Ruff and strict mypy passed. Evidence is
`task18-evidence/finish-combined-regression-2.json` and `finish-full-gate-4.json`.

Implemented contracts are [rich catalog](RICH_CATALOG.md),
[public search](PUBLIC_SEARCH.md), [snapshots](SNAPSHOT_INGESTION.md),
[bulk/object imports](BULK_OBJECT_IMPORTS.md), and
[full-shape connectors](FULL_SHAPE_CONNECTORS.md). Actual measurements and failures
are recorded in [performance/restore/HA](PERFORMANCE_RESTORE_HA.md); literal customer
inputs and acceptance are in [pilot qualification](CUSTOMER_PILOT.md).

| Capability | Requirement | Public/canonical/projection boundary | Evidence | Final classification |
|---|---|---|---|---|
| Item/title create, replace, patch, delete, recreate, visibility, read and projection | REQUIRED FOR P1 | Existing CAS/incarnation/scope fences; receipt/journal/outbox; complete materializations | Public lifecycle, stale title/head/incarnation and SIGKILL tests | QUALIFIED P1 |
| Atomic publication of 1–1000 explicit caller-owned items | REQUIRED FOR P1 | Canonical scope/row locks; immutable publication evidence; ordinary workers | Publication regressions and Task 18 lifecycle cases | QUALIFIED P1 |
| Snapshot staging, immutable manifest completion and resumable bounded apply | REQUIRED FOR P1 | 100 records/chunk, 1000 chunks, 100000 items; streamed completion; bounded apply transactions | Snapshot suites, lazy digest memory bound and multibatch integration | QUALIFIED P1 |
| Atomic whole admitted snapshot-scope replacement/publication | REQUIRED FOR P1 | Old authority remains until bounded complete scope validation; one canonical authority commit covers additions, updates, removals and empty replacement; CAS/snapshot epochs fence races | test_atomic_snapshot_publication.py; test_rich_release_controls.py | QUALIFIED P1 |
| Source-owned canonical reads, receipts and checkpoint recovery | REQUIRED FOR P1 | Forced source RLS and source-qualified public reads | Canonical recovery/security regressions | QUALIFIED P1 |
| Unicode lexical title matching, including space/ZWNJ equivalence | REQUIRED FOR P1 | Analyzer semantics 1.1 (`catalog_text_v2`), NFC canonical titles/query; standard tokenizer; digit/Arabic/Persian filters | Original failing test unchanged; space, repeated/mixed whitespace, NFC and managed parity tests | QUALIFIED P1 |
| Tenant-wide authorized search and canonical title proof | REQUIRED FOR P1 | One PostgreSQL-selected, resource-pinned generation; bounded tenant serving-proof function; source canonical RLS unchanged | Original failing test unchanged; same-tenant different-source API; foreign tenant/bounds/privileges tests | QUALIFIED P1 |
| Deterministic first search window | REQUIRED FOR P1 | Fixed 20 engine candidates; score descending, exact item ID ascending; current canonical postfilter | Repeated/equal-score tests | QUALIFIED P1 |
| Configured searchable fields and weights at query time | REQUIRED FOR P1 | POST executes generation-bound analyzed title and exact item-ID fields/boosts; latest registry head cannot change active behavior | Profile ranking, immutable boundary, independent rebuild and retained rollback qualification | QUALIFIED P1 |
| Configured typed filters | REQUIRED FOR P1 | Generation-pinned typed strings/membership/existence, booleans, numeric/unit ranges, catalog references, offer and inventory fields; malformed and unconfigured combinations reject | test_rich_profile_search.py; test_extended_rich_profile.py | QUALIFIED P1 |
| Configured facets and authorized eligible counts | REQUIRED FOR P1 | Complete admitted PIT universe with canonical eligibility, offer correlation and exact distinct-item facets before grouping; stale/private candidates excluded | test_rich_profile_search.py; test_extended_rich_profile.py | QUALIFIED P1 |
| Configured sorts and same-offer correlation | REQUIRED FOR P1 | Configured ascending/descending/missing order, canonical source priority and item-ID final tie-break; selected offer is consistent across filtering, facets and sorting | test_rich_profile_search.py; test_extended_rich_profile.py | QUALIFIED P1 |
| Opaque cursor/PIT pagination and serving-fence rejection | REQUIRED FOR P1 | Complete admitted typed/grouped PIT traversal; credential, query/filter/sort, compiled profile, generation and serving-fence binding; expiry and one-use position replay rejection | test_profile_search.py; test_rich_profile_search.py; test_extended_rich_profile.py; security/crash cases | QUALIFIED P1 |
| Brand/model/category/taxonomy and groups/offers/independent inventory | REQUIRED FOR P1 | Closed typed canonical entities with owner, revision/incarnation lifecycle, pinned references, independent inventory and ordinary projection/publication | test_rich_catalog.py; test_rich_migration_history.py | QUALIFIED P1 |
| Required reverse-reference fan-out, grouping and deduplication | REQUIRED FOR P1 | Durable leased bounded reverse-edge cursors and current dependency proofs; generation-pinned grouping keys and deterministic representatives | test_rich_catalog.py; test_rich_profile_search.py; real worker/crash qualification | QUALIFIED P1 |
| Native deterministic source ordering | REQUIRED FOR P1 | Registered durable native metadata/lifecycle version floors plus explicit source priority; arrival timing and worker order confer no authority | test_rich_catalog.py; test_extended_rich_profile.py; test_capability_parity_remediation.py | QUALIFIED P1 |
| Asynchronous resumable bulk record ingestion | REQUIRED FOR P1 | Durable operation/chunk validation, per-record outcomes, bounded worker transactions, checkpoints, takeover, abort and resume | test_bulk_object_import.py; test_rich_release_controls.py | QUALIFIED P1 |
| Object-backed chunks/manifests and imports | REQUIRED FOR P1 | Owned durable object bytes, immutable checksummed manifests/chunks, bounded reads, missing/corrupt/unavailable rejection and crash resume | test_bulk_object_import.py; test_rich_release_controls.py | QUALIFIED P1 |
| File/export plus a distinct full-shape REST/webhook connector | REQUIRED FOR P1 | NDJSON export, paginated authenticated REST and HMAC notification/authoritative-refresh webhook adapters; SQLite WAL/FULL checkpoints; canonical API only | test_full_shape_connectors.py; subprocess SIGKILL cases | QUALIFIED P1 |
| Versioned analyzer/compiler evolution and historical rollback interpretation | REQUIRED FOR P1 | Immutable analyzer version; compiler 1.0/1.1; managed plan→construction→B/C/D→activation; old bytes retained | Versioned rebuild, wrong-analyzer rejection, old/new real analysis and rollback tests | QUALIFIED P1 |
| Incremental/rebuild serving equivalence for supported title profiles | REQUIRED FOR P1 | Same canonical converter and ordinary journal/outbox/index/visibility machinery | Lifecycle parity and new Unicode/compiler-1.1 parity | QUALIFIED P1 |
| Equivalence for all required richer/filter/facet/sort/cursor profiles | REQUIRED FOR P1 | Independent rebuild and retained rollback use their immutable compiled catalog/search artifacts; same-boundary observable comparisons cover typed profiles and full grouped cursors | test_rich_profile_search.py; test_extended_rich_profile.py; test_profile_search.py | QUALIFIED P1 |
| Tasks 6–17 lifecycle/security/concurrency/crash boundaries | REQUIRED FOR P1 | Existing leases, resource locks, immutable attempts and physical ownership retained | Relevant regressions plus full-suite gate in evidence | QUALIFIED P1 |
| Performance, restricted traffic, restore/HA and customer pilot campaign | REQUIRED FOR P1; separate release gates | Local actual 2M-root/100-tenant diagnostics, admission, worker/API/DB/engine failures, promotion, PITR and canonical-only restore executed; regional capacity/soak and literal customer acceptance require unavailable provider/customer access | PERFORMANCE_RESTORE_HA.md; CUSTOMER_PILOT.md; external input/context/API probes; passing and failed raw measurements | BLOCKED — external regional/customer release inputs |
| Semantic/hybrid/vector retrieval, category prediction, personalization, conversational/MCP and image features | EXPLICITLY POST-P1 | Later roadmap phases; no P1 implementation claim | Roadmap future phases | EXPLICIT POST-P1 |
| Dedicated placement/movement automation and multi-region serving | EXPLICITLY POST-P1 | Frozen handoff section 6 defers offering these tiers | Frozen handoff | EXPLICIT POST-P1 |

## Historical matrix and continuation — through 2026-10-04

The following matrix and dated reports describe the inherited implementation. Their
missing-capability statements are historical, superseded by the contracts above.


Decision: **BLOCKED**. Continuation date: 2026-10-04. Schema head: `0041`.
The two original executable blockers are fixed. Required P1 capabilities listed
below remain absent, so Task 18's overall capability-parity blocker is **open**.
This continuation belongs to Task 18. No requirement has been renumbered or
reclassified because its implementation is substantial.

## Authority and matrix closure

The frozen [P0 implementation handoff](../p0/TASK15_IMPLEMENTATION_HANDOFF.md),
sections 3 and P1.1–P1.3, explicitly requires native/CAS ingestion, bulk,
object-backed imports, groups/multiple offers/independent inventory,
reverse-reference projection, typed filters, same-offer sorting, configured facets,
and PIT pagination. The [roadmap](../ROADMAP.md) also requires catalog/taxonomy
and configuration-driven search. These are REQUIRED FOR P1, not post-P1 features.

Each row has a final classification. “QUALIFIED P1” qualifies the exact stated
implemented capability; it does not qualify the larger missing catalog product.
Historical matrix: **12 QUALIFIED P1, 12 BLOCKED, 2 EXPLICIT POST-P1**. The configured
field/weight and admitted ungrouped cursor rows close in this continuation; the
broader filter/facet/sort/catalog/ingestion/parity rows remain blocked.

| Capability | Requirement | Public/canonical/projection boundary | Evidence | Final classification |
|---|---|---|---|---|
| Item/title create, replace, patch, delete, recreate, visibility, read and projection | REQUIRED FOR P1 | Existing CAS/incarnation/scope fences; receipt/journal/outbox; complete materializations | Public lifecycle, stale title/head/incarnation and SIGKILL tests | QUALIFIED P1 |
| Atomic publication of 1–1000 explicit caller-owned items | REQUIRED FOR P1 | Canonical scope/row locks; immutable publication evidence; ordinary workers | Publication regressions and Task 18 lifecycle cases | QUALIFIED P1 |
| Snapshot staging, immutable manifest completion and resumable bounded apply | REQUIRED FOR P1 | 100 records/chunk, 1000 chunks, 100000 items; streamed completion; bounded apply transactions | Snapshot suites, lazy digest memory bound and multibatch integration | QUALIFIED P1 |
| Atomic whole admitted snapshot-scope replacement/publication | REQUIRED FOR P1 | READY is atomic; current apply changes active canonical items batch by batch; broader scope serving switch absent | Frozen handoff versus current apply audit | BLOCKED |
| Source-owned canonical reads, receipts and checkpoint recovery | REQUIRED FOR P1 | Forced source RLS and source-qualified public reads | Canonical recovery/security regressions | QUALIFIED P1 |
| Unicode lexical title matching, including space/ZWNJ equivalence | REQUIRED FOR P1 | Analyzer semantics 1.1 (`catalog_text_v2`), NFC canonical titles/query; standard tokenizer; digit/Arabic/Persian filters | Original failing test unchanged; space, repeated/mixed whitespace, NFC and managed parity tests | QUALIFIED P1 |
| Tenant-wide authorized search and canonical title proof | REQUIRED FOR P1 | One PostgreSQL-selected, resource-pinned generation; bounded tenant serving-proof function; source canonical RLS unchanged | Original failing test unchanged; same-tenant different-source API; foreign tenant/bounds/privileges tests | QUALIFIED P1 |
| Deterministic first search window | REQUIRED FOR P1 | Fixed 20 engine candidates; score descending, exact item ID ascending; current canonical postfilter | Repeated/equal-score tests | QUALIFIED P1 |
| Configured searchable fields and weights at query time | REQUIRED FOR P1 | POST executes generation-bound analyzed title and exact item-ID fields/boosts; latest registry head cannot change active behavior | Profile ranking, immutable boundary, independent rebuild and retained rollback qualification | QUALIFIED P1 |
| Configured typed filters | REQUIRED FOR P1 | POST executes configured item-ID string equals/in/exists; numeric/range/boolean-valued richer fields absent | Profile string/type/operator rejection and authority tests; richer domain absent | BLOCKED |
| Configured facets and authorized eligible counts | REQUIRED FOR P1 | Exact admitted PIT item counts after canonical proof; identifier bucket counts with explicit enumeration completeness; richer/multiple-entity/group/offer counts absent | Filtered/unfiltered/zero/stale/facet-window tests; broader domain absent | BLOCKED |
| Configured sorts and same-offer correlation | REQUIRED FOR P1 | POST executes configured identifier asc/desc and relevance with stable ID tie-break; offer-correlated sorts absent | Repeated ordering, rebuild and rollback tests; frozen offer contract remains unimplemented | BLOCKED |
| Opaque cursor/PIT pagination and serving-fence rejection | REQUIRED FOR P1 | Explicit admitted ungrouped profile: complete PIT scan or typed admission failure; source-private durable session; authenticated position/current proof/generation/credential/query/profile binding | Multibatch traversal, no loss/duplicates, replay/security/expiry/fencing/quota/SIGKILL qualification | QUALIFIED P1 |
| Brand/model/category/taxonomy and groups/offers/independent inventory | REQUIRED FOR P1 | Canonical schema and converter support only item/title; no required families or pinned references | Canonical schema, routes and frozen catalog contract | BLOCKED |
| Required reverse-reference fan-out, grouping and deduplication | REQUIRED FOR P1 | Required richer entity dependencies absent | Projection and frozen catalog/index audit | BLOCKED |
| Native deterministic source ordering | REQUIRED FOR P1 | Source registration and mutation ordering support platform CAS only | Closed ordering schema | BLOCKED |
| Asynchronous resumable bulk record ingestion | REQUIRED FOR P1 | Required operation/chunk/validate/commit/status/abort lifecycle absent | Frozen bulk API versus current routes | BLOCKED |
| Object-backed chunks/manifests and imports | REQUIRED FOR P1 | Snapshot bytes staged in PostgreSQL; no object-backed import path | Snapshot/connector audit | BLOCKED |
| File/export plus a distinct full-shape REST/webhook connector | REQUIRED FOR P1 | Existing unversioned REST fixture is title-only; full grouped/multi-offer campaign absent | Frozen integration boundary and connector audit | BLOCKED |
| Versioned analyzer/compiler evolution and historical rollback interpretation | REQUIRED FOR P1 | Immutable analyzer version; compiler 1.0/1.1; managed plan→construction→B/C/D→activation; old bytes retained | Versioned rebuild, wrong-analyzer rejection, old/new real analysis and rollback tests | QUALIFIED P1 |
| Incremental/rebuild serving equivalence for supported title profiles | REQUIRED FOR P1 | Same canonical converter and ordinary journal/outbox/index/visibility machinery | Lifecycle parity and new Unicode/compiler-1.1 parity | QUALIFIED P1 |
| Equivalence for all required richer/filter/facet/sort/cursor profiles | REQUIRED FOR P1 | Title/identifier configured subset has rebuild/incremental/rollback comparison; required richer/offer/group profiles absent | New profile parity tests plus existing title parity; richer domain absent | BLOCKED |
| Tasks 6–17 lifecycle/security/concurrency/crash boundaries | REQUIRED FOR P1 | Existing leases, resource locks, immutable attempts and physical ownership retained | Relevant regressions plus full-suite gate in evidence | QUALIFIED P1 |
| Performance, restricted traffic, restore/HA and customer pilot campaign | REQUIRED FOR P1; separate release gates | Local correctness tests do not establish deployed/customer evidence; roadmap timing conflict remains open | Release qualification | BLOCKED |
| Semantic/hybrid/vector retrieval, category prediction, personalization, conversational/MCP and image features | EXPLICITLY POST-P1 | Later roadmap phases; no P1 implementation claim | Roadmap future phases | EXPLICIT POST-P1 |
| Dedicated placement/movement automation and multi-region serving | EXPLICITLY POST-P1 | Frozen handoff section 6 defers offering these tiers | Frozen handoff | EXPLICIT POST-P1 |

## Independent reproduction and fixes

Before implementation changes, the Unicode reproduction produced **3 passed,
1 failed**, pytest 17.54 s, command 37.500 s, exit 1. The separate tenant-authority
reproduction produced **1 failed**, pytest 14.11 s, command 30.863 s, exit 1.
Both had zero skips/errors and two existing dependency warnings. Raw logs and exact
commands are retained in `task18-evidence/continuation-repro-*.{log,json}`.

The original mapping literal contained actual U+200C, `=>`, and a trailing space.
OpenSearch trims that trailing space, deleting the joining character and producing
one joined token. The new rule contains literal escaped `\u200c=>\u0020` bytes.
It emits separate words and treats ordinary, repeated and mixed space/ZWNJ input
consistently at index and query time. Canonical titles remain NFC and are returned
unchanged. The original counterexample was not changed, skipped or weakened.

Previously, engine tenant filtering admitted another source's published hit while
app canonical RLS hid the canonical row. Migration 0040 introduces
`platform.search_candidate_proofs(text,uuid,text[])`: at most 100 bounded IDs,
current tenant context, active registered credential/principal/version, tenant and
placement/generation joins, current active incarnation/head and visibility proof.
It returns only serving proof fields and canonical title in one set-based query.
PUBLIC execution is revoked; only `search_app` receives execution, not the worker.
Canonical table/partition forced RLS, source policies and canonical-read API remain
unchanged. Search independently checks all candidate revisions, incarnation, hash
and exact canonical title. The proof function does not choose serving authority;
the API selects and pins its generation before engine retrieval, including a
concurrent serving switch. No raw engine DSL or caller generation selection exists.

## Analyzer provenance and migration

Existing generations acquire immutable `analyzer_version='1.0'`; historical
artifacts, ownership fingerprints, records and analyzer rule bytes are unchanged.
New operator-created generations use 1.1. New compilation requests default to 1.1;
explicit 1.0 compilation remains available for historical compatibility. An omitted
version on an existing compilation retry returns its original durable version;
an explicit conflicting version returns `IDEMPOTENCY_CONFLICT`.

Compiler 1.1 binds `catalog_text_v2` and `zwnj_space_v2` into the hashed typed artifact.
The compiler reconstructs exact canonical versioned semantics when loading artifacts.
Plan/construction provenance carries the compiler identity, and a database trigger
binds the generation's analyzer version to it. Physical construction and subsequent
workers verify the exact generation-specific mapping/settings. Existing compiler
1.0 artifacts and old retained rollback targets keep their own semantics, including
the historical joining behavior. A rebuild is required to move them to 1.1.

Serving baselines admit two exact frozen runtime contracts/digests and bind each to
its generation's analyzer identity. No old migration is rewritten. Artifact schema
1.0 retains its JSON shape; compiler versions distinguish the analyzer semantics.
Old retirement/abandonment/cleanup snapshots remain byte-identical. Comparisons
interpret an absent historical analyzer field as 1.0; a 1.1 mismatch still fails.

Migration qualification covers fresh installs, populated 0039 upgrade, old-generation
identity preservation, pending historical abandonment/cleanup execution, exact safe
0039 downgrade/reupgrade, and explicit refusal while new-version provenance exists.
The local development migration failure and all failed runs are retained; the
successful rerun fixes SQL-driver percent handling when replacing a stored function.

## Qualification and remaining decision

The original 36-test Task 18 file is byte-identical to its continuation baseline.
Additional remediation tests qualify Unicode variants, versioned managed rebuild and
incremental mutations, historical rollback, version selection races, incompatible
physical analyzers, proof-function bounds/RLS/privileges and migration history.

Real SIGKILL still covers canonical pre-commit, canonical post-commit and engine
write before index completion. The current Task 18 bootstrap now creates analyzer
1.1 indices, so those original real-process tests exercise the corrected profile.
No new queue, alternate canonical pipeline or new durability resource was introduced;
versioned semantics use the existing generation and compiler transaction boundaries.

Final commands/counts/runtimes are recorded in
[continuation qualification](task18-evidence/continuation-qualification.json) and
[release qualification](P1_RELEASE_QUALIFICATION.md). Earlier failed evidence remains
immutable. The inherited baseline contains 562 files, all recoverable with verified
hashes in `continuation-baseline.tar.gz`; exact final preservation is separately
recorded. Nothing was staged, committed, reset, stashed, reverted or cleaned.

The preceding qualification records the 2026-10-03 continuation. The amendment below
records the 2026-10-04 implementation and does not overwrite its retained evidence.

**Task 18 remains BLOCKED even if the executable suite is green.** Richer filters,
facets, offer sorts, catalog, native ordering, asynchronous bulk, object imports,
full-shape connectors and broader atomic snapshot serving remain unimplemented.
They remain in this Task 18 matrix and are not moved to a later task. P1 remains
IN PROGRESS. The two original executable blockers are closed; overall capability
parity is not closed.

## Compiled search implementation continuation — 2026-10-04

Starting evidence is the inherited **715 passed / zero failed, skipped or errors**
gate, analyzer/compiler 1.0 and 1.1, migration 0040, and matrix **10 qualified P1,
14 blocked, 2 explicit post-P1**. Before edits, 630 inherited modified/untracked files
were hashed and archived in `task18-evidence/capabilities-baseline.tar.gz`.
Their original bytes remain recoverable and independently hash-verified.

The [compiled POST profile](PUBLIC_SEARCH.md) now executes the immutable registry
artifact through the existing PostgreSQL-selected and resource-pinned generation.
It uses the ordinary canonical/journal/outbox/materialization/index/visibility
machinery, compiler reconstruction and generation planning/B/C/D/activation/rollback.
GET remains the legacy title contract. The conservative fixed-GET serving baseline
still forces reconstruction; compiled-runtime baseline admission is not fabricated.

This explicit ungrouped profile admits at most 1,000 complete PIT candidates and
rejects overflow. Canonical proof precedes totals, facets and pages. Source-private
sessions preserve the ordered verified PIT snapshot, with current proof on every
continuation, immutable generation/configuration/request binding and 120-second
expiry. Facets disclose incomplete bucket enumeration separately from exact counts.
Required numeric/range and richer catalog, offer and grouping behavior is not inferred
from identifier tests. Same-offer correlation remains governed by the frozen Task 08
contract, and native mutation ordering remains governed by Tasks 07/13.

Migration **0041** adds only bounded ephemeral source-private sessions, forced RLS and
explicit app privileges, with no PUBLIC/worker access. Existing migrations 0001–0040
are unchanged. Populated upgrade preserves complete generation rows; live-session
downgrade refuses; expired-session downgrade/reupgrade preserves canonical/provenance
history. No new canonical entity family or ingestion authority was introduced.

New qualification includes genuine SIGKILL immediately before and after session
commit; pre-commit state vanishes and post-commit continuation survives restart.
Concurrency covers deterministic replay and source session quota serialization.
An actual weight transition invalidates old cursors before comparing the changed
query compilation, and rollback cannot revive an earlier serving fence.

The frozen handoff places deployed performance/traffic/restore/HA in P1.4 and the
customer pilot in P1.5. Those remain P1 release gates. As requested, the matrix keeps
that row BLOCKED while functional work remains incomplete; no requirement is silently
removed or qualified by local correctness. The production-timing reconciliation
record in release qualification remains open.

Final executable evidence: **752 passed**, zero failed/skipped/errors, two existing
warnings, exit 0; pytest **1382.87 s**, command **1410.887 s**. Focused Task 18:
**86 passed**; relevant regressions/compiler compatibility: **138 passed**. The final
full gate includes all 715 inherited cases and 37 new cases, including the two
compiler-1.0 cases added after the focused run. Whole-repository Ruff, strict mypy
(100 source files) and host whitespace checks pass. Detailed command/count/runtime,
matrix and preservation evidence is in
[capabilities qualification](task18-evidence/capabilities-qualification.json).

All 630 inherited modified/untracked originals are recoverable and hash-verified;
613 are byte-identical, 17 contain authorized continuation edits, none is missing.
All 40 historical migrations and the original Task 18 tests/probe/remediation tests
are unchanged. The new code, documentation and exact isolated diff remain uncommitted.
No stage/commit/reset/stash/revert/clean/checkout operation was performed.

**Overall Task 18 status: BLOCKED. Capability-parity blocker: OPEN.** The table's
12 remaining required rows are not moved to a new task or downgraded to post-P1.
