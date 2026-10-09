# P1 Task 17 — Durable generation recovery and abandonment

Task 17 extends the existing plan-bound generation lifecycle. It closes only the
canonical drift/reclamation boundary when the qualification below passes; it does
not establish overall P1 release qualification.

## Architecture and drift

Planning, immutable compilation, managed construction, externally versioned
projection/index work, rebuild completion, validation, activation, rollback,
retirement and physical cleanup remain the authoritative machinery. Recovery adds
attempt identity and history to catch-up, validation and plan activation. It does
not build a second index, change serving routing, or introduce another deletion
worker.

| Change | Meaning and response |
| --- | --- |
| Canonical mutation revision increases after C or D | Recoverable while the original plan, topology, authority and serving fence remain applicable. Capture another immutable C and then D. |
| Mutation during convergence | C remains fixed. Convergence covers its requirements; later validation compares a fresh D. Mutation beyond C requires another attempt. |
| Mutation after D or after activation request | Activation rechecks the exact boundary and fails closed. A new catch-up/validation/activation chain is required. |
| Source/scope set, authority generation, scope epoch, placement epoch or controller lifecycle permission changes | Original rebuild/plan semantics no longer prove applicability. Refuse forward recovery of that lineage. |
| Source registration revoked or principal changed | Public authentication and workers refuse current authority. Existing evidence remains readable only to an authorized controller. |
| Original serving fence changes | Refuse the old plan. A newer plan is required; recovery cannot retarget its immutable intent. |
| Generation activates, is retained/retired, is abandoned, or cleanup owns it | Recovery cannot revive the resource. Existing lifecycle rules determine the next operation. |
| Compiled artifact, physical name, construction/rebuild binding or engine contract mismatch | Fail closed on provenance/ownership ambiguity. Explicit abandonment can preserve the failed intent; cleanup still needs independent exact ownership proof. |

The canonical vector includes source/scope identity, mutation revision, authority
generation, scope epoch and placement epoch. Visibility-affecting canonical
changes participate in this vector and in existing index/projection requirements.
New registry publication alone does not rewrite an earlier immutable plan; the
exact compilation, activation intent and original serving fence govern it.

## Durable attempts and states

`generation_catchup_attempt`, `generation_validation_attempt` and
`plan_generation_activation_attempt` retain all historical rows. The original
table names are updatable `security_invoker` views selecting the current row,
allowing established workers to keep their execution machinery. Forced RLS stays
on the underlying tables. Each resource has an explicit UUID, monotonically
increasing per-generation attempt number, tenant-qualified predecessor and one
current execution authority. Only terminal current attempts can relinquish that
authority. All terminal result fields and superseded rows are immutable; changing
`is_current` records authority selection without changing historical conclusions.

Catch-up reuses `pending`, `catching_up`, `retry_wait`, `caught_up`, `failed` and
`superseded`. An ordinary transient engine failure retries the same attempt and C;
it does not capture a new target. `caught_up` and `failed` can have a successor if
the full eligibility proof still passes. `superseded` marks terminal invalidation
and cannot authorize another recovery attempt. Validation reuses `pending`,
`validating`, `retry_wait`, `validated`, `stale`, `failed`, `superseded` and its
existing readiness result. `validated`, `stale` and `failed` can have successors;
unfinished or invalidated authority cannot be replaced silently. Activation
reuses its pending/activating/retry/active/failed/invalidated states. A failed or
invalidated activation can have a successor only with a new currently applicable
passed validation. An active activation is permanent historical evidence.

Rebuild baseline B never changes. A fresh catch-up selects Cn under tenant/scope
locks. After a successful predecessor it scans scopes changed since that C; after
a failed predecessor it scans changes relative to B. It reuses cumulative rebuild
requirements and existing externally versioned index work/progress. It resets
seeding readiness while work converges, preserving the same generation and index.
No full rebuild occurs merely to move the canonical boundary forward.

Validation binds its UUID to the exact catch-up UUID, Cn, a fresh immutable
observation Dn, compiled contract, generation version/epoch and serving fence.
Workers check the current catch-up identity even when two targets have identical
digests. Activation requires the current passed validation, its exact current
converged catch-up, unchanged D, unchanged original plan/serving fence and full
physical provenance. It checks again in the worker transaction before switching
serving authority. It cannot search history for some older successful result.

The audit chain is:

```text
immutable plan → compilation → construction → generation
  → original rebuild baseline B
  → catch-up UUID / number / predecessor / Cn
  → validation UUID / number / predecessor / catch-up UUID / Dn / serving fence
  → activation UUID / number / predecessor / exact validation UUID
```

