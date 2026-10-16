# Synthetic three-customer API pilot

> Qualification is paused as of 2026-10-16. Previous pilot containers and unused images were removed; data volumes remain. The commands and sizing below are retained for reference, not an active campaign. See [project status](../STATUS.md).

This is an isolated, single-host functional/security/capacity qualification. It does
not satisfy the outstanding real-customer/regional P1 gate; P1 remains 23/24.
No inherited implementation, migration, fixture or development database is replaced.

## Run

From the repository root, Docker with Compose and host Python 3 are sufficient:

```sh
python3 qualification/pilot/run.py all --run-id my-pilot --suffix final
python3 qualification/pilot/run.py load --run-id my-pilot --stage open-loop
```

The first command builds the current working tree, migrates a separate project,
provisions three sources with the existing operator tool, submits 1,500 products
and all rich dependencies over HTTP, completes six immutable generation lifecycles,
asserts ranking changes, tests RLS/concurrent mutations/rollback, and runs eight
bounded 60-second load stages plus five separate 50-search-operation/s profiles,
then executes fault/recovery probes and live regression checks. The second command
repeats the lexical, filtered, faceted, identifier sort and cursor capacity profiles.
Short campaign results do not establish long soak or regional capacity.

Focused commands are `up`, `journey`, `correctness`, `concurrency`, `freshness`, `load`,
`metrics`, `recovery`, and `regression`.
Repeat with the **same run ID** after an interruption. Completed journeys and
correctness evidence are retained. Ingestion uses immutable event identities and
retries identical payloads. Never edit a generated catalog midway through a run.
For a new fixture, use a new run ID. Only one pilot should bind port 18009 at a time.

```sh
python3 qualification/pilot/run.py down --run-id my-pilot
# Explicitly destroys only the project's owned disposable volumes:
python3 qualification/pilot/run.py cleanup --run-id my-pilot
```

Secrets are generated in `~/.cache/search-platform-pilot/<run-id>/pilot.env` (0600,
directory 0700), outside the repository. Reports never store bearer tokens.
Evidence is retained under `docs/p1/pilot-evidence/<run-id>/`. JWT claims contain
non-secret tenant/source/principal identities, issuer/audience and expiration.
Driver credentials are operator privileges for provisioning and read-only metrics;
customer actions always go through the API with independently issued source JWTs.
The driver is never exposed as an HTTP gateway or token service.

## Actual capability inventory

| Customer action | Actual contract | Classification |
|---|---|---|
| Tenant/source registration | `search_platform.infrastructure.local_provision.provision` | Operator-assisted; no public registration |
| Credentials and token issuance | `local_provision.issue_token`; HS256, issuer/audience, principal/version, 900-second maximum | Operator-assisted; no public password login |
| Source admission/ordering | `infrastructure.source_policy`; shared budgets via `infrastructure.search_policy` | Operator-only |
| Item ingestion, replace/patch/visibility/delete/recreate | `POST /v1/canonical/mutations` | Supported, source-authorized CAS/native ordering |
| Typed dependencies/offer/inventory | `POST /v1/catalog/mutations`, `GET /v1/catalog/{kind}/{id}` | Supported; typed references carry incarnations |
| Canonical truth and scope | `GET /v1/canonical/entities/item/{id}`, `/v1/canonical/owned-item-scope` | Supported, authorized source recovery |
| Publication | `POST /v1/publications` | Supported bounded atomic item scope |
| Progress | `GET /v1/receipts/{receipt_id}` | Supported durable projection/index visibility |
| Field definitions/weights | `POST /v1/lexical-registries/{id}/revisions` | Supported immutable revisions; weights `(0,10]` |
| Compile | `POST .../revisions/{revision}/compilations` | Supported compiler 1.1 |
| Activation intent/serving analysis/plan | `POST .../activation-intents`; `/serving-compatibility-analyses`; `/generation-plans` | Supported immutable fenced provenance |
| Current baseline | `POST /v1/serving-baselines` with observed generation/version/epoch | Supported, fenced |
| Generation construction | `POST .../generation-plans/{plan}/generation` with `{}` | Supported |
| Preparation/rebuild/catch-up/validation/activation | POST/GET constructed path plus `/compiled-index`, `/rebuild`, `/catch-up`, `/validation`, `/activation` | Supported asynchronous durable lifecycle; workers do the work |
| Weighted query/filter/facet/sort/cursor | `POST /v1/search` | Supported compiled generation-bound contract; complete candidates bounded at 1,000 |
| End a cursor snapshot | `POST /v1/search/cursors/release` | Added owner-fenced release; 204 closed, 404 foreign/already closed; replay remains valid until explicit release or expiry |
| Fixed title-only query | `GET /v1/search?q=...` | Supported; changing rich weights requires POST search |
| Rollback | `POST /v1/generation-rollbacks`; GET returned identity | Supported retained-generation recovery |
| Reconciliation | Background `reconciler`; public reconciliation endpoints in captured OpenAPI | Supported, durable |
| Readiness/liveness | `/health/ready`, `/health/live` | Supported; readiness checks database/schema |
| Synonyms/semantic retrieval/transliteration | No demonstrated customer contract in this campaign | Not qualified |

