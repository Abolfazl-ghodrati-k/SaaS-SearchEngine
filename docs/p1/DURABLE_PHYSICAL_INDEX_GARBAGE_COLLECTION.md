# Durable physical index garbage collection

Migration `0038` implements P1.3 Task 15. Logical retirement and physical cleanup
are separate durability boundaries. PostgreSQL `search_generation.state='active'`
remains the sole serving authority. Cleanup deletes only the canonical concrete
index of one terminally retired, plan-bound generation.

```text
retained → Task 14 retirement + immutable evidence → retired
  → authenticated cleanup request + immutable authority → pending
  → leased identity verification → durable OpenSearch UUID observation
  → fresh PostgreSQL and external proof → exact DELETE
  → readback of absence → cleaned + terminal reconciliation evidence
```

## Eligibility and policy

Cleanup requires Task 14 retirement evidence matching the target's complete row,
including the retirement result version, epoch and timestamp. Active, retained,
creating and building generations cannot qualify. Historical operator retirement
without Task 14 evidence cannot qualify. Task 13's exact plan, compilation,
construction and prior activation verification is reused; cleanup does not invent
parallel provenance rules. Completed index construction and activation must match
the compiled contract and physical ownership.

Legacy generations can be logically retired, but return
`LEGACY_CLEANUP_NOT_SUPPORTED`: their mapping lacks tenant/plan/compiled ownership.
Cleanup never fabricates that evidence. Global ownership is independently checked
inside a context-checked PostgreSQL security-definer function.

Any unfinished construction, rebuild, catch-up, validation, activation, rollback,
index delivery, visibility delivery or reconciliation referencing the resource
prevents cleanup. Retirement-fenced reconciliation work must reach its existing
`superseded` result before reclamation.
Rollback and activation checks include source/previous-generation references as
well as targets. A retirement-fenced pending rollback must first reach its durable
`invalidated` result; a cleanup request does not silently erase that work.

The roadmap permits a future separately authorized retention count/TTL policy but
specifies no count or grace duration. Task 15 therefore uses explicit cleanup
requests after retirement and eligibility proof, with no arbitrary delay or
automatic policy scheduler. Retained generations remain available for rollback
until explicitly retired.

## Public contract

```http
POST /v1/generations/{generation_id}/cleanup
Idempotency-Key: <cleanup UUID>
Content-Type: application/json

{}

GET /v1/generations/{generation_id}/cleanup
```

The empty body is closed. The authenticated tenant and lifecycle controller are
required. Physical name, ownership, provenance, retirement, version, epoch,
serving fences and state are server-derived. The first request returns `202`;
exact retries return the same resource with `200` and `duplicate=true`, including
terminal results. One generation has one canonical cleanup identity; a UUID is
globally unique. Reusing either identity for another pair returns
`409 IDEMPOTENCY_CONFLICT`. Missing/foreign generations return a non-disclosing
`404`; ineligible targets return `409`; unauthorized controllers return `403`;
malformed bodies and missing/invalid keys return `400`. GET is read-only and a
missing cleanup resource returns `404`.

## Durable state and evidence

No row means cleanup has not been requested. States are `pending`, `cleaning`,
`retry_wait`, `cleaned`, `invalidated`, and `failed`. Work retains immutable tenant,
generation, physical name, retirement reference, complete retired snapshot,
version/epoch, plan, contract digest, ownership metadata, request serving fence,
request attribution and request time. Tenant-qualified foreign keys retain the
generation, retirement and completed construction evidence.

Execution fields record attempts, worker, lease token/expiry, retry time, safe
error code/message, initial physical UUID observation and verification time,
execution serving fence, deletion observation and completion time. The observed
UUID can be set once and cannot be replaced. `cleaned` requires a leased attempt,
current eligibility, a current PostgreSQL serving fence, physical verification and
a `deleted` or `already_absent` observation. Database triggers make authority and
all terminal evidence immutable. Runtime roles cannot delete the resource or
rewrite its target.

