# P1.1 Task 3 — Generation-bound indexing

The implemented path is authenticated canonical acceptance → PostgreSQL outbox → projection worker → durable materialization and indexing intent → private indexer → OpenSearch → PostgreSQL indexed progress. PostgreSQL remains authoritative. Public search and visibility acknowledgments are not implemented.

## Run locally

Use Docker Desktop with Linux containers and Compose. No host Python or database installation is required. Allow roughly 6 GB of Docker memory for the application, development dependencies and isolated test dependencies; this is a development allowance, not production sizing. The first build requires registry/PyPI access.

```powershell
# New clone only; preserve an existing .env and its database credentials.
Copy-Item .env.example .env
docker compose up --build -d --wait
docker compose --profile test run --rm tests
```

Existing environments must add `OPENSEARCH_PASSWORD` from `.env.example` or choose a strong local password. This workspace already has a generated password. OpenSearch uses its demo TLS/security setup; certificate verification is disabled explicitly in local indexer/test containers. Production certificates and least-privilege engine credentials remain deployment work. Changing the password environment variable does not rotate credentials in an existing engine volume.

The application runs at http://localhost:8000/docs. API readiness checks PostgreSQL and the migration version, independently of OpenSearch. There is no UI. Both databases and OpenSearch are private to the Compose network. Only the API publishes a loopback port.

Python dependencies live in `pyproject.toml` and the exact resolved graph in `uv.lock`; the virtual environment is `/app/.venv` inside the image. Rebuild after code or dependency edits using the startup command. Ordinary container restarts do not copy edited host source into the image.

## Services

| Service | Responsibility |
| --- | --- |
| `postgres`, `migrate` | Canonical truth, durable workflows, versioned schema |
| `api` | Authenticated acceptance and source-authorized receipt reads |
| `worker` | Revision-fenced materialization and atomic indexing intent creation |
| `indexer` | Generation preparation, bounded backfill, leased indexing and progress |
| `opensearch` | Rebuildable title-only projection; pinned 3.8.0 image and digest |
| `generations` | Explicit operator CLI; PostgreSQL activation authority |
| `test-postgres`, `test-opensearch`, `test-migrate`, `tests` | Isolated real-service integration suite |
| `probe` | Live development outage/restart verification |

OpenSearch has a persistent named volume, a readiness probe, 512 MB JVM heap, one local node and no replicas. Automatic index creation is disabled: missing established indexes must not silently reset external revision history. The indexer tolerates an unavailable engine and preserves durable work. Its heartbeat indicates loop/database activity, not successful indexing or search visibility.

## Explicit generations

First provision a tenant/source and create an item using [the canonical acceptance guide](ITEM_ACCEPTANCE.md). Then create a generation for that tenant:

```powershell
docker compose --profile tools run --rm generations create TENANT_ID
# Copy the returned UUID as GENERATION_ID. The indexer creates and backfills it.
docker compose logs -f indexer
# After rebuild, catch-up, and validation, call the authenticated activation API.
# See GENERATION_ACTIVATION.md; a UUID Idempotency-Key header is required.
# Internal cancellation for a creating/building generation only:
docker compose --profile tools run --rm generations retire TENANT_ID --generation GENERATION_ID
```

No generation is created implicitly by acceptance. With no enrolled generation, materialization completes and indexing remains pending. Creation is durable in PostgreSQL before engine setup. Preparation is repeatable and validates the existing engine mapping identity. State follows `creating → building → active → retained → retired`; cancellation may retire a creating/building generation, while retained retirement uses the authenticated [durable retirement API](DURABLE_GENERATION_RETIREMENT.md). Active generations cannot be retired. A fresh UUID identifies each rebuild and its immutable concrete index name. Never reuse a retained/retired generation or redirect an index through an alias.

Backfill advances a durable cursor in batches of 64 materializations. A tenant-level PostgreSQL advisory transaction lock serializes generation changes with materialization completion and intent creation. New materializations enqueue work for every building/active generation in their own commit, including items behind the backfill cursor. Safe activation checks durable rebuild, catch-up, validation, canonical boundary, and fence evidence while holding the acceptance scope lock. Replacing an active generation retains the previous one in the same PostgreSQL transaction. Explicit retained retirement separately increments its epoch and cancels unfinished work in the same transaction as immutable audit evidence; it never deletes the index. The worker database role cannot activate or retire generations. See [safe activation](GENERATION_ACTIVATION.md) and [durable retirement](DURABLE_GENERATION_RETIREMENT.md).

Tenant enrollment is explicit. Multiple tenants can deliberately share one generation UUID/index; document identities incorporate tenant and item. Every PostgreSQL work/progress key includes tenant and placement bucket, and worker access is protected by forced RLS. Creation/preparation remain operator tooling; activation is an authenticated lifecycle-authoritative source endpoint.

