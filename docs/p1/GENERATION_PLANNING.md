# Durable generation planning

Schema `0028` establishes durable serving-baseline provenance and serving-aware
compatibility. Schema `0029` adds the immutable generation plan that consumes that
evidence. Planning records an approved semantic transition; it does not execute it.

```text
Registry Publication → Activation Intent → Registry Compatibility → Compilation
                                                        │
Exact Serving Baseline (or explicit bootstrap) ─────────┘
                         ↓
            Serving-aware Compatibility
                         ↓
               Generation Plan (0029)
                         ↓
            Generation Construction (0030)
                         ↓
       Index Construction (0031) → Rebuild → Catch-up → Validation → Activation
                         ↓
                 Serving Baseline
```

The boundary is deliberate. A plan says: given one activation intent, one exact compiled
target and one exact current serving observation, policy approved this future construction
path. It does not reserve a generation UUID, create a `search_generation`, create an
OpenSearch index, or make a result serve.

## Public contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans/{plan_id}
```

The closed POST body contains only `plan_id` and `compatibility_analysis_id`. The route
selects the exact registry and activation intent. All target, compiler, artifact,
compatibility, baseline, fence and decision evidence is resolved and verified by the
server. The optional `Idempotency-Key` must equal `plan_id`.

Creation returns 201. An exact retry returns the original resource with 200 and
`duplicate: true`, even if its serving observation later becomes historical. Reusing the
same plan ID for a different registry, activation or analysis returns
`IDEMPOTENCY_CONFLICT`. A missing or foreign resource is non-disclosing 404. Stale
serving evidence returns `STALE_SERVING_COMPATIBILITY`. Registry-only compatibility is
not in the serving-aware resource table and therefore returns
`COMPATIBILITY_ANALYSIS_NOT_FOUND` rather than being promoted into planning evidence.

GET recovers one exact historical decision. Recovery verifies the referenced compilation
artifact and plan/evidence coherence, but does not reinterpret the plan using today's
serving state.

## Immutable semantic identity

`platform.generation_plan` is keyed by `(tenant_id, plan_id)` and persists:

- registry ID, activation ID, requested target revision and target semantic digest;
- compilation ID, compiler version, artifact schema version and compiled semantic digest;
- serving-aware analysis ID, compatibility algorithm, classification and policy reason;
- baseline ID/kind/digest, bootstrap serving-history count where applicable, and the exact
  serving-fence digest;
- `planning_policy_version = generation-planning/1.0` and
  `transition = construct_generation`;
- authenticated principal/source, request ID and creation time as audit evidence.

The timestamp is not semantic identity. There is no "latest" lookup and no mutable
publication head, alias observation or current mapping in the plan. Composite foreign
keys bind the activation target, the complete compilation provenance tuple, and the
serving-aware analysis decision tuple. A database insertion guard compares the remaining
nullable baseline fields with the exact analysis before insertion.

The planning policy is explicitly versioned so later rules cannot silently change the
meaning of an existing plan. Policy `generation-planning/1.0` preserves the serving
analysis classification vocabulary and authorizes `construct_generation` for both
currently supported decisions:

| Serving baseline | Compatibility decision | Reason | Planned transition |
|---|---|---|---|
| Bootstrap | `initial_configuration` | `no_serving_generation` | `construct_generation` |
| Legacy fixed runtime | `rebuild_required` | `legacy_requires_reconstruction` | `construct_generation` |

`construct_generation` describes what a future executor may do. It is not construction.
No future generation UUID is allocated by planning.

## Activation and compilation binding

The serving-aware analysis already binds one activation intent to one requested registry
revision and one compilation. Planning accepts only that resource and copies its exact
evidence. SQL foreign keys independently require the plan's activation/revision tuple and
the full compilation tuple to exist for the same tenant.

Before insertion and on recovery, the application uses the existing compilation integrity
path. It verifies registry/revision/digest provenance, validates the typed artifact and
recomputes its semantic digest. Planning never substitutes a newer compilation. Corrupt
artifact or digest evidence fails closed.

Historical registry-to-registry compatibility remains useful configuration history, but
its `analysis_mode=registry_comparison` and `planning_eligible=false` contract is
unchanged. It cannot satisfy the plan's foreign key or creation lookup.

## Serving baseline, fence and ABA protection

Task 6 reuses the Task 5/0028 serving evidence rather than introducing another fence.

- **Bootstrap** means no active generation. The plan has no baseline ID/digest and retains
  the exact count of generations that have ever served plus the derived bootstrap fence.
  In `empty → serving → empty`, the non-null `activated_at` history count increases, so an
  old bootstrap fence can never become current again.
- **Legacy fixed runtime** means one exact active `title-index-v1` generation observed
  through immutable `legacy_fixed_runtime` provenance. Its UUID, placement, version,
  epoch and activation time form the authoritative serving fence retained by the analysis;
  the plan binds its baseline ID and semantic digest. The platform cannot prove
  equivalence with a compiled registry target, so the result remains conservatively
  `rebuild_required`.
- **Compiled registry runtime** remains a reserved baseline shape for a future trusted
  construction path. Planning does not fabricate it or admit one through the current
  fixed-runtime capture API.

PostgreSQL is authoritative. OpenSearch aliases, mappings, timestamps and caller
assertions are never used to decide freshness.

## Transaction and race safety

Plan creation runs in one authenticated database transaction and acquires the existing
`index-generation:<tenant>` transaction advisory lock. Generation activation and
retirement use the same lock. While holding it, planning resolves the exact serving-aware
analysis, verifies compilation integrity, recomputes the authoritative PostgreSQL serving
fence/current baseline, and inserts the plan.

The `BEFORE INSERT` database trigger acquires that lock again transactionally and repeats
the exact analysis/coherence and authoritative serving checks. This protects direct SQL
inserts as well as the API. A serving change that happens before planning obtains the lock
makes the analysis stale. A serving change queued after planning obtains the lock can run
only after the immutable plan commits. Concurrent exact creates serialize and converge on
one row; no application-process mutex participates.

## Tenant isolation and immutability

The plan table has enabled and forced RLS using authenticated `app.tenant_id`. The
non-superuser, non-`BYPASSRLS` runtime role receives SELECT and INSERT only; UPDATE,
DELETE and broad grants are absent. Tenant appears in every primary/composite foreign key,
so cross-tenant evidence cannot be assembled into a plan. API recovery follows the
existing non-disclosing 404 convention. Direct SQL integrity tests cover mismatched
revision, digest, compilation, baseline and fence evidence.

## Execution-free and OpenSearch-independent

Creating or recovering a plan uses durable PostgreSQL evidence only and remains available
while OpenSearch is unavailable. It performs none of the following:

- create or mutate `search_generation` or generation lifecycle transitions;
- allocate a generation UUID, create an index, or read/change an alias;
- enqueue rebuild, catch-up, index or visibility work;
- mutate canonical state, projection/materialization state or publication state;
- validate or activate a generation, change serving state, or change search results.

Focused tests take before/after snapshots of every other tenant-bearing platform table,
the OpenSearch index inventory and the public search response. The restart probe recovers
the complete plan and exact semantic digest after PostgreSQL/API restart. The outage probe
creates and recovers a plan after OpenSearch is stopped.

## Migration and qualification

Migration `0029_generation_planning.py` is the linear successor to `0028`. It creates the
plan table, supporting uniqueness/indexes, composite foreign keys, insertion guard, forced
RLS and narrow grants. Downgrade refuses to discard plan history; an empty schema can move
`0029 → 0028 → 0029` cleanly. The current runtime schema expectation is `0038` after
the separate construction, rebuild, catch-up, validation, activation, rollback,
retirement and cleanup migrations.

Focused coverage is in `tests/test_generation_planning.py`. Live recovery and outage
coverage is in `tests/generation_planning_probe.py`,
`scripts/generation-planning-restart.ps1`, and
`scripts/generation-planning-opensearch-outage.ps1`.

## Boundary after Task 6

Task 6 still ends at the durable decision. Task 7 now consumes that decision through the
separate [generation construction boundary](GENERATION_CONSTRUCTION.md), allocating one
plan-bound `search_generation` identity with exact compiled-runtime provenance. Compiled
mapping/index construction and executor leasing are now implemented by the separate
[Task 8 boundary](COMPILED_INDEX_CONSTRUCTION.md). Rebuild, catch-up, validation, and
[activation](PLAN_BOUND_GENERATION_ACTIVATION.md) remain separate from planning and are
not started by Task 7 construction.

## Task 13 rollback relationship

Rollback does not reopen or mutate a generation plan. It binds the retained generation
back to this immutable plan and compilation provenance, then captures a new serving fence
and canonical applicability boundary R. The plan's original serving fence remains
historical construction authorization, not current rollback authorization; see
[durable retained-generation rollback](DURABLE_GENERATION_ROLLBACK.md).
