# P1.2 safe fenced generation activation

This document describes the legacy generation-ID activation contract. Plan-bound
generations use the stricter [P1.3 Task 12 activation
resource](PLAN_BOUND_GENERATION_ACTIVATION.md); the legacy endpoint rejects them.

`ACTIVE` means the tenant's default serving generation. Normal search resolves exactly one
`platform.search_generation` row with `state='active'` at the start of a request and keeps that
concrete generation ID for the complete engine query and visibility check. PostgreSQL state is the
serving manifest; OpenSearch aliases are not serving authority.

Schema `0028` adds [immutable serving-baseline evidence](GENERATION_PLANNING.md).
Capture and serving-aware compatibility use the same tenant generation advisory lock
as activation/retirement. They record exact generation UUID, placement, lifecycle
version, epoch and activation time without changing any generation. Legacy evidence
names the fixed runtime, never an invented registry revision. Bootstrap observations
also fence the retained ever-served history so an empty → serving → empty cycle cannot
reuse stale analysis. Old evidence remains historical after activation; planning must
recheck its serving fence in the planning transaction. Compiled-runtime admission is
reserved until a trusted construction/execution path establishes provenance.

## API and authorization

Use `POST /v1/generations/{generation_id}/activate` with the same authenticated
lifecycle-authoritative source credential used for rebuild, catch-up, and validation. Supply a UUID
in the `Idempotency-Key` header. A non-owning source receives
`GENERATION_CONTROL_FORBIDDEN`; there is not yet a separate operator credential.

This endpoint and its fenced service are the only production activation path. The former generic
operator/CLI `activate` helper was removed. Historical unmanaged bootstrap is available only as a
test helper under `tests/`; it rejects every generation that has a `generation_rebuild` row, so a
managed P1 generation cannot use that compatibility path.

The bounded result contains the generation, `active` state, activation time, previous generation
when present, activation request identity, status, and duplicate flag. It never returns validation
boundaries, tokens, credentials, or raw audit data.

## Eligibility and final fence

The short activation transaction requires all of the following:

- the candidate exists and remains `building` and non-serving;
- generation epoch, concrete index name, and schema match rebuild, catch-up, and validation evidence;
- tenant placement epoch and the rebuild/catch-up/validation requesting source still match;
- baseline status is `rebuilt`, catch-up status is `caught_up`, and validation status is `validated`;
- validation boundary exactly equals the successful final catch-up target boundary;
- the current authoritative scope set, controller, authority generations, scope epochs, placement
  epoch, and mutation revisions still equal that validated boundary;
- rebuild requirements remain covered by monotonic index progress and no uncovered quarantined
  generation work exists;
- no later serving activation invalidated this candidate's validation.

A compatible mutation-revision advance is `STALE_VALIDATION` and requires catch-up and validation
again. Authority, scope-set/epoch, placement, controller topology, generation epoch, concrete index,
or schema changes are `SUPERSEDED`. Missing or unsuccessful lifecycle evidence is `NOT_READY`.
A newer activation or reused request identity for another candidate is `CONFLICT`. Premature
activation does not mark the candidate failed.

## Atomic publication

Lock order is tenant generation advisory lock, a placement snapshot, ordered ownership-scope rows,
generation rows, then rebuild/catch-up/validation evidence. The ownership-scope locks are the
canonical mutation/activation serialization point; placement is rechecked through the captured
boundary rather than by taking a tenant-row lock out of the established scope-first order.
Canonical mutations lock the same scope rows before incrementing `mutation_revision`, so mutation
and activation have only two serial outcomes:

1. Activation owns the scope lock first. It validates the still-current boundary, commits the
   serving switch, and a later mutation targets the new `active` generation through normal durable
   projection/index work.
2. Mutation owns the scope lock first. It commits the revision increment, and activation sees
   `STALE_VALIDATION`.

Inside one PostgreSQL transaction, the prior `active` row becomes `retained`, the candidate becomes
`active`, both lifecycle transitions are audited, and one immutable `generation_activation` record
is inserted with source/actor, request ID, epochs, validation completion reference, and a SHA-256
boundary identity. The existing partial unique index permits at most one active generation per
tenant. A crash before commit exposes none of these changes; after commit, all new requests resolve
the new generation. Activation performs no OpenSearch read or write and claims no cross-system
transaction.

Exact request retries return the original activation evidence without another transition. Same
candidate races converge on one activation. Different validated-candidate races serialize; after
one publishes, an older validation cannot replace it and receives `CONFLICT`.

## Retention and deferrals

The old generation remains physically present and non-default in `retained`; activation neither
cancels its stored evidence nor deletes its OpenSearch index. `ACTIVE != OLD GENERATION RETIRED`,
`ACTIVE != ROLLBACK WINDOW CLOSED`, and `ACTIVE != PRODUCTION CAPACITY QUALIFIED`.

Rollback, retained-generation PIT/cursor drain, final retirement/deletion, cross-region activation,
and production capacity qualification are separate work. The current title-search API has no PIT or
cursor surface, so no cursor migration behavior is invented here.

## Migration and evidence

Migration `0020` adds `retained`, `retained_at`, the append-only activation evidence table and its
RLS/grants, and updates the database lifecycle transition guard. It reuses
`search_generation.state='active'` as the serving manifest and the existing
`one_active_generation` unique partial index; no redundant pointer or OpenSearch alias is added.

Bounded metrics are `generation_activation.completed{outcome}`,
`generation_activation.failures{reason}`, `generation_activation.conflicts`, and
`generation_activation.stale_validation`. IDs never appear as metric labels.

## Task 13 rollback boundary

The later [Task 13 rollback workflow](DURABLE_GENERATION_ROLLBACK.md) is deliberately not
an inverse call to this synchronous legacy endpoint. It is durable and worker-driven,
requires plan-bound physical ownership metadata, catches the stale retained index up
through boundary R, and serializes on the same tenant advisory lock. Legacy retained
targets are ineligible because their physical indexes cannot prove equivalent provenance.