## Physical ownership and external behavior

The canonical name must equal `sp-title-v1-<generation UUID without hyphens>`.
No client value contributes to the delete path. PostgreSQL enforces that shape
and global unique ownership. The worker reconstructs the exact Task 8 compiled
body from the verified immutable plan/artifact; its `_meta` binds tenant,
generation, plan, registry revision/digests, activation intent, compilation,
compiler/schema and index-contract digest.

The existing OpenSearch adapter now provides explicit observation and deletion
operations. Observation requires exactly one response key equal to the concrete
name, correct `_meta`, mapping/settings semantics, no aliases, and a physical UUID.
Retries compare that UUID with the previously committed observation. A same-name
replacement, wrong owner, alias exposure or conflicting response fails terminally
without deletion. Exact `index_not_found_exception` evidence must name the expected
index; unexplained 404 responses fail closed.

A DELETE acknowledgement must be boolean true and followed by an absence readback.
An unacknowledged response, timeout, transport failure or retryable server error
never claims success. Absence is reconciled only after the durable canonical
retirement, completed construction/activation, ownership and incarnation evidence
have been re-proved. An already-absent index can converge even if a first UUID
observation is unavailable; its expected identity is the immutable owned resource,
not an arbitrary missing name. Recovery never creates an index.

## Worker, locks and races

Cleanup is serviced by the existing durable indexer; there is no new background
thread, process or in-memory queue. Claims use tenant RLS, `FOR UPDATE SKIP LOCKED`,
a new lease token, database-clock expiry and incremented attempts. Expired leases
are reclaimable. Owned predicates fence every update and are repeated after lock
waits and immediately before deletion and completion.

Execution takes the established tenant lifecycle lock, the cleanup row lock, and
an exclusive concrete-resource advisory lock. The target/retirement snapshot and
Task 13 provenance are re-proved before external access. The locks remain held
through DELETE and absence reconciliation, preventing simultaneous deletions or
serving transitions. Claimers skip a row locked by an executing worker; expiry
does not allow a second DELETE to overlap it. Expired attempts cannot complete or
overwrite newer results, and recovery reclaims after transaction release.

The request's serving fence is immutable audit context. It does not reserve the
active generation until cleanup. Each attempt captures a fresh serving fence
under the tenant lock, and PostgreSQL independently verifies it at completion.
A later serving transition or serving ABA does not reopen a retired generation;
cleanup never executes using the old serving observation. The complete immutable
retired snapshot and version/epoch remain exact across attempts.

Compiled-index construction now holds lifecycle, concrete-resource and work-row
locks across external creation and completion, preventing a delayed obsolete
creator from recreating a reclaimed index. Legacy preparation is excluded from
cleanup. Existing OpenSearch `action.auto_create_index=false` prevents delayed
document delivery from recreating a missing index; retired delivery leases are
cancelled by Task 14 and workers continue to reject retired targets.

Search pins its selected physical generation with a shared resource lock for the
whole request. It rechecks selection after obtaining the pin, while activation
can still switch serving for later requests. Cleanup waits for pinned reads,
including requests that began before a generation became retained/retired.
Current active searches take locks on a different resource and continue normally.
Search selection, serving baselines and response semantics are preserved. Each
search uses one authenticated connection throughout, avoiding nested connection
acquisition when the pool is full.

The serving regression exposed two inherited compiled-generation integration gaps.
Visibility verification now reconstructs the existing compiled ownership contract
rather than applying the legacy mapping verifier. Active compiled index delivery
now requires completed activation provenance and a completed rebuild, rather than
comparing its advanced lifecycle version with the historical initial rebuild
version. Building delivery retains its exact generation-version fence. These
changes allow published items to remain searchable after activation and rollback
and are covered by real document delivery and public-search tests.

## PostgreSQL/OpenSearch boundary and recovery

