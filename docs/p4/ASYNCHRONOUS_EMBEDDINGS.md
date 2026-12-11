# P4 Step 2: generation-bound asynchronous product embeddings

Implemented: 2026-12-10. This extends the [embedding evaluation foundation](HYBRID_FOUNDATION.md)
with durable product backfill and update processing on schema **0105**. Embeddings
are stored in PostgreSQL as derived artifacts. This step does not modify lexical
index mappings or documents, activate generations, change public search, or add
query-time ANN/fusion. Real model/CPU qualification remains pending.

## Switches and model binding

All three controls must permit new work:

1. `SEARCH_HYBRID_ENABLED=true`, with a configured trusted embedding endpoint.
2. `SEARCH_HYBRID_WORKER_ENABLED=true` (default `false`).
3. An enabled binding for the worker's exact tenant and generation.

The worker exits without a database connection or HTTP client when either
deployment switch is off. Configure the standard application database and auth
settings even for this CLI. Deployment settings are read at startup; changing
environment variables requires restarting workers. The generation's pause/resume
switch is durable and takes effect on new claims and completion checks without a
worker restart. Already-started inference may finish upstream, but a paused or
superseded attempt cannot publish its result.

| Worker environment setting | Default | Bounds |
|---|---|---|
| `SEARCH_HYBRID_WORKER_ENABLED` | `false` | Requires the master switch |
| `SEARCH_HYBRID_WORKER_BATCH_SIZE` | `32` | 1–64 materializations reconciled per iteration |
| `SEARCH_HYBRID_WORKER_LEASE_SECONDS` | `60` | 1–300 seconds |
| `SEARCH_HYBRID_WORKER_RETRY_LIMIT` | `5` | 1–20 attempts |
| `SEARCH_HYBRID_WORKER_POLL_SECONDS` | `1` | 0.1–30 seconds when idle |

The existing endpoint, timeout and response-byte settings also apply. Each worker
process encodes at most one product at a time; the reconciliation batch does not
increase inference concurrency. Use a lease comfortably above normal encoder
latency. A slow or crashed encoder can lose its lease; the stale result is rejected.
HTTP timeouts remain operation timeouts, rather than a whole-workflow deadline.

Apply migration `0105` before running this source. With a trusted worker database
URL in `DATABASE_URL`, bind a manifest using the Step 1 manifest shape and
`"recipe_version": "materialized-text-1"`:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.hybrid.jobs bind \
  --tenant TENANT --generation GENERATION_UUID --manifest /private/model.json

PYTHONPATH=src .venv/bin/python -m search_platform.hybrid.jobs resume \
  --tenant TENANT --generation GENERATION_UUID

PYTHONPATH=src .venv/bin/python -m search_platform.hybrid.jobs status \
  --tenant TENANT --generation GENERATION_UUID
```

Bindings default to paused. `bind --enable` can enable a new binding explicitly.
An identical bind retry preserves the current switch. A different manifest for an
already-bound generation returns `EMBEDDING_MANIFEST_CONFLICT`: a model, tokenizer,
export, prefix, dimension or recipe change requires a new generation. The original
offline `catalog-text-1` recipe remains unchanged and is rejected for live product
jobs; the offline capture command likewise rejects the materialized recipe.

Start the worker with explicit tenant/generation scope:

```bash
SEARCH_HYBRID_ENABLED=true SEARCH_HYBRID_WORKER_ENABLED=true \
SEARCH_HYBRID_EMBEDDING_URL=http://localhost:8080/v1/embeddings \
PYTHONPATH=src .venv/bin/python -m search_platform.hybrid.worker \
  --tenant TENANT --generation GENERATION_UUID
```

Add `--once` to reconcile one bounded batch and process at most one job. This is
not a drain operation. The continuous worker repeats immediately while it has
work, then sleeps for the configured idle interval. It stops on SIGTERM/SIGINT.

An optional Compose service is available without changing ordinary worker
startup. Set `HYBRID_TENANT_ID` and `HYBRID_GENERATION_ID`, both enable switches and
the endpoint in the environment or private `.env`, then run:

```bash
docker compose -f compose.yaml -f compose.hybrid.yaml --profile hybrid \
  up -d hybrid-worker
```

The profile is opt-in. Its worker uses the existing restricted worker role, has
0.5 CPU / 256 MiB limits and starts no inference service. Those limits have not
been capacity-qualified. The external encoder needs its own CPU, concurrency and
memory limits. No OpenSearch service is required by this worker.

Pause the generation immediately through the operator CLI:

```bash
PYTHONPATH=src .venv/bin/python -m search_platform.hybrid.jobs pause \
  --tenant TENANT --generation GENERATION_UUID
