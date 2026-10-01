# Plan-bound generation rebuild and initial catalog population

Schema `0032` implements P1.3 Task 9 by extending the existing durable generation
rebuild, requirement, and per-document indexing workflow. It does not introduce a
second population subsystem.

```text
verified empty building generation (0031)
    ↓ immutable rebuild request + canonical scope high-water marks
bounded keyset scan → durable requirements → existing index work
    ↓ exact compiled-index verification + external-version writes
durable rebuilt evidence while generation remains building
    ↓
bounded catch-up (0033) → validation observation D (0034) → [later] activation
```

## Public contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/rebuild
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/rebuild
```

POST accepts only `{}`. The server derives the tenant, exact plan-bound generation,
physical index, completed Task 8 construction, compiled contract digest, authority
fences, and canonical boundary. A caller cannot inject a generation, index, checkpoint,
or baseline. `Idempotency-Key`, when supplied, must equal the plan ID. The first request
returns `202`; exact retries return the same durable operation with `200`.

The legacy generation-ID rebuild route rejects plan-bound generations. This prevents a
caller from bypassing plan and compiled-index provenance.

## Durable baseline and completion evidence

`platform.generation_rebuild` now stores the immutable plan ID, generation/version/epoch,
physical index, compiled index-contract digest, canonical scope boundary, a digest of
that boundary plus its stable item-ID upper bound, request audit identity, cursor,
counters, attempts, lease, retry/error state, index verification time, populated count,
and completion time. A database trigger makes the identity, baseline, and audit fields
immutable and rejects an insert unless the generation is still an unseeded `building`
target backed by completed Task 8 evidence.

Each boundary entry contains `(source_id, scope_id, mutation_revision,
authority_generation, scope_epoch, placement_epoch)`. `mutation_revision` is the
existing aggregate canonical high-water mark. Items created after the request are
excluded from the initial scan by the persisted upper bound and database creation time.
Updates after the captured scope revision are therefore demonstrably outside the
initial boundary and belong to the separate [plan-bound catch-up](PLAN_BOUND_GENERATION_CATCHUP.md).
Task 9 itself does not run catch-up.

The scan persists one `generation_rebuild_item` requirement per visited canonical item.
`rebuilt` is committed only after every requirement has matching-or-newer durable
`index_progress`. `populated_count` is the exact number of retained requirements at
completion. These rows answer after restart which baseline was selected and which
documents were durably proven populated.

## Bounded execution and idempotency

The scan uses `item_id > cursor ORDER BY item_id LIMIT batch_size`, additionally bounded
by the captured upper item ID and request time. The default batch is 100 and the database
maximum is 1,000. Requirements and index work are inserted set-wise in the same
transaction as cursor advancement. A rollback therefore advances neither requirements
nor cursor.

The existing index worker writes one independently leased document with an external
projection version. If OpenSearch accepts the document and PostgreSQL progress rolls
back, retry receives either the same acknowledged version or a provably newer compatible
winner. It then records progress once. `SKIP LOCKED`, expiring lease tokens, and owned
updates fence concurrent or stale workers.

## Exact OpenSearch safety

Plan-bound index work is not claimable until its durable rebuild exists. Before every
rebuild scan/drain attempt and every document write, the worker re-reads the immutable
generation plan, verified compilation, completed construction, physical index, and
contract digest. It reconstructs the Task 8 mapping/settings/ownership body and verifies
the concrete physical index without requiring it to remain empty after population has
started.

Missing indices and ownership, mapping, settings, or alias mismatches fail closed.
Writes use the stored physical index directly; no alias or serving pointer is consulted
or changed. The existing canonical materialization converter remains the only document
projection rule. Active, unpublished, and tombstoned documents retain the established
`lifecycle`/`searchable` semantics, so deleted items are never resurrected and
unpublished items are not search eligible.

## Lifecycle and recovery boundary

Successful Task 9 completion leaves the generation in `building` with
`seeding_complete=false`. It creates no catch-up, validation, activation, alias, serving
switch, or retirement resource. `rebuilt` means only that the captured initial
requirements reached the exact physical index.

Task 10 subsequently captures immutable target C from this exact baseline B. It does not
modify B or reinterpret Task 9 completion evidence.

Task 11 subsequently captures immutable observation D and binds its readiness decision
to the exact B and C digests. Neither validation nor a later retry mutates B.

PostgreSQL/OpenSearch outages enter bounded `retry_wait`. Expired leases are reclaimable.
Permanent provenance or structure mismatches become terminal `failed`. Authority,
placement, generation-state, epoch, schema, plan, physical-index, and version fences are
rechecked before progress. The migration downgrade refuses to erase any plan-bound
rebuild evidence.