## Documents and revisions

The strict `title-index-v1` mapping contains:

| Field | Meaning |
| --- | --- |
| `tenant_id`, `item_id` | Original identity, also checked when reading version conflicts |
| `incarnation` | Canonical incarnation |
| `canonical_revision`, `projection_revision` | Accepted head and materialization revision |
| `projection_hash`, `schema_version` | Materialization integrity and schema identity |
| `title` | Current supported content |
| `lifecycle`, `searchable` | Current create slice is unpublished and `false` |

The document ID hashes a versioned, length-prefixed UTF-8 tenant/item encoding. Original fields remain in the document for collision/identity checks. No offers, facets, ranking inputs, customer attributes or query behavior are fabricated. The title analyzer follows the frozen Persian lexical normalization contract.

Engine writes address the concrete generation index and use strict `version_type=external`, with the projection revision as the version. Duplicate/stale conflicts require a real-time read proving identity, incarnation and sufficient revision. Equal revision with different content is a conflict, not success. Acknowledging older covered work cannot lower PostgreSQL progress. See the [OpenSearch external-version API](https://docs.opensearch.org/latest/api-reference/document-apis/index-document/).

## Transaction and failure behavior

1. Claim due or expired work using `FOR UPDATE SKIP LOCKED`, a fresh lease token and an incremented attempt count.
2. Check lease/generation eligibility and convert the immutable materialization snapshot.
3. Write to OpenSearch outside the PostgreSQL transaction.
4. Recheck generation epoch, lifecycle and lease ownership; atomically record monotonic indexed coverage, complete the work and append transition evidence.

Engine success followed by PostgreSQL commit failure leaves recoverable work. A retry proves the engine's existing version and then commits progress. Expired owners cannot commit progress. A request already in flight at retirement can only affect the old concrete index; it cannot advance retired PostgreSQL progress or write into the replacement generation.

Transient failures record a bounded code and retry after an exponential delay capped at 60 seconds. Missing indexes, mapping mismatches and inconsistent version proofs are quarantined for operator investigation; creating a fresh generation rebuilds from PostgreSQL materializations. No broker or in-memory authoritative queue is used.

Receipt reads retain their tenant/source authorization and report `indexing.status` as `pending` or `indexed`, with explicit required/completed generation UUIDs. `indexed` requires every building/active generation to cover that receipt's projected revision. `visible_at` remains null. Canonical acceptance responses and their idempotency result are unchanged.

## Migrations and boundaries

- `0005`: tenant-aware generations, lifecycle audit, immutable indexing snapshots, leased work, indexed progress and attempt audit; forced RLS on parent/partition tables; materialization supports pending/indexed status.
- `0006`: narrow worker update privileges, immutable generation identity, legal version/epoch transitions, and database rejection of worker activation/retirement.

`indexing/` owns generation control, indexing transactions and the process loop. `infrastructure/opensearch.py` owns HTTP/TLS engine access. `projection/` remains responsible for materialization and atomic intent creation. `canonical_acceptance/` exposes durable receipt progress only. `search/` remains unimplemented.

## Verification and troubleshooting

```powershell
docker compose --profile test run --rm tests
./scripts/index-outage.ps1
docker compose ps -a
docker compose logs --tail 100 indexer opensearch migrate
```

The outage script temporarily stops local OpenSearch, verifies canonical acceptance during the outage, recovers pending indexing, restarts PostgreSQL/OpenSearch, and checks persisted document versions and progress. It restores the indexer and retains its uniquely named development tenant as evidence. Do not run it against a shared environment with active users.

If OpenSearch is unhealthy, inspect its logs and available Docker memory/disk. If generation activation refuses, wait for backfill/indexing and inspect durable work failures. If an established index disappeared, retire it and build a new generation; do not recreate its old identity to reset version history. `docker compose down` preserves volumes; `down --volumes` erases them.

Local demo credentials, single-node durability, full operational recovery tooling, automatic retention policy and production qualification remain limitations. Generation-bound visibility acknowledgement is documented in [P1 Task 4](SEARCH_VISIBILITY.md).

## Physical cleanup after retirement

Task 15 adds separate [durable physical index garbage collection](DURABLE_PHYSICAL_INDEX_GARBAGE_COLLECTION.md). Only explicitly retired plan-bound generations with coherent retirement, construction and activation evidence qualify. The existing indexer leases cleanup work, proves exact physical ownership and reconciles deletion across crashes. Searches pin their selected concrete index until completion; cleanup waits for those readers. Retirement itself continues to preserve the index.
