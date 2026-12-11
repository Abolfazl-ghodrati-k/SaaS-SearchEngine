# P4 Step 3: vector indexing and filtered ANN

Implemented: 2026-12-10, schema **0106**. A separate worker publishes
[Step 2 embeddings](ASYNCHRONOUS_EMBEDDINGS.md) to private vector indexes on the
existing OpenSearch cluster. An internal ANN candidate generator compiles bounded
filtered requests. Public search, billing, cursors, facets and lexical index
contracts are unchanged. Query embedding inference, fusion and final serving
integration remain subsequent work.

## Settings and operation

`SEARCH_HYBRID_VECTOR_ENABLED=false` is the new default-off switch for publication
and internal ANN calls. It requires `SEARCH_HYBRID_ENABLED=true`. Publication also
requires an enabled generation binding from Step 2. Disabled workers exit before
creating database or engine clients. The embedding worker's independent switch
can be off when publishing already-computed vectors.

| Setting | Default | Bounds / meaning |
|---|---|---|
| `SEARCH_HYBRID_VECTOR_ENABLED` | `false` | Private vector publisher and candidate generator |
| `SEARCH_HYBRID_ANN_CANDIDATES` | `150` | 1–1000 provisional candidates |
| `SEARCH_HYBRID_ANN_TIMEOUT_MS` | `200` | 1–5000 ms engine search timeout |
| `SEARCH_HYBRID_VECTOR_RESPONSE_BYTES` | `1048576` | 1024–8388608 bytes per ANN response |

The engine timeout does not replace the existing HTTP transport timeout or a
future shared serving deadline. Publication reuses the bounded worker batch and
idle-poll settings, with sequential engine writes per process.

Apply migration `0106` before running this source. Bind/resume a manifest using
Step 2, with a **managed compiled generation**. A legacy generation without
compiled provenance is rejected rather than assigned a fabricated filter contract.
With the master flag, trusted worker database URL, encoder URL declaration and
existing OpenSearch credentials configured:

```bash
SEARCH_HYBRID_VECTOR_ENABLED=true PYTHONPATH=src .venv/bin/python \
  -m search_platform.hybrid.vector_worker --tenant TENANT \
  --generation GENERATION_UUID
```

`--once` handles at most one bounded batch; it does not drain a catalog. The
optional `compose.hybrid.yaml` overlay adds a `hybrid-vector-worker` service under
the `hybrid` profile. Supply `HYBRID_TENANT_ID`, `HYBRID_GENERATION_ID`, both
master/vector switches and the private endpoint/credentials, then run:

```bash
docker compose -f compose.yaml -f compose.hybrid.yaml --profile hybrid \
  up -d hybrid-vector-worker
```

The overlay follows the local demo stack's TLS setting; production certificate
settings require an explicit deployment configuration. No inference service is
started. Environment changes require restarting workers. The generation's
existing `pause` command blocks new progress without restarting the process.
In-flight external work can finish, but stale progress cannot be committed.

`python -m search_platform.hybrid.jobs status ...` now reports the latest 16
registered vector resources, UUIDs, whether each identity matches the current
fence, and indexed/quarantined target counts. These are operational counts, not
current-vector coverage or readiness certificates.

## Resource and publication contract

