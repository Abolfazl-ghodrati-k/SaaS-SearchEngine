# Plan-bound generation activation

Schema `0035` implements P1.3 Task 12 as the final, narrow serving transition for a
plan-bound generation:

```text
immutable passed Task 11 validation at D
  → re-prove D, generation, index, provenance, and serving fence
  → atomically change PostgreSQL lifecycle state
  → retain immutable activation evidence
```

Task 11 proves readiness at D. Task 12 re-proves that D is still current and then
changes serving state. A historical `readiness_result=passed` is evidence, not an
evergreen authorization.

## Public contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/activation
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/activation
```

POST accepts only `{}`. Tenant, generation, physical index, validation ID, B/C/D,
registry revision, compilation, contract digest, current serving generation, and every
fence are server-derived. A new durable request returns `202`; exact retries converge on
the same resource and return `200`. The generation-ID activation route continues to
serve legacy generations and rejects every plan-bound generation with
`PLAN_BOUND_ACTIVATION_REQUIRED`.

## Applicability and provenance

Creation holds the existing tenant lifecycle advisory lock and requires the exact Task
11 artifact to remain `status=validated` and `readiness_result=passed`. It rechecks the
immutable generation plan; activation intent; registry revision; compilation and
compiled semantic digest; generation version/epoch/schema/index; completed compiled
index construction; rebuild baseline B and digest; caught-up target C and digest;
validation ID, observation D and digest; and compiled index-contract digest.

Current authoritative checkpoint state must exactly equal D for every represented
`source_id`, `scope_id`, `mutation_revision`, `authority_generation`, `scope_epoch`, and
`placement_epoch`. Any post-D mutation or authority/topology/placement change makes D
inapplicable. Activation never advances C, catches up, rewrites D, or revalidates.

The plan's original serving fence is also re-proved. For bootstrap it includes the
ever-served count, preventing empty-state ABA. For replacement it identifies the exact
active generation version, epoch, placement, and activation time. Consequently, an
older passed candidate cannot activate after another serving transition.

## Durable execution and serving authority

`platform.plan_generation_activation` is a workflow and immutable audit resource, not a
serving pointer. `platform.search_generation.state='active'` remains the sole canonical
serving authority, protected by the existing one-active-generation partial unique
index. Search continues to resolve that row and query its concrete physical index.

The leased worker first re-proves PostgreSQL applicability, verifies the exact compiled
OpenSearch mapping, settings, analyzers, ownership `_meta`, physical name, and absence
of aliases, and then repeats all PostgreSQL checks under the tenant lock. The final
transaction changes the prior `active` row to `retained`, changes the validated
`building` row to `active`, appends both generation transitions, and completes the
activation evidence. Lease-token and expiry predicates prevent a reclaimed stale
worker from completing.

This architecture has no OpenSearch alias serving projection. OpenSearch verification
is read-only; therefore there is no fictitious cross-system ACID transaction and no
external switch that could be half-committed. A crash before PostgreSQL commit exposes
no lifecycle change. A crash after commit exposes the complete canonical decision.

## State and failure semantics

The durable states are `pending`, `activating`, `retry_wait`, `active`, `invalidated`,
and `failed`. Temporary transport and OpenSearch availability failures enter bounded
exponential retry. Missing/corrupt/wrongly owned physical indexes and incoherent stored
provenance fail terminally. D drift, generation lifecycle/fence changes, or a stale
serving fence invalidate the attempt rather than retrying forever.

The immutable record binds request attribution, all plan/generation/index/provenance
identities, B/C/D digests, validation completion, expected serving fence, exact prior
generation, creation time, successful serving time, and resulting generation version.
Forced RLS protects it. The application can select and insert but cannot update; the
worker can select and update only workflow/lease/result columns and cannot insert.

## Deliberate non-goals

Task 12 does not delete the prior physical index, implement delayed retirement or
retention policy, perform rollback orchestration, add aliases, run hidden catch-up or
validation, add canaries/traffic percentages, change public search behavior, or create
a general lifecycle scheduler. The prior generation remains `retained` for a later
explicit rollback/retirement boundary.

Task 13 now provides the explicit rollback half: it selects one plan-bound retained
target, persists canonical applicability boundary R, converges that exact physical
index, and uses the same tenant advisory lock to reverse serving authority. It leaves the
replaced generation retained. Retirement and deletion remain separate.
