# Plan-bound bounded generation catch-up

Schema `0033` implements P1.3 Task 10 by extending the existing durable changed-scope
catch-up, cumulative rebuild requirements, and per-document index-work pipeline.

```text
Task 9 rebuild baseline B
    ↓ capture one immutable target C under scope locks
bounded changed-scope keyset scans for (B, C]
    ↓ cumulative per-item requirements → existing index work
exact compiled-index verification + external-version writes
    ↓ durable convergence proof through C
building generation with seeding_complete=true
    ↓ immutable observation D + readiness decision (0034)
[later] activation → serving switch → retirement
```

## Public contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/catch-up
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/catch-up
```

POST accepts only `{}`. The server derives the exact plan, generation, completed Task 9
rebuild, baseline B, physical index, compiled contract, controller authority, and target
C. `Idempotency-Key`, when present, must equal the plan ID. The first request returns
`202`; every exact retry returns the same immutable operation with `200`. The legacy
generation-ID route cannot operate on plan-bound generations.

## Baseline B and immutable target C

Both boundaries are scope vectors of `(source_id, scope_id, mutation_revision,
authority_generation, scope_epoch, placement_epoch)`. B is copied exactly from the Task
9 rebuild; it is never recomputed. While holding the tenant generation lock and row locks
on the authoritative scopes, POST captures current checkpoints as C. The database rejects
scope-set changes, regressed revisions, or changed authority/scope/placement fences.

C and its digest are immutable. Mutations after C never advance this operation or reopen
it. Because the canonical architecture exposes aggregate scope revisions rather than a
per-revision entity event stream, catch-up follows the established final-state model:
scopes whose revision advanced in `(B, C]` are rescanned, and each affected canonical
item's latest compatible materialization becomes a cumulative requirement. A state newer
than C may safely supersede an older required item version; external projection versions
make that explicit. Items created after target capture are excluded by the persisted
request-time fence. [Task 11 validation](PLAN_BOUND_GENERATION_VALIDATION.md) compares
current scope checkpoints with C, persists immutable observation D, and classifies
ordinary drift as `needs_catchup` rather than pretending it belongs to this catch-up.

## Bounded discovery and convergence

Each changed scope is scanned with `item_id > cursor ORDER BY item_id LIMIT batch_size`.
The default batch size is 100 and the database maximum is 1,000. Requirement updates,
index-work insertion, counters, and cursor advancement share one transaction. Stale
materializations cause bounded retry without cursor advancement.

Catch-up drains only after every cumulative `generation_rebuild_item` requirement has
matching or newer `index_progress`. Equal-version evidence must also match incarnation
and materialization hash; a newer external version is a valid monotonic supersession.
Completion stores the converged requirement count, index verification time, target
digest, completion timestamp, and all immutable provenance.

## Deletes, visibility, and incarnation safety

The existing canonical materializer remains authoritative. Active, unpublished, and
tombstoned states use the same complete search document with `searchable` derived from
lifecycle. Delete/recreate produces a higher projection version and new incarnation.
Older work cannot overwrite it because OpenSearch writes use external versions; stale
equal-version incarnation or hash evidence cannot satisfy completion.

## OpenSearch, authority, and recovery safety

Before every plan-bound catch-up step the worker re-proves plan/rebuild/construction
provenance, reconstructs the exact compiled contract, and verifies the concrete physical
index with its ownership metadata. No alias or active-generation lookup is used. Missing
or incompatible indices fail closed.

Authority generation, scope epoch, placement epoch, controller ownership, generation
version/epoch/schema, and `building` lifecycle are fenced. Topology or authority changes
supersede the operation. Retryable infrastructure failures enter bounded `retry_wait`.
Jobs and documents use `SKIP LOCKED`, expiring lease tokens, durable cursors, and
external-version writes, so restarts and lost acknowledgements converge without memory.

## Lifecycle boundary

Successful fixed-target convergence transactionally sets `seeding_complete=true` while
leaving `state=building`. Here `seeding_complete` means Task 9 initial population plus
Task 10 bounded convergence through C have completed. It does not mean validated,
serving-ready, active, or serving. Task 10 creates no validation, activation, alias,
serving-pointer, or retirement resource.

Task 11 does not reopen or advance C. Its immutable D distinguishes no drift, ordinary
post-C mutation, and authority/topology invalidation. A `needs_catchup` result records
that a later explicit bounded convergence operation is required; validation never
silently turns into continuous catch-up.

Task 13 likewise preserves C as historical activation evidence. Because retained
generations stop ordinary mutation fan-out, rollback persists a new applicability
boundary R and uses the same canonical materialization, requirement, and index-work
pipeline to converge the retained physical index through R before serving. R is rollback
evidence and never masquerades as a replacement Task 10 target.
