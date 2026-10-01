# Compiled OpenSearch index construction

Schema `0031` implements P1.3 Task 8. It consumes one plan-bound Task 7
generation and its exact immutable compilation, constructs exactly one owned physical
OpenSearch index, verifies its stable structure, and performs only `creating → building`.

```text
registry publication
    ↓ activation intent
serving-aware compatibility + exact compiled artifact
    ↓ generation plan
plan-bound generation in creating
    ↓ compiled index construction (0031)
owned, empty, structurally verified OpenSearch index
    ↓ creating → building
durable initial population (0032) → bounded catch-up (0033) → [later] validation → activation
```

After this boundary the physical index exists and its configuration is verified. It is
empty, non-serving, and has no aliases. No catalog rebuild, catch-up, validation,
activation, serving-pointer change, or search-result change occurs.

## Public and worker contract

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/compiled-index
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/
     generation-plans/{plan_id}/generation/compiled-index
```

POST accepts only the closed empty object `{}`. The route selects the exact immutable
plan and its already-constructed generation. The caller cannot provide a generation ID,
physical name, compilation, mapping, settings, analyzer, registry revision, digest, or
ownership evidence. `Idempotency-Key`, when present, must equal the plan ID. The first
request returns `202`; exact retries return the same durable job with `200`.

The existing indexer claims due construction rows with tenant-scoped `SKIP LOCKED`
leases. Plan-bound generations are excluded from legacy `prepare` and legacy seeding.
Unrelated generations and tenants remain concurrently executable.

## Exact artifact and generation binding

Before OpenSearch is contacted, the worker re-reads the generation under forced RLS and
checks its creation-state version/epoch fence and immutable job provenance. It loads only
the generation's `compilation_id` through the existing typed loader, which verifies the
source registry binding, compiler `1.0`, artifact schema `1.0`, typed artifact structure,
and recomputed compiled semantic digest. The generation's registry ID, target revision,
target registry digest, compilation ID, compiler version, artifact schema version, and
compiled digest must all match that row.

The executor consumes `CompiledLexicalRegistry.index_contract`; it never reads the
registry source to reconstruct index behavior and never chooses a latest compilation.
`index_contract_digest` is SHA-256 over canonical JSON of that typed sub-contract and is
persisted with the job.

## Physical identity and ownership proof

Task 8 reuses the generation's immutable `sp-title-v1-{generation_uuid_hex}` physical
name. UUID allocation occurred durably in Task 7, so retries and restarts recover the
same name without process state. The construction table has a unique physical-name
constraint, and its insertion guard rejects any other PostgreSQL generation already
using that name.

The mapping `_meta` contains immutable ownership schema, tenant, generation, plan,
registry, activation, target revision/digest, compilation, compiler/artifact versions,
compiled digest, and index-contract digest. A matching name alone is never accepted.
`resource_already_exists_exception` enters the full verification path and succeeds only
when all ownership and physical semantics match exactly.

## Structural verification

The executor builds shard/replica settings, controlled analyzer definitions, strict
dynamic mode, and field mappings from the typed artifact. Readback verifies:

- exact property set, field types, indexed/doc-values behavior, and analyzers;
- shard/replica counts and the compiled analysis configuration;
- exact immutable ownership metadata and artifact identities;
- absence of aliases and absence of documents.

Only stable semantic fields are compared; unrelated server-generated settings are not.
Mapping, settings, ownership, alias, or non-empty mismatches are terminal and cannot move
the generation to `building`.

## Durable state, failures, and concurrency

`platform.generation_index_construction` stores the exact generation/index/compilation
fence, index-contract digest, request audit evidence, state, attempts, lease, next retry,
redacted error, and start/verification/completion times. States are `pending`,
`constructing`, `retry_wait`, `completed`, and `failed`. Identity and provenance are
immutable under a trigger.

OpenSearch and PostgreSQL cannot share a transaction. Recovery is therefore deliberate:

- failure before create leaves a retryable durable row;
- failure after create leaves an owned index whose mapping metadata and complete
  structure are re-proved on retry;
- OpenSearch outage records `retry_wait` and leaves the generation `creating`;
- a PostgreSQL rollback after verification leaves the job uncompleted; retry adopts the
  same verified index;
- incompatible pre-existing indexes fail without delete/recreate or mutation;
- lease tokens and generation version/epoch predicates fence stale workers;
- concurrent claims converge on one row and deterministic physical name.

After successful readback, one PostgreSQL transaction checks the live lease, updates the
generation only if it is still the exact `creating` version/epoch, appends the lifecycle
audit, records `verified_at`, marks the job completed, and commits `building` version 2.
Duplicate completion cannot repeat the lifecycle transition.

## Isolation, migration, and compatibility

The job table uses enabled and forced RLS for application and worker roles. Application
access is tenant-scoped SELECT/INSERT with the authenticated source required on insert;
the worker receives tenant-scoped SELECT and narrow workflow-column UPDATE only. The
worker receives tenant-scoped read-only access to the exact plan, compilation, and
registry revision needed for integrity verification. Neither runtime role has delete or
bypass-RLS authority.

`0031_compiled_index_construction.py` is the linear successor to `0030`. Downgrade
refuses to discard any construction evidence. Legacy generations keep null Task 7
provenance and continue through their existing prepare/seed workflow; they are neither
backfilled nor eligible for this Task 8 job.

Focused integration coverage is in `tests/test_compiled_index_construction.py`. It covers
the happy path, exact retries, concurrent API/worker attempts, lost responses, existing
wrong indexes, corrupt artifacts, outage/recovery, PostgreSQL rollback after external
verification, forced RLS, narrow privileges, closed OpenAPI input, and downgrade refusal.
Live restart and outage qualification use
`tests/compiled_index_construction_probe.py`,
`scripts/compiled-index-construction-restart.ps1`, and
`scripts/compiled-index-construction-opensearch-outage.ps1`.

## Boundary after Task 8

`building` now means only that a plan-bound physical index exists, is owned by the exact
generation, and matches its exact compiled artifact. The next smallest boundary is a
durable initial catalog rebuild/population for this compiled generation. Task 8 does not
perform or request that rebuild.
