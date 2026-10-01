# Durable retained-generation rollback

Migration `0036` implements P1.3 Task 13 as a durable serving transition from the
currently active generation A to one explicitly named retained generation B.

```text
A active + B retained
  → durable rollback intent (A, B, serving fence, applicability boundary R)
  → verify B's plan/activation/index provenance
  → converge B's existing physical index through R
  → re-prove R and the serving fence
  → one PostgreSQL transaction: A retained, B active, rollback completed
```

Rollback never means “previous,” “latest retained,” or “one version back.” The request
contains one UUID `target_generation_id`; the server derives every other identity and
fence. It does not construct a generation, rebuild a missing index, rewrite immutable
provenance, retire either generation, or delete any OpenSearch index.

## Public contract

```http
POST /v1/generation-rollbacks
Idempotency-Key: <rollback UUID>

{
  "rollback_id": "<same UUID>",
  "target_generation_id": "<retained generation UUID>"
}

GET /v1/generation-rollbacks/{rollback_id}
```

The request schema is closed. Tenant, source, current active generation, physical index,
provenance, canonical boundary, and serving fences are server-derived. First creation
returns `202`; an exact replay returns the same resource with `200` and `duplicate=true`.
Reusing the UUID for another target returns `IDEMPOTENCY_CONFLICT`. A global database
uniqueness constraint prevents reuse by another tenant.

The authenticated source must still own a lifecycle-authoritative scope. Forced RLS
limits both application and worker access to `app.tenant_id`; the application can only
select/insert and the worker can only select and update execution/result fields.

## Eligibility and historical correctness

The target must be the same tenant's exact `retained` generation. Active, creating,
building, retired, missing, or otherwise changed targets are rejected. Task 13 supports
plan-bound retained targets only. A legacy index's `_meta` does not contain the equivalent
tenant, generation-plan, compilation, and contract ownership tuple, so legacy targets
fail with `LEGACY_ROLLBACK_NOT_SUPPORTED`; provenance is never fabricated.

Historical correctness is established by the target's completed Task 12 activation plus
its immutable generation plan, compilation artifact, compiled-index construction, and
contract digest. That evidence proves what the index was when it previously served. It
does not by itself prove that the retained data is current enough to serve again.

Current rollback applicability is separate. Creation captures:

- the current active generation ID, version, epoch, and activation time;
- the corresponding PostgreSQL serving-fence digest;
- target state, version, epoch, activation time, physical index, and schema;
- plan, registry revision, compilation, compiled semantic digest, contract digest, and
  prior plan-activation identity/version;
- canonical authority, mutation, scope, and placement vector R;
- authenticated principal/source/request attribution.

All of these fields are immutable under a database trigger.

## Why rollback needs catch-up

Ordinary mutation fan-out intentionally targets only `building` and `active`
generations. A retained physical index therefore becomes stale. Verification-only
rollback could resurrect a document deleted after B was retained, reveal an unpublished
item, lose an incarnation change, or ignore a source/scope authority change.

Task 13 persists R and scans every authoritative scope while R remains exact. It reuses
the existing `generation_rebuild_item`, `index_work`, `index_progress`, canonical
materialization, strict external-version writes, and tombstone/unpublished documents.
The rollback row records scan progress, enqueued work, requirement updates, and the
boundary digest; this is an explicit rollback catch-up, not a silent reinterpretation of
historical validation.

For every canonical item through R, the worker proves current materialization identity,
incarnation, canonical/projection revisions, lifecycle, placement epoch, and content hash.
It then records the latest requirement and queues the immutable materialization for B.
Drain completes only when PostgreSQL progress satisfies every requirement. Tombstones and
`searchable=false` unpublished documents overwrite older searchable versions, while new
incarnations and ownership-safe external revisions prevent stale content from winning.

If any mutation revision, scope set, authority generation, scope epoch, placement epoch,
or controller authority changes after creation, execution ends `invalidated`. A caller
may request a new rollback with a new identity and a new R. Task 13 never serves a target
against an advanced canonical head and never reconstructs a missing retained index.

## Physical-index verification

Every worker step derives the expected OpenSearch body from the verified compilation and
immutable generation ownership tuple. `verify_compiled` checks:

- exact physical name and existence;
- tenant, generation, plan, registry, compilation, compiled digest, contract digest,
  schema and compiler ownership metadata;
- strict mapping/property semantics;
- shard, replica, analyzer, tokenizer, token-filter, and character-filter settings;
- absence of aliases.

Missing indexes and mapping/settings/ownership/alias mismatches are structural terminal
failures. Temporary OpenSearch connectivity and refresh failures are retryable. Before
the serving commit, the worker refreshes the exact physical index so acknowledged
catch-up writes are visible. No alias is created or consulted.

## Durable execution and failure model

States are `pending`, `rolling_back`, `retry_wait`, `rolled_back`, `invalidated`, and
`failed`; phases are `scan`, `drain`, `commit`, and `done`. Claims use
`FOR UPDATE SKIP LOCKED`, renewable leases, expiry takeover, attempt counts, and capped
exponential delay. Retry exhaustion is terminal after eight claims.

Transient infrastructure errors enter `retry_wait`. Structural corruption or a missing
physical artifact enters `failed`. Changed serving/canonical/authority applicability
enters `invalidated`. Terminal rows preserve the exact error code and completion time.

The worker and all activation paths take the same tenant advisory lock
`index-generation:<tenant>`. At commit it also locks the rollback and both generation
rows and re-proves the exact source, target, R, and serving fence. The partial unique index
on one active generation remains the final database safety net.

One PostgreSQL transaction performs all authoritative effects:

```text
A active(version n)   → retained(version n+1)
B retained(version m) → active(version m+1)
append both generation_transition rows
store both resulting versions and the new serving-fence digest
mark rollback rolled_back
```

If the worker crashes before that commit, serving remains A. If it crashes after commit,
both lifecycle changes and rollback evidence are durable. There is no committed half
state with zero/two active generations or success evidence that disagrees with serving.

## Retention boundary

After rollback, A remains `retained` with its physical index intact. It may be the target
of a later explicit rollback if it has the required plan-bound evidence and remains
applicable. Task 13 implements no retention count, TTL, retirement, garbage collection,
index deletion, canary routing, traffic split, metrics trigger, or automatic rollback.
