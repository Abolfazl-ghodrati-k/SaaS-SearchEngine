# Plan-bound serving-readiness validation

Schema `0034` implements P1.3 Task 11 by extending the existing leased generation
validation workflow. It creates no second validation engine and performs no activation.

```text
plan → generation → compiled index → rebuild baseline B → population
     → catch-up target C → convergence through C
     → immutable validation observation D → serving-readiness decision
```

## Public contract and exact provenance

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/validation
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/validation
```

POST accepts only `{}`. The server derives the generation, physical index, activation
intent, registry revision, compilation and semantic digest, Task 8 construction, Task 9
baseline B, Task 10 target C, generation version/epoch, and compiled index-contract
digest. The first request returns `202`; exact retries return the same validation ID and
observation with `200`. The legacy generation-ID validation route rejects plan-bound
generations.

Creation requires completed and coherent Task 8, Task 9, and Task 10 evidence,
`seeding_complete=true`, a still-`building` generation, and complete cumulative
requirement/index-progress coverage. PostgreSQL foreign keys, checks, and a trigger bind
the inserted resource to those exact durable records. Identity, B/C digests, D, audit
attribution, and request time become immutable.

## B, C, D, and drift classification

B is initial rebuild coverage. C is Task 10's bounded convergence target. Under the
tenant lifecycle lock, validation captures current per-scope `(source_id, scope_id,
mutation_revision, authority_generation, scope_epoch, placement_epoch)` as observation
D. D and its SHA-256 digest never move for this attempt.

The C→D comparison has three persisted classifications:

- `no_drift`: identical topology/fences and revisions. Full readiness validation runs.
- `ordinary_drift`: topology and fences match but one or more mutation revisions
  advanced. Exact index and convergence provenance are re-proved, then the result is
  `needs_catchup`; validation performs no hidden replay.
- `authority_invalidation`: scope membership changed, a revision regressed, or authority,
  scope, or placement fences changed. The result is `invalidated`, not ordinary drift.

A mutation after D does not rewrite D. The phase guard compares immutable D with current
checkpoints and closes the attempt as `needs_catchup`. The Task 12 activation stage
repeats that staleness comparison before consuming a previously passed artifact.

## Structural, convergence, and search correctness

Before every plan-bound phase the worker reconstructs Task 8's exact compiled mapping,
settings, analyzers, strict dynamic policy, ownership `_meta`, and digest. It verifies
the deterministic physical index exists and has no alias. Validation never creates,
repairs, refreshes, or aliases an index.

Preflight rechecks Task 10's immutable C, caught-up state, converged requirement count,
and matching-or-newer `index_progress`, including equal-version incarnation and hash.
That durable proof avoids a second full catalog scan merely to reproduce catch-up.
For `no_drift`, the existing validation phases then perform bounded keyset document
reconciliation, exact aggregate/lifecycle/tenant/schema counts, lexical query checks,
and a final fenced boundary check. Active documents must be searchable; unpublished and
tombstoned documents remain physically durable but non-searchable. External versions,
incarnation checks, and complete-document comparison prevent stale recreation writes.

## Result and recovery model

Transport state and readiness result are distinct. `pending`, `validating`, and
`retry_wait` have no readiness result. Terminal mappings are:

| Workflow status | Readiness result | Meaning |
|---|---|---|
| `validated` | `passed` | Ready for a later activation decision at immutable D |
| `stale` | `needs_catchup` | Ordinary post-C or post-D canonical advance needs explicit convergence |
| `superseded` | `invalidated` | Authority, topology, generation, or convergence provenance no longer applies |
| `failed` | `failed` | Structural or supported search-correctness validation failed |

Retryable OpenSearch/transport failures remain `retry_wait`; they do not label the
generation invalid. Claims use `FOR UPDATE SKIP LOCKED`, lease tokens, expiry, and owned
updates. Final success repeats the boundary guard after the last exact index readback.
Worker privileges remain limited to selecting tenant-scoped evidence and updating its
own validation workflow columns; RLS stays enabled and forced.

## Activation handoff and lifecycle boundary

Task 12 consumes only a `passed` artifact and binds the validation ID, exact
generation/plan/index, B/C/D digests and vectors, generation version/epoch, compilation
and contract digests, verification timestamps, and result. It rechecks current
canonical/fence state and index/generation identity; `passed` is evidence at D, not an
evergreen permission.

Successful Task 11 validation leaves `state=building`, `seeding_complete=true`, and
`activated_at=NULL`. The legacy activation endpoint explicitly rejects plan-bound
generations. Task 11 creates no activation row, alias/pointer switch, serving change,
retirement, or relevance-quality evaluation. The separate [Task 12
resource](PLAN_BOUND_GENERATION_ACTIVATION.md) performs the serving transition only
after re-proving this evidence remains applicable.

After a generation has served and become retained, its historical passed D remains proof
of original readiness but is not proof of current rollback applicability. Task 13 verifies
immutable plan/index ownership and catches retained data up through a new R without
pretending D covers later canonical mutations. See
[durable retained-generation rollback](DURABLE_GENERATION_ROLLBACK.md).
