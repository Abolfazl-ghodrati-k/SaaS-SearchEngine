# Durable generation construction

Schema `0030` implements P1.3 Task 7: one immutable generation plan constructs exactly
one durable future `search_generation` identity. Construction binds runtime provenance;
it does not execute the generation.

```text
serving-aware compatibility
        ↓
immutable generation plan (0029)
        ↓
plan-bound search_generation in creating state (0030)
        ↓
compiled index construction (0031) → initial rebuild (0032) → bounded catch-up (0033) → [later] validation → activation
```

## Public contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans/{plan_id}/generation
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans/{plan_id}/generation
```

POST requires the closed empty object `{}`. The caller cannot restate a generation UUID,
revision, compilation, digest, compatibility result, baseline, fence, policy or transition.
An optional `Idempotency-Key` must equal `plan_id`. The server allocates the UUID only
after it locks the exact plan and proves that no construction already exists.

The first POST returns 201. Exact retries, including retries after a committed response is
lost, return 200 with `duplicate: true` and the same generation UUID and creation time.
GET recovers the resource from PostgreSQL. Wrong paths and foreign-tenant plans are
non-disclosing 404s. Unknown body fields are rejected.

## Existing generation identity and state

Construction reuses `platform.search_generation`; it does not introduce a competing
generation model. Its existing `creating` state precisely means that identity exists but
OpenSearch preparation has not moved it to `building`. New plan-bound rows start with
version and epoch 1, no seed cursor, no completion marker and no activation/retirement
timestamps.

Legacy generations remain valid with all construction-provenance columns null. A database
all-or-none constraint prevents partially bound rows. For plan-bound generations the row
stores the plan, registry, activation, target revision/digest, compilation, compiler and
artifact-schema versions, compiled digest, planning policy, authorized transition, and
construction principal/source/request audit evidence. `search_generation.created_at` is
the authoritative construction time.

## Plan and compiled-runtime binding

The plan is the immutable authorization boundary. Construction requires its persisted
`transition = construct_generation` and copies only its exact provenance. It never selects
a newer analysis, compilation or plan and never re-runs compatibility or planning policy.
It does re-use compilation integrity verification: registry input binding and typed
artifact structure are checked and the compiled semantic digest is recomputed. Corruption
therefore fails closed before a generation row can commit.

Construction does not recheck the plan's old serving fence. Current serving state was the
mutable fact fenced while the plan was created; once committed, the plan is durable
authorization to establish a non-serving identity. Serving freshness must be fenced again
by a later action if that action depends on it. Construction itself cannot affect serving.

PostgreSQL enforces the complete tenant-qualified plan/provenance tuple with a composite
foreign key. `(tenant_id, generation_plan_id)` is unique, so one plan can bind at most one
generation. The update guard makes identity, plan provenance, construction audit evidence
and creation time immutable. An insert guard forces every plan-bound row to begin in the
unexecuted `creating` shape.

## Transaction, locking and recovery

POST is one authenticated transaction. A transaction advisory lock derived from the exact
tenant and plan identity is the concurrency lock; this avoids granting UPDATE privilege
on immutable plans. Concurrent requests serialize on that identity; only the first
allocates and inserts a UUID, while later requests recover it. The database unique
constraint is the final defense against duplicate construction.

Construction deliberately does not acquire `index-generation:<tenant>`. Unlike planning,
activation and retirement, it does not inspect or mutate serving lifecycle state. Taking
the tenant-wide lock would add serialization without protecting a relevant invariant.
Plan-scoped locking also means a rollback after UUID generation leaves no durable orphan;
the next request may safely allocate the only committed identity.

## Tenant isolation and execution stop

`search_generation` retains enabled and forced RLS. The runtime role receives narrow
column-level INSERT privilege and an insert policy requiring the authenticated tenant, a
non-null plan, and the authenticated source. Tenant identity appears in the plan foreign
key and uniqueness constraints. UPDATE access cannot change construction provenance.

Construction is PostgreSQL-only. It does not contact OpenSearch, create an index or alias,
create rebuild/catch-up/validation/index/visibility work, transition lifecycle state,
change the serving generation, mutate canonical/projection state, or change search
results. Existing execution APIs are intentionally not invoked.

## Migration and qualification

`0030_generation_construction.py` is the linear successor to `0029`. Downgrade refuses to
drop any committed construction provenance. When no plan-bound generation exists,
`0030 → 0029 → 0030` is legal and legacy generation rows remain valid.

Focused coverage is in `tests/test_generation_construction.py`. Restart and OpenSearch
outage coverage is provided by `tests/generation_construction_probe.py`,
`scripts/generation-construction-restart.ps1`, and
`scripts/generation-construction-opensearch-outage.ps1`.

## Boundary after Task 7

Planning decides and records authorization. Construction allocates and binds an identity.
Rebuild establishes canonical baseline coverage. Catch-up converges changes after that
baseline. Validation proves readiness. Activation changes serving state. Task 7 stops
before the first execution step. Task 8 now consumes this boundary through the separate
[compiled OpenSearch index construction](COMPILED_INDEX_CONSTRUCTION.md) workflow; Task 7
itself remains PostgreSQL-only and execution-free.