## Public contract and operator recovery

Define `G` as:

```text
/v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/generation-plans/{plan_id}/generation
```

| Endpoint | Closed request body |
| --- | --- |
| `POST G/catch-up-attempts` | `{"catchup_id":"UUID","supersedes_id":"UUID or null"}` |
| `GET G/catch-up-attempts/{catchup_id}` | No body; exact historical resource. |
| `POST G/validation-attempts` | `{"validation_id":"UUID","supersedes_id":"UUID or null","catchup_id":"UUID"}` |
| `GET G/validation-attempts/{validation_id}` | No body; exact historical resource. |
| `POST G/activation-attempts` | `{"generation_activation_id":"UUID","supersedes_id":"UUID or null","validation_id":"UUID"}` |
| `GET G/activation-attempts/{generation_activation_id}` | No body; exact historical resource. |
| `POST /v1/generations/{generation_id}/abandonment` | `{"abandonment_id":"UUID","reason":"operator_stopped"}` with the reason enum below. |
| `GET /v1/generations/{generation_id}/abandonment` | No body; immutable abandonment evidence. |

The predecessor field is required, including explicit null for a first attempt.
UUIDs identify logical resources. Exact same identity and request returns the same
resource (200 after first recovery creation, which is 202). Changed predecessor,
linked validation/catch-up or generation with an existing UUID yields deterministic
409. Distinct successor requests must name the exact current terminal predecessor;
one wins and another conflicts. Optional `Idempotency-Key` must equal the body UUID
or returns 400; it cannot redefine resource identity. Unknown fields return 422.
The existing singular POST endpoints retain their closed empty bodies and return
the first attempt on retry; their GET endpoints expose the current attempt.
Explicit UUID endpoints expose history after supersession or lifecycle completion.
All endpoints retain authenticated tenant and lifecycle-controller authorization.

After canonical drift: read current catch-up/validation, create a new catch-up
with its predecessor UUID, wait for `caught_up`, create a validation naming that
exact catch-up and prior validation, wait for `validated`/`passed`, then request
activation naming that exact validation. If an earlier activation was invalidated,
name its UUID as the activation predecessor. A stale D requires another chain.
Unfinished authoritative attempts must finish, fail or lose their expired lease
through existing takeover; a new request cannot cancel them implicitly. Search
continues reading the active generation throughout recovery until explicit
activation commits.

## Locks, fencing and failure recovery

Creation and activation serialize on the established tenant advisory lock, scope
locks and generation/resource locks. Partial uniqueness and tenant-qualified FKs
enforce one current resource and exact lineage. SQL guards require pending unleased
new catch-up/validation resources and preserve terminal evidence. Worker completion
checks exact attempt UUID, worker/lease token, generation version/epoch and current
applicability. An expired old worker cannot publish a new attempt's result.

Transaction termination before creation/completion commit publishes no partial
result. An acknowledgment lost after commit is reconciled by the same UUID.
Enqueue interruption retains durable work or rolls it back atomically; existing
progress and external versioning allow takeover. Canonical mutation can continue,
but it never changes C or D and cannot silently authorize serving.

## Explicit abandonment and reclamation

An idle recoverable generation is not abandoned. Only an authenticated explicit
operation changes a plan-bound, never-served `creating`/`building` generation to
terminal `abandoned`. Reasons are `operator_stopped`, `plan_inapplicable`,
`intent_superseded`, or `provenance_invalid`; they record the operator's decision,
not an automatic age policy. No TTL/retention policy is introduced.

The atomic SQL operation locks the tenant/resource and dependent rows, rejects
active/retained/previously activated resources, pending activation/rollback
participation and unexpired worker leases, records the original generation snapshot,
plan/name, actor/request, reason and serving fence, then increments version/epoch.
It closes unfinished construction/rebuild/catch-up/validation/reconciliation and
cancels pending index/visibility work with transition evidence. Completed attempt
history remains unchanged. Expired authority cannot resume after abandonment.
Previously served retained resources continue to use Task 14 retirement.

Reclamation uses the existing Task 15 endpoint and worker:

```text
POST /v1/generations/{generation_id}/cleanup
Idempotency-Key: fresh cleanup UUID
{}
```