```

The CLI uses trusted worker credentials; application roles receive no read or
write grants for these tables. There is no public setting endpoint in this step.

## Durable work and failure handling

`platform.hybrid_generation` holds the immutable manifest and space fingerprint,
plus a mutable enable switch and monotonically increasing control epoch. It is
linked to the exact tenant, placement bucket and existing generation. Binding does
not change the generation's state, version, epoch or compiled lexical contract.

`platform.hybrid_embedding_work` holds at most one current target per generation
and product. Bounded reconciliation compares current materializations with those
targets, rather than using a timestamp watermark that could miss a late commit.
It captures the item's incarnation and projection revision, generation lifecycle
version and epoch, and binding control epoch. Building and active generations are
eligible; retained, retired and abandoned generations do no new work.

Claims use transaction-local tenant scope, row locking and expiring unique lease
tokens. All SQL transactions finish before encoder HTTP work begins. Completion
rechecks the current materialization, exact generation version/epoch, enable
state, control epoch and unexpired lease. A newer revision, delete/recreate,
pause/resume, retention/reactivation, retirement or expired/replaced lease rejects
the old result. A subsequent reconciliation schedules the latest target.

`platform.hybrid_embedding_cache` stores immutable, L2-normalized finite vectors,
keyed by tenant, source, model-space fingerprint and exact prefixed content hash.
Unchanged text can reuse a vector across commercial updates, item incarnations
and generations that share the same model space. Revision and incarnation fences
still apply to the job that publishes that cached vector. Both Python and the
database check vector shape and normalization. A model change cannot reuse a
different model space's cache.

Recipe `materialized-text-1` verifies the canonical materialization hash and
identity. It includes title, available brand/model names, sorted identifiers,
allowlisted categorical labels/text attributes and bounded description. Category
labels are not present in the current materialization and are not fabricated.
Offer prices, inventory, seller state and behavioral scores are excluded. Content
is NFC/trimmed and capped at 4096 characters before the model prefix. Tokenization,
pooling and deployed artifact identity remain the encoder operator's declarations
described in Step 1. Tombstoned/unpublished items lose the current result reference
and become `skipped`, without an inference request; invalid materializations become
`quarantined`.

Encoder failures persist as `retry_wait` with a redacted error code and exponential
delay, capped at 300 seconds. Expired claims are reclaimable with a new token.
Exhausting the retry limit quarantines the target, including repeated worker
crashes. Updated content schedules a fresh target. Pause then resume deliberately
reschedules the generation, so cached successes are reused and quarantined targets
can be retried after fixing the encoder. An identical resume is a no-op.

Status reports per-state job counts, not a current-vector coverage or readiness
certificate. A completed target can become historical before the next bounded
reconciliation. Canonical accepted-state eligibility and source authority still
need to be checked by future retrieval; a derived vector never grants visibility.

## Storage, permissions and verification

All three tables have forced tenant RLS. Work and bindings use composite generation
and materialization references; completed work references an existing cached
vector. Application roles have no grants. Worker privileges permit queue/control
updates but no manifest/cache updates. Database triggers also reject changing a
manifest or cached vector. Downgrade refuses to erase durable bindings or vectors;
an empty `0105 → 0104 → 0105` round trip is supported.

Deletion of a generation cascades to its binding/work; source deletion removes
that source's work and cached vectors. Unreferenced cached content is otherwise
retained for reuse. General age/quota eviction, representative large-catalog
reconciliation cost and embedding storage sizing remain to be qualified before
broad deployment. No performance or retention SLA is claimed.

Tests cover real PostgreSQL migration, worker-role privileges/RLS, bounded and
concurrent claims, cache reuse, source updates during inference, lifecycle and
control races, lease reclamation, retry exhaustion, invalid cache vectors,
immutable records, and recovery through a separate CLI process. Encoder HTTP is
synthetic; no pretrained model quality or CPU throughput is inferred from it.

Verification on 2026-12-10: **32 new Step 2 tests passed**, including **30 cases
against isolated PostgreSQL 16.16**. The combined Step 1/2, relevance evaluation,
routing settings, text matching, protected identifier and normalization selection
passed **287 tests**, with **33 existing dependency-backed cases skipped**. Fresh
installation through 0105, empty downgrade/reupgrade, populated downgrade refusal,
and a separate CLI recovery check passed. A separate planned PostgreSQL restart
preserved the synthetic binding, completed target and cached vector. Scratch
databases were removed and the temporary server was stopped. Docker was
unavailable, so no containers were started or changed. Qualification against the
deployment's PostgreSQL 17 image was subsequently checked by independent QA;
see the follow-up below.

Strict MyPy passed all **241 source files**. Changed-file Ruff lint/format,
`git diff --check`, and Compose configuration validation with the optional hybrid
profile passed. The full dependency suite, real encoder, OpenSearch ANN and
representative capacity tests were not run. No existing environment was migrated.

Next: design generation-compatible vector indexing and filtered ANN retrieval,
then query embedding, bounded lexical/vector fusion and lexical fallback. Public
search and billing/cursor behavior remain on the existing path until that work
is implemented and qualified.

[Step 3: vector indexing and filtered ANN](VECTOR_RETRIEVAL.md) now adds private
vector resources, publication progress and a separate default-off vector switch
on schema 0106. Step 2 operations retain their scope; registered vector resources
also require coordinated cleanup before their generation ownership can be removed.

## Independent QA follow-up — 2026-12-10

[Antigravity's report and the follow-up](QA_FOLLOWUP.md) record **31 passed,
1 failed** on PostgreSQL **17.9**. The failing separate-process test changed the
database username to `search_worker` while retaining the admin password. The
fixture now honors a configured `WORKER_DB_PASSWORD` (migrations retain existing
cluster roles), and the subprocess receives that password and an explicit test
signing key. The independent PostgreSQL 17.9 SCRAM rerun passed **32/32**,
including the CLI test with a freshly provisioned worker. The targeted CLI
test also passed with a pre-existing worker role and a password containing
URL-special characters.