The complete OpenAPI inventory is retained with the run. This campaign adds a public
cursor release operation and migration 0062 with exact tenant/source/principal/credential
and transaction-local token fencing. Migration 0063 adds a partial index for runnable catalog fanout; completed rows no longer dominate an idle claim. It keeps forced RLS and existing grants, and does
not edit historical migrations or replace authentication. It also adds an optional
bounded projection batch setting; the default remains one, and this pilot uses eight.
Control-plane configuration is authorized to registered tenant source principals under
the existing contract. The local all-role API is loopback-only; deployments needing
separate privileged ingress can use the existing `API_ROLE` boundary. This campaign
does not claim a new per-user administrative role model.

## Acceptance and workload

`qualification/pilot/targets.json` is copied before qualification. Existing product
search gates remain **p95 <400 ms, p99 <800 ms**. Closed-loop target: three tenants,
15 virtual users, one second think time, at least 99% expected successes, zero
semantic/isolation failures, unexplained crashes or OOM. Existing 50-QPS per-operation
qualification remains an independent gate requiring zero errors and 5% maximum
generator tolerance. Failing results are retained; increasing users is not a promise
that that stage will pass. Per-tenant noisy-neighbor measurements remain separate.

Stages: baseline 1/1 tenant/user, light 1/5, moderate 2/10, target 3/15, elevated
3/30, stress 3/50, mixed 3/15 with one-second writer think time (achieved write rate measured separately), and noisy 3/30 with
85/10/5 tenant selection. Each stage lasts 60 seconds plus drain and a five-second
cooldown. Seeds, samples, status counts, actual throughput, percentile latency,
foreign denial counts and correctness failures are stored independently. A sampled
exact sentinel and source facet verify ownership. Every result verifies item/title,
generation and compiled digest against the authorized manifest. Identical IDs/titles
alone cannot establish ownership; incarnation/RLS tests and generation provenance
provide independent evidence for deliberate exact collisions.

## Regression and fault checks

`qualification/pilot/test_live.py` contains real HTTP regression checks; run it in
the owned pilot-driver container after `correctness`. It tests three serving
profiles, Persian/Arabic normalization, colliding canonical ownership, mutation
results and deletion visibility. `recovery.py` supplies bounded HTTP probes and
before/after canonical/configuration inventories for host-controlled worker/API,
OpenSearch and PostgreSQL faults in this disposable project only. Do not use these
faults against any existing development/customer stack.

The ordinary full gate remains:

```sh
docker compose --env-file .env.example --profile test run --rm tests
```

Whole-repository Ruff checks and the existing strict `mypy` invocation are separate
checks; a successful full suite is not a substitute for any pilot decision.

Load queries rotate through each tenant's five catalog categories, model IDs, ranking
probes and explicit misses. Filters exercise in-stock offers and minimum price. Each
scheduled search operation measures one page plus explicit cursor release when needed;
release calls are recorded separately and their latency is included conservatively.
Pagination uses twelve independent cursor streams per tenant, one page per arrival,
with complete-traversal and duplicate checks. No quota or timeout is raised.
Mixed load alternates real titles on PRD-NEW using canonical CAS; other tenants continue
searching. Source JWTs refresh between stages. The runner automatically searches through
V1/V2 transitions and retains failed attempts with distinct names.

The v2 offer contract also requires `commercial_verified_until` for offer-scoped
filters. New fixtures supply it alongside inventory freshness and offer validity.
`freshness` proves exact nonempty stock/price membership by complete cursor traversal.
The executed legacy fixture was repaired with explicit public CAS mutations after
ranking comparisons; its earlier empty offer-filter results remain unqualified.
Metadata update examples now preserve existing catalog fields.


For an isolated capacity profile, use:

```sh
python3 qualification/pilot/run.py load --run-id my-pilot --stage open-loop --operation pagination --suffix isolated
```

Retain an identical query shape across cursor pages. The executed first pagination
campaign accidentally mixed source facets across pages; its 400 mismatch responses
are harness errors, and that cohort is excluded from final acceptance. The corrected
pagination profile is rerun independently. Overload can also leave accepted cursor
sessions until their existing 120-second expiry when response/cleanup is lost;
back-to-back operation profiles must report this carryover rather than infer clean
backend throughput. Request error codes, generator scheduling lateness, internal
queue time and explicit cleanup failures remain separate from semantic violations.

The reusable runner exits **2** when completed performance profiles fail acceptance,
while `all` still performs recovery/live checks before returning that decision.
Critical semantic or unexpected harness failures exit **1**. Earlier observation-only
commands returned zero after recording `passed: false`; their exit statuses are not
retroactively changed and are not qualification passes.