There is no cross-system atomic commit. The durable work is committed before any
external deletion; physical incarnation verification is separately committed
before DELETE. The subsequent transaction repeats every proof and holds locks
through the external call and completion.

- Death before request persistence leaves no cleanup row or external effect.
- Death after persistence leaves pending work.
- Death after identity persistence but before DELETE leaves a reclaimable lease
  and immutable UUID evidence.
- Death during/after DELETE but before completion leaves a reclaimable lease;
  retry proves the same resource and records `already_absent` if deletion occurred.
- Death before completion commit rolls back evidence, not external deletion.
- Death after completion leaves immutable `cleaned` evidence; retries only read it.

Transient failures persist `retry_wait` with capped exponential backoff:
`min(300, 2**min(attempts, 9))` seconds. Unlike serving-transition workflows,
ambiguous destructive outcomes are not abandoned after an attempt limit;
infrastructure failures remain retryable until reconciled. Structural ownership
or access failures become `failed`; changed PostgreSQL eligibility/provenance
becomes `invalidated`. These terminal failures require operator investigation;
there is no force-delete or evidence-rewrite API. Workers log deferred cleanup IDs
and the public read resource exposes durable progress and failure metadata.

The ownership/UUID checks defend against conflicting external state between
attempts. PostgreSQL cannot atomically fence arbitrary out-of-band administrative
OpenSearch replacement between verification and DELETE; operational credentials
must keep index creation/replacement within the established construction path.

## Tenant isolation and migrations

Both RLS policies are enabled and forced. Application access permits authenticated
tenant SELECT/INSERT with matching source; worker access permits tenant SELECT and
only execution-column UPDATE. Neither role has DELETE, broad UPDATE, superuser or
BYPASSRLS privileges. Context-checked definer helpers see global ownership without
exposing foreign rows or allowing foreign cleanup authority.

`0038` follows `0037`, which is unchanged. Empty cleanup schemas may downgrade to
`0037` and re-upgrade. Any cleanup history, including failed or pending intent,
causes downgrade refusal: deletion authority and reconciliation evidence cannot
be discarded. Qualification includes a fresh isolated database and the upgrade,
downgrade, re-upgrade and refusal paths.

## Scope and qualification

Task 15 creates no alias, competing serving authority, generation identity, rollback
mechanism, automatic retention scheduler, force-delete endpoint, wildcard/prefix
operation, document mutation, or provenance rewrite. It retains all PostgreSQL
history and reclaims only an explicitly authorized physical index.

Focused qualification covers eligibility, closed schemas, canonical idempotency,
concurrent requests/workers, lease loss, external conflicts, retry/backoff,
activation/rollback/retirement interactions, search pinning, forced RLS and runtime
privileges. Separate-process probes kill the process before/after intent and
before/after real OpenSearch deletion, including before completion commit.
Final qualification: **44 cleanup and migration tests passed**. The combined
cleanup, migration and projection run passed **64 tests**, including the existing
four-worker multiprocessing deadline and process-startup cleanup regressions.
Migration `0038` passed fresh-head installation, upgrade from `0037`, empty
`0038 → 0037 → 0038` and refusal to downgrade with cleanup evidence. The final full
repository run passed **588 tests, zero failures, two existing deprecation
warnings**, exit code **0**, in **988.90 seconds**. Ruff format verification passed
for **201 files**, Ruff lint passed, strict mypy passed for **95 source files**,
and `git diff --check` passed.

Initial regression qualification exposed four strict migration-head assertions
still expecting `0037`; these now expect `0038`, preserving the assertions and
history-refusal checks. The projection multiprocessing rerun used the existing
container test configuration with bytecode caching enabled; worker counts and
deadlines were unchanged. Real compiled-serving tests also exposed the inherited
visibility-verification and post-activation indexing issues described above;
the final full suite qualifies their repairs together with cleanup. Tasks 6–14
work remains present and uncommitted, including the unchanged `0037` migration.
Task 15 is COMPLETE; the broader P1 production/release exit remains unqualified.
