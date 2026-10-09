# P1.1 Task 1: authenticated item acceptance

This records Task 1. [Task 2](DURABLE_PROJECTION.md) now consumes outbox work and reports durable projection progress; indexing remains pending. The test service now uses isolated PostgreSQL, while the restart probe exercises the live API/worker.

Implements the bounded first write path in frozen Task 13 and Task 15. New items start unpublished. Acceptance means PostgreSQL committed canonical state, receipt, journal, outbox and the ownership scope mutation revision. Projection/indexing remain pending. There are no OpenSearch writes or projection handlers.

## Run and make a request

Existing bootstrap users: add `AUTH_SIGNING_KEY` from `.env.example` to `.env` if missing (the implementation workspace has already been updated). This is a local issuer key, not a customer credential. New clones copy `.env.example` as before.

```powershell
docker compose up --build -d --wait

# Privileged local provisioning; the command prints a 15-minute bearer credential.
$token = (docker compose run --rm migrate python -m search_platform.infrastructure.local_provision demo catalog).Trim()
$body = Get-Content docs/p1/item-create.example.json -Raw
$accepted = Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/canonical/mutations -ContentType application/json -Headers @{ Authorization = "Bearer $token" } -Body $body
$accepted
Invoke-RestMethod -Uri ("http://localhost:8000" + $accepted.progress_url) -Headers @{ Authorization = "Bearer $token" }
```

Repeat the same POST to receive the same receipt/result with `duplicate=true`. Change the title while retaining `event_id` to receive `409 IDEMPOTENCY_CONFLICT`. A new event trying to create an existing item receives `409 REVISION_CONFLICT`.

The provisioning CLI is local operator tooling using the migration/admin role; there is no public minting endpoint. It creates a tenant in local bucket zero and a source principal; the first source owns the whole item lifecycle/metadata scope. Reruns preserve existing registrations, revocation state and authority. Issuing a token for a second source does not confer item ownership. Only operators with database privileges can change ownership/fences. Runtime credentials cannot provision or modify registrations.

## Supported wire contract

`POST /v1/canonical/mutations` uses the frozen common envelope. This slice accepts only schema `1.0`, entity `item`, operation `create`, domain `metadata`, ordering `platform_cas`, and initial `payload.title`. Unknown fields and unsupported operations/modes reject explicitly. It does not flatten offers/inventory or require groups; those fields/entities are not exposed in this slice.

- `event_id` is the sole operation identity, unique within tenant/source. An optional `Idempotency-Key` must equal it; independent alias keys are not supported.
- Tenant/source come from verified bearer claims. Required payload `source_id` must match; optional `tenant_id` is only a checked echo and cannot select tenancy. Tenant headers are ignored.
- Create requires expected head and domain revisions zero and no retained item identity. The server allocates an incarnation and head/domain revisions 1. Future lifecycle operations must preserve revision floors; no recreate/delete/update route is enabled here.
- Scope is resolved from the registered whole-item ownership row, not a client selector. Lifecycle permission and metadata ownership are both required. Authority generation and scope epoch must match for new acceptance.
- The maximum streamed body is 16 KiB; opaque IDs are case-sensitive exact strings of 1–128 characters without ASCII control characters. Title is 1–1024 characters without NUL, normalized to Unicode NFC. Observed time must be timezone-aware and is normalized to UTC.
- Hashing uses UTF-8, sorted compact JSON after schema normalization, with all semantic fields included. The validated tenant echo, trace and HTTP correlation are excluded. `observed_at` remains semantic audit evidence. This is a versioned normalization rule, not a claim of universal JSON canonicalization.
- `202` means committed acceptance. Exact retry returns `200`, original receipt/hash/result/time/request ID and `duplicate=true`. Deduplication precedes re-evaluation of current revision, authority-generation and scope-epoch fences; current credential and basic ownership authorization still apply.
- `GET /v1/receipts/{receipt_id}` checks current credential registration and tenant/source RLS. Unauthorized and nonexistent receipts both return `404`. Progress is pending; no search visibility is claimed.

Errors use Task 13's bounded `request_id` + `error` envelope: 400 invalid/schema request, 401 authentication, 403 authorization, 409 idempotency/revision/scope conflict, 413 body limit, 503 durability failure and 500 unexpected failure. Retryable failures advise identical-event/body retry and return `Retry-After`. SQL, token bodies and rejected payload contents are not returned. Receipt identities, accepted journal evidence, reads and rejection codes are auditable through immutable database records and application logs.