Each index copies the generation's verified compiled mapping, including nested
offers and typed attributes, then adds a Lucene HNSW cosine vector field and
private identity/hash fields. Lexical mappings remain immutable. Initial graph
parameters are `m=16`, `ef_construction=128`; dimensions come from the manifest.
See the [OpenSearch method contract](https://docs.opensearch.org/latest/field-types/supported-field-types/knn-methods-engines/).
These settings are implementation inputs, not measured relevance/capacity results.

The concrete name and metadata bind tenant, generation UUID, lifecycle
version/epoch, control epoch, model space and compiled semantic digest. Changing
a lifecycle/control fence selects a new resource and requires backfill. Physical
UUIDs are pinned once in `platform.hybrid_vector_index`. Mapping, analyzers,
vector method/dimensions, aliases, metadata and UUID are checked before use.
Missing pinned resources are not silently recreated; conflicting resources are
not adopted. Lost creation acknowledgement requires exact read-back proof.

`platform.hybrid_vector_progress` stores publication outcomes. Both tables have
forced tenant RLS. Schema 0106 reserved access for the worker role. The
[Step 5 serving migration](PUBLIC_HYBRID_SEARCH.md) adds scoped reads of vector
index identity while keeping publication progress worker-only. Resource provenance and an
already-pinned UUID are immutable. Empty migration round trips are supported;
downgrade refuses to erase registered resource ownership.

Publication uses current materializations and compatible completed embeddings.
External document versions are `2 * projection_revision + ready`, where `ready`
is 1 when a vector is included. This permits a placeholder to become vector-ready
at the same revision, while a newer projection supersedes both forms. Revisions
above `(2^63 - 2) // 2` are explicitly outside this encoding. Older writes cannot
replace newer documents. Duplicate/ambiguous writes require the exact document
hash on read-back.

Active items awaiting new embeddings receive placeholders without vectors.
Tombstoned/unpublished items also have no vector. Full document replacement
removes the previous vector; versioned tombstone documents preserve ordering
instead of relying on expiring engine delete-version history. Vector arrays are
excluded from stored `_source` and every ANN response projection.

SQL transactions finish before HTTP work. Durable progress follows write/read-back,
complete refresh acknowledgement and another current materialization/generation
check. Process-loss retries are idempotent. Invalid materializations quarantine
only their current target; a newer revision can be published later. Transient
engine errors are retried; terminal ownership failures stop the worker.

Old resources and their ownership records are retained. Automatic vector-index
garbage collection and coordinated source/generation physical cleanup remain
future work. Foreign references intentionally prevent silently removing ownership
history. Measure storage and lifecycle-induced backfill before broad deployment.

## Internal ANN boundary

`search_platform.hybrid.ann.candidates` requires a current `VectorTarget`, pinned
UUID, compatible normalized query vector, model space ID, trusted source allowlist
and timezone-aware filter time. It returns immutable provisional identities,
revision/hash evidence and raw scores. It provides no totals, facets, pagination,
grouping or selected offers. Unsupported response semantics are rejected;
protected-identifier requests skip the semantic branch entirely.

Hard constraints come from the existing typed profile compiler. Tenant, active
lifecycle, searchable state, source scope and vector presence are mandatory.
Nested predicates stay together, including price/currency/scale, stock and
freshness. Currency/scale alone also require a correlated eligible offer.
Attribute/category constraints retain their compiled meaning. All `now`
predicates use one frozen timestamp.

Constraints sit inside the `knn` filter; no unfiltered global neighbor list or
post-filter is used. See [efficient filtering](https://docs.opensearch.org/latest/vector-search/filter-search-knn/efficient-knn-filtering/)
and [nested filter semantics](https://docs.opensearch.org/latest/vector-search/specialized-operations/nested-search-knn/).
Partial shards, timed-out responses, excess/duplicate hits, foreign source/tenant
or index identities, malformed scores/revisions and unexpected response fields
fail explicitly. Scores are engine evidence, not relevance probabilities.

This is private infrastructure, not an authenticated public endpoint. Its caller
must derive target/source scope from trusted authenticated authority and revalidate
generation, source ownership, item revisions, dependencies and offer eligibility
before serving candidates. Historical documents can remain until reconciliation;
engine filtering alone does not establish current canonical visibility. Step 4
must connect these proofs, query encoding, fusion and lexical fallback with the
existing paid/cursor lifecycle and a shared absolute deadline.

## Verification

Selected tests use the actual PostgreSQL registry → compilation → planning →
generation construction metadata path, plus resource RLS/immutability, publication
progress, pause fences, target quarantine, update races and retry after refresh
failure. Synthetic engine protocol checks cover mapping/UUID drift, external
version ordering, ambiguous writes, request constraints and strict responses.
They do not qualify actual ANN, model quality or throughput.

Run the optional real-engine test against an isolated instance of the deployment
OpenSearch version, with private URL and credentials in the environment:

```bash
HYBRID_TEST_ADMIN_URL=... HYBRID_TEST_OPENSEARCH_URL=... \
PYTHONPATH=src .venv/bin/pytest -q tests/test_hybrid_vectors.py
```

`HYBRID_TEST_OPENSEARCH_PASSWORD` and `HYBRID_TEST_OPENSEARCH_VERIFY_CERTS` configure
that isolated engine. The test owns a fresh unique index and removes only that
verified resource. It tests a real same-offer counterexample, filtered ANN,
vector removal and stale-write protection. Without the URL it is explicitly
skipped. Independent Antigravity QA and deployment-version checks subsequently
passed as recorded below. Representative encoder relevance, freshness, coverage,
capacity and public serving qualification remain pending.

Verification on 2026-12-10: **41 Step 3 tests passed**, including **6 cases on
isolated PostgreSQL 16.16**; the actual OpenSearch ANN case was skipped. The
combined hybrid, evaluation, routing-settings, text-matching, identifier and
normalization selection passed **328 tests**, with **34 skips** (33 existing
dependency cases plus the new engine case). Fresh schema installation, empty
round-trip and populated downgrade protection passed. Strict MyPy passed all
246 source files; changed-file Ruff lint/format, Compose configuration and
`git diff --check` passed. No existing environment was migrated or enabled.
Docker was unavailable and the artifact host connection timed out, so no native
OpenSearch execution or deployment-version qualification is claimed. The temporary
PostgreSQL server was stopped and all scratch databases were removed.

## Independent deployment-version QA — 2026-12-10

[Antigravity's report and the follow-up](QA_FOLLOWUP.md) record **42/42 passed,
0 skipped** on PostgreSQL **17.9** and OpenSearch **3.8.0** (Lucene **10.5.0**),
including the real filtered-ANN same-offer/vector-clearance test. Fresh and empty
round-trip migrations, populated downgrade refusal, RLS/grants and an isolated
CLI → multilingual-e5-small → vector publication → filtered ANN → tombstone →
pause flow passed. These checks cover Steps 1–3, not the later query SDK.

The broader dependency run had **473 passed, 1 optional app skip and 1 session
teardown error** from scanning host processes outside the intended isolated
runner. SQL/index audits found no leaked resources; the run is not recorded as
a clean full-suite pass. Step 2 separately exposed a test subprocess credential
defect, corrected in the follow-up. All switches remain default off.
