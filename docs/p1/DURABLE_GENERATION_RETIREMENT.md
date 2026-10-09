# Durable generation retirement

Migration `0037` implements P1.3 Task 14 as an explicit, atomic PostgreSQL
transition from `retained` to `retired`. Retirement removes one exact generation
from every future serving and rollback path while preserving its identity,
provenance, lifecycle history, and physical OpenSearch index.

```text
active A + retained B
  → authenticated retirement request for B
  → tenant lock + authority, target, and serving snapshot
  → one PostgreSQL commit:
       B retained(version n, epoch e)
         → retired(version n+1, epoch e+1)
       append generation transition
       store immutable retirement evidence
       cancel outstanding PostgreSQL delivery work for B
```

The currently active generation is never a valid retirement target. The active
generation remains the sole search authority throughout the transition. Retirement
does not invoke OpenSearch, change an alias, change routing, mutate a document, or
delete the physical index.

## Public contract

```http
POST /v1/generations/{generation_id}/retirement
Idempotency-Key: <retirement UUID>
Content-Type: application/json

{}

GET /v1/generations/{generation_id}/retirement
```

The body is a closed empty object. Tenant, source, principal, lifecycle state,
physical index, plan identity, serving generation, authority vector, and serving
fence are derived by the server. The first successful request returns `201`; an
exact replay returns the same resource with `200` and `duplicate=true`.

One generation has at most one retirement resource, and a retirement UUID is
globally unique. Reusing either identity for a different pair returns
`IDEMPOTENCY_CONFLICT`. A retired generation without Task 14 evidence, such as a
historical operator-cancelled generation, returns `GENERATION_ALREADY_RETIRED`;
the service never fabricates evidence for an earlier transition.

Missing and cross-tenant targets return `GENERATION_NOT_FOUND`. Active targets
return `GENERATION_ALREADY_ACTIVE`; creating and building targets return
`GENERATION_NOT_RETAINED`. Unknown body fields and malformed or missing bodies are
rejected by the closed schema. The authenticated source must own a
lifecycle-authoritative scope.

## Eligibility and legacy compatibility

PostgreSQL `search_generation.state` is the eligibility authority:

- `active` is the sole serving generation and cannot be retired;
- `retained` is non-serving and preserves potential Task 13 rollback eligibility;
- `retired` is terminal and is ineligible for activation and rollback.

Task 14 accepts an explicitly retained legacy generation because retirement needs
only authoritative tenant identity and lifecycle state. It does not claim that the
legacy generation has modern plan or compilation provenance. The nullable plan ID
and complete pre-retirement row snapshot preserve the evidence that actually exists.
Modern provenance is neither reconstructed nor fabricated.

Retained state alone does not authorize rollback. Task 13 also requires completed
plan-bound activation and construction evidence, coherent physical ownership,
canonical convergence, and current authority and serving fences. Legacy retained
generations keep Task 13's `LEGACY_ROLLBACK_NOT_SUPPORTED` rule.

The Task 13 rollback request and worker both require the exact `retained` state and
version/epoch fences. After retirement, a new rollback request fails eligibility;
an already durable rollback intent becomes stale and terminates `invalidated`.
New activation attempts reject retired generations, and a database trigger makes
every transition out of `retired` illegal. Task 12 preserves an exact replay of a
completed plan-bound activation as historical evidence; it cannot execute the
transition again or change retired eligibility. There is no unretirement operation.

Creating/building cancellation remains an internal operator lifecycle tool. It is
not the public retained-generation retirement contract. The same database guard now
rejects active-to-retired transitions for both public and operator paths.

## Serialization and transaction boundary

Retirement uses the same `index-generation:<tenant>` advisory transaction lock as
activation, rollback, planning, and delivery commits. The lock order is tenant lock,
authoritative ownership scopes, target generation, then current active generation.
The request captures:

- the full retained target row, including version, epoch, physical ownership, plan,
  registry, compilation, and construction fields;
- the full current serving row, if one exists;
- the canonical authority/scope/mutation/placement vector;
- the derived serving-fence digest;
- authenticated principal, source, request, and idempotency identities.

The security-definer commit function independently reacquires the tenant lock,
recaptures the authority vector, locks the target and active rows, and compares the
exact target version/epoch and serving snapshot. It also independently computes the
canonical active/bootstrap serving-fence digest inside PostgreSQL before recording it.
A changed authority vector, serving
generation, lifecycle state, version, epoch, activation time, or other serving-row
field prevents the commit. This detects stale reads and A→B→A serving ABA changes.
Database constraints and the existing one-active-generation unique index remain the
last safety net.

The generation state/version/epoch change, immutable retirement row, transition
audit, and cancellation of outstanding visibility/index delivery records all commit
together. A crash before commit leaves the generation retained and eligible. A crash
after commit leaves one canonical retired result that an exact retry reads. There is
no leased worker because the operation contains no external work and fits in one
bounded PostgreSQL transaction.

## PostgreSQL and OpenSearch boundary

PostgreSQL owns serving authority and retirement eligibility. Retirement retains all
generation, plan, compilation, construction, rebuild, catch-up, validation,
activation, rollback, serving-baseline, transition, and tenant records. The
retirement row stores the exact pre-transition generation and serving snapshots for
audit and later cleanup qualification.

OpenSearch is deliberately absent from the retirement commit. The concrete index
may still contain every document it held before retirement. Search continues to
resolve only PostgreSQL's active generation, so the retired artifact is unreachable
through serving while remaining available for investigation and Task 15 cleanup.

Physical deletion, retention count/TTL policy, storage-pressure decisions, garbage
collection, and reclamation are Task 15 concerns. They must use retirement evidence
as an input and must not reinterpret retirement as proof that deletion has occurred.

## Tenant isolation and immutable evidence

Forced RLS limits application reads to the authenticated tenant and requesting
source, and worker reads to its transaction-local tenant. Neither runtime role can
insert, update, or delete retirement evidence directly. Only the application role
may execute the narrowly checked commit function; it verifies transaction-local
tenant/source context and active source/principal ownership. A trigger makes every
completed retirement row immutable, and downgrade refuses to discard any retirement
history.

## Qualification

Focused tests cover successful plan-bound and legacy retirement, active protection,
exact and concurrent retry, conflicting identities, activation and rollback races in
both serialized orders, stale target/serving/authority and ABA fences, terminal
activation/rollback eligibility, physical-index preservation, unchanged public
search, full provenance preservation, cross-tenant RLS, direct SQL guards, immutable
evidence, timestamp precision equivalence for serving-fence digests, and real process
crashes before effects, after effects but before commit,
and after commit. Migration qualification covers a fresh database, empty downgrade
to `0036`, re-upgrade to `0037`, and evidence-preserving downgrade refusal.

Final qualification: **31 retirement-focused tests passed**, **26 projection and
search-serving regressions passed**, and the full repository suite completed with
**544 passed, 0 failed, 2 existing deprecation warnings, exit code 0**. Ruff format,
Ruff lint, strict mypy, and `git diff --check` passed. Task 15 has not been implemented.