Live schemas and security definitions are available at `/docs` and `/openapi.json`; a generated snapshot is in `item-acceptance.openapi.json`.

## Authentication and database isolation

PyJWT verifies a fixed HS256 algorithm, trusted issuer, API audience, signature, required subject/tenant/source/version claims, issued/not-before times, expiry and a maximum 15-minute lifetime. This is a **local trusted workload credential issuer**, not a new OAuth authorization server or production identity-provider selection. The shared signing key remains environment configuration; use the approved workload identity/OAuth provider and protected key distribution before nonlocal exposure.

Every acceptance/read transaction rechecks source active state, registered principal and credential version in PostgreSQL. Increment `credential_version` or set `active=false` with privileged SQL to reject subsequent requests. Already-authorized in-flight transactions may finish; no claim of instantaneous cancellation is made. No token or authorization cache is authoritative.

The runtime role remains non-superuser/NOBYPASSRLS. Transaction-local tenant/source settings derive from verified claims. Source registrations, ownership, canonical items, receipts, journal and outbox have forced RLS. Runtime cannot update/delete canonical state or immutable evidence in this create-only slice. It can increment only the scope mutation revision. Partition children have forced RLS and no direct runtime grants. This preserves the P1.0 security boundary; migrations and test fixture provisioning alone use admin credentials.

## Migration 0002 review

| Relation | Purpose and constraints |
|---|---|
| `source_registration` | Tenant/source principal, active/revocation version and registered CAS mode; tenant FK |
| `ownership_scope` | One whole-item metadata/lifecycle authority per tenant, generation/epoch fences, serialized mutation revision |
| `canonical_item` | Tenant-owned identity, source owner, incarnation, head/domain revisions, unpublished lifecycle, metadata, scope/fences and acceptance time |
| `mutation_receipt` | Unique tenant/source/event identity, immutable receipt ID, hash, actor, original request correlation, resulting incarnation/revisions and acceptance time |
| `mutation_journal` | Normalized request/hash, receipt reference, actor/correlation and accepted time; append-only runtime access |
| `outbox` | Unique intent per receipt, item/incarnation, target canonical head revision, placement epoch and pending state; no claim/ack API |

The four high-volume relations are hash-partitioned by persisted placement bucket into four local partitions. Composite tenant/bucket foreign keys pin rows to the tenant's one mapping; every primary/unique identity includes tenant and partition key. Receipt-to-state and journal/outbox-to-receipt foreign keys prevent orphan references. Journal hash children are range-partitioned by acceptance time with a local default partition; scheduled time partitions, archiving and retention are deferred, not simulated. A partial pending-work index prepares future polling. Four partitions and bucket zero provisioning are local choices, not production sizing results.

The service locks the ownership scope, checks the receipt, validates guards, inserts state/receipt/journal/outbox, advances the scope revision, then exits `engine.begin()` before returning a response. The scope lock serializes this first slice's same-tenant writes; uniqueness independently protects logical identity. There is no external I/O inside the transaction. Pool/statement timeouts fail closed under contention.

## Validation and restart proof

```powershell
docker compose --profile test run --rm tests
./scripts/restart-persistence.ps1
```

The test service runs format verification, Ruff, strict mypy and pytest against actual PostgreSQL. The restart script creates a unique fixture through the running HTTP API, restarts PostgreSQL/API/worker, waits for readiness, verifies all four committed records before retrying, reads the original receipt, and proves exact retry still returns it. It removes only its own fixture after success. If interrupted, its printed tenant identifies leftover test data for manual cleanup.

Coverage includes concurrent duplicate delivery, content normalization, conflicting content, existing-item guards, wrong tenant/source, RLS read/write isolation, retained bucket mapping, immutable runtime permissions, invalid/expired/forged/revoked credentials, unsupported fields/modes, staged rollback and an actual PostgreSQL deferred-constraint failure at COMMIT. No database behavior is replaced with mocks.

## Limits and next task

This is local correctness evidence, not HA, throughput or production identity qualification. It supports initial title metadata only, a whole-item scope, and source-owned receipt reads. Rejected outcomes are logged and do not create accepted receipts/work. Detailed retention, broader domain/source ownership, native ordering and lifecycle operations remain separate slices. Two upstream TestClient deprecation warnings remain from the bootstrap dependency set.

The next smallest P1.1 task is a durable projection claim/materialization slice for this item shape: claim pending intent with a fenced lease, read coherent canonical state, persist a revisioned materialization atomically with progress, and prove retry/crash recovery. OpenSearch indexing can follow in its own task. None of that processing is enabled here.