Cleanup authority has exactly one tenant-qualified retirement or abandonment
reference. The retired branch is preserved. The abandoned branch requires recorded
managed construction, including an interrupted construction intent. It rederives
the exact immutable compiled mapping/settings/metadata and physical name. Existing
Task 15 checks still reject serving/rollback-relevant targets, changed serving
fences, foreign/manual indexes and replacements. The actual engine UUID is recorded
before deletion; repeated ownership proof and resource locks surround the external
delete. Missing-index reconciliation and durable cleanup phases survive lost
acknowledgments. Evidence survives physical deletion. A generation abandoned before
any managed allocation intent has no managed physical resource to reclaim; it does
not authorize deletion of an arbitrary index with a guessed name.

## Migration and limitations

Migration `0039` follows `0038`, backfills existing UUID/attempt metadata and exact
validation catch-up links without changing original evidence, retains role grants
and forced RLS, adds tenant-qualified references/current uniqueness and the
abandonment/cleanup extension. No historical migration is rewritten. Empty/legacy
safe downgrade is supported. Downgrade refuses any plan-bound attempt/activation
or abandonment evidence, including first attempts, to avoid erasing published
identity or history.

Recovery is limited to an applicable original plan and unchanged topology/control
epochs. It does not create a replacement plan, automatically abandon resources,
relax deadlines, or establish performance/restore/pilot qualification. Persistent
canonical mutation can require repeated attempts. Physical provenance ambiguity
requires operator investigation; cleanup cannot waive ownership proof.

## Qualification — 2026-10-03

**Task 17 COMPLETE.** The canonical drift/reclamation blocker is closed at this
boundary. Overall P1 remains IN PROGRESS; capability/runtime parity, production
performance, restore, pilot and production-timing reconciliation are not qualified.

| Gate | Result |
| --- | --- |
| New recovery/abandonment/populated migration tests | 48 passed (25 recovery, 21 abandonment, two migration), 0 failed/errors/skipped, 2 warnings, exit 0; pytest 157.51 s. |
| Final focused recheck after the privilege fix | 60 passed, 0 failed/errors/skipped, 2 warnings, exit 0; command 198.36 s. |
| Existing lifecycle regressions | 319 passed, 0 failed/errors/skipped, 2 warnings, exit 0; pytest 688.62 s, command 697.92 s. |
| Exact full-suite command | 664 passed, 0 failed, 0 skipped, 0 errors, 2 warnings, exit 0; pytest 1017.9 s, command 1045.733 s. |
| Whole-repository Ruff format/lint | Passed, 297 files already formatted; no configuration weakening. |
| Strict configured mypy | Passed, 98 source files. |
| `git diff --check` and staging audit | Passed; no staging or commits. |
| Inherited preservation | 464 original fingerprints: 450 byte-identical, no missing files; 14 reviewed Task 17 integration changes, including three append-only documents with original prefixes preserved. |

The final focused recheck includes all 48 new cases, safe empty migration
roundtrips and the existing release/security suite. The 319-test focused lifecycle
batch passed before the final trigger ACL correction and was exercised again in
the passing full suite after it. The first full run (663 passed, one failed) is
retained: its unchanged security assertion caught the missing PUBLIC-execute
revocation. Migration 0039 and the upgraded test database now revoke that grant;
no historical evidence was erased to apply the permission correction.

The exact command was:

```bash
docker compose --env-file .env.example --profile test run --rm tests
```

The supported Task 16 Docker Desktop 4.93.0 environment reports Engine 29.8.1 and
Compose 5.5.1. PostgreSQL/OpenSearch service identities are retained. No Docker
restart, resource adjustment, deadline/timeout/concurrency/worker-count change or
dependency update was made. The two warnings are the existing FastAPI/Starlette
HTTPX/AnyIO deprecations. Full preflight also passed source/tests/migration Ruff and
strict mypy. Qualified source/configuration hashes match the built implementation.

Tests exercise scenarios A–F, same-boundary attempt fencing, latest failed/pending
validation refusal, mutation immediately before activation, retained serving
through recovery, controller revocation, API/application and app/worker RLS tenant
isolation, fresh/upgrade/downgrade/refusal migrations, authoritative-worker
abandonment refusal, replacement-index refusal and retained retirement behavior.
Real subprocess termination covers creation before/after commit, enqueue,
convergence and validation completion, abandonment before/after commit, lost index
creation acknowledgment, and seven Task 15 cleanup/deletion boundaries.

[Raw evidence](task17-evidence/README.md) retains exact commands, complete logs,
counts, timing, source hashes and preservation checks, including corrected draft
failures. None of the draft failures is counted as a qualification pass.
