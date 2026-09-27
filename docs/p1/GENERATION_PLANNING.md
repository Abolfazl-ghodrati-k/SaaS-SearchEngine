# Serving-baseline provenance and future generation planning

The serving-baseline prerequisite is implemented at schema `0028`. Generation
Planning itself is not implemented.

```text
Registry Publication → Activation Intent
         │                    │
         ↓                    │
Deterministic Compilation     │
         └────────┬───────────┘
                  + exact Serving Baseline (or explicit bootstrap)
                  ↓
       Serving Compatibility Analysis
                  ↓
       [future] Generation Plan
                  ↓
       [future] Generation Construction
```

The future plan is immutable, tenant-scoped, semantic, baseline-bound and execution-free.
Plan identity remains separate from a constructed generation UUID.

## Three baseline states

1. **Bootstrap**: no active generation. A serving-aware analysis explicitly supplies
   `baseline_id: null`. No fake baseline row or generation is created. The analysis
   records the number of generations that have ever served.
2. **Legacy fixed runtime**: an actual serving generation executing the existing
   `title-index-v1` platform runtime. Immutable evidence records `legacy_fixed_runtime`
   and its versioned semantic contract. No registry or compilation is assigned to it.
3. **Compiled registry runtime**: the reserved closed provenance shape for future
   constructed generations. It requires the exact registry ID, revision, registry digest,
   compilation ID, compiler version, artifact version and compiled digest. A composite
   SQL foreign key binds the whole tuple. Admission currently rejects in the database
   capture guard and application: compiled generation construction/execution does not
   exist yet. The future trusted construction path must establish provenance before
   enabling this kind. Callers cannot relabel existing fixed-runtime generations.

## Fixed semantic contract

`FixedCatalogRuntime` uses schema `1.0` and semantic version `fixed_catalog_runtime/1.0`.
Its source is `indexing/document.py`, `infrastructure/opensearch.py`, `search/api.py`
and `search/service.py`, not inferred registry configuration. It describes:

- Analyzed `title` matching with default OR behavior and no boost override.
- Query NFC normalization, stripping, blank rejection and maximum length 256.
- `catalog_text_v1`: ZWNJ to space, standard tokenizer, lowercase, decimal digit,
  Arabic normalization and Persian normalization, in that order.
- Mandatory authenticated tenant, active lifecycle and searchable filters.
- No caller-selected filters, facets or sorts; score descending then item ID ascending.
- First-page-only public retrieval with limit 20; internal adapter limits 1–100.
  The public API has no cursor or pagination controls.
- Canonical active/incarnation/revision checks and exact durable visibility proof for
  every returned hit; filtering may reduce the first-page count.
- Strict `title-index-v1` field types, platform identity/revision fields, disabled
  numeric coercion, one shard, zero replicas and the named title analyzer.

The semantic digest is SHA-256 of UTF-8 canonical JSON: sorted object keys, compact
separators, non-finite values rejected. Schema/version participate; tenant, generation,
baseline, actor and timestamps do not. The database pins the full legacy JSON and digest
to frozen migration data; recovery verifies them again. Semantic changes require a new
version and migration, retaining old readers. Tests compare the contract to the actual
mapping and emitted query. A future compiled baseline reuses `compiled_semantic_digest`.

## Immutable evidence

`POST /v1/serving-baselines` accepts `baseline_id`, `generation_id`,
`generation_version`, and `generation_epoch`. The explicit generation and fences must
identify the active generation. Tenant, semantic kind/content, placement bucket and
activation time are server-derived. The existing `index-generation:<tenant>` transaction
advisory lock serializes capture with activation/retirement. Evidence stores the UUID,
placement, version, epoch and activation time. Foreign keys retain both the generation
and its exact `active` lifecycle transition. An INSERT trigger repeats the active-fence
check under that lock, including for direct SQL inserts.

Creation returns 201; exact retry returns 200 and original evidence even after it becomes
historical. Changed identity inputs produce `IDEMPOTENCY_CONFLICT`; new stale captures
produce `STALE_SERVING_BASELINE`. Optional `Idempotency-Key` must equal `baseline_id`.
`GET /v1/serving-baselines/{baseline_id}` verifies and returns exact historical evidence.
It never substitutes today's active generation or claims that old evidence is current.
Tenant RLS is forced; the application has SELECT/INSERT only. No list/update/delete API.

## Serving-aware compatibility

Registry-only compatibility keeps its existing meaning. Responses now explicitly state
`analysis_mode=registry_comparison` and `planning_eligible=false`. No historical row is
rewritten or assigned a retrospective serving observation.

The separate creation/recovery routes are:

```text
POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/serving-compatibility-analyses
GET  /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/serving-compatibility-analyses/{analysis_id}
```

Creation accepts `analysis_id`, required nullable `baseline_id`, and `compilation_id`.
It resolves the exact activation target and verifies the compilation's registry/revision,
typed artifact and digest without recompilation. Composite foreign keys retain the target
and baseline identities/digests. Audit includes principal, authenticated source, request
and time. No latest resource lookup supplies a semantic input.

| Baseline | Policy `serving-1.0` classification | Persisted reason |
|---|---|---|
| Explicit no-serving observation | `initial_configuration` | `no_serving_generation` |
| Fixed legacy runtime | `rebuild_required` | `legacy_requires_reconstruction` |

This reuses the existing classification vocabulary. Legacy-to-registry equivalence is
never inferred. Compiled-baseline comparison remains unavailable until trusted compiled
provenance and execution are introduced.

## Freshness and empty → serving → empty protection

Creation holds the tenant generation lock from resolution through insertion. Legacy
evidence must match the active generation's UUID, placement, version, epoch and activation
time. These fields form the serving-fence digest.

For bootstrap, the fence hashes an explicit bootstrap marker and the count of generations
with non-null `activated_at`. Current lifecycle rules forbid reactivating retired/retained
generations and preserve history. Thus an empty → serving → empty cycle changes the fence.
Creating/preparing a never-served generation does not. Future history deletion/reactivation
features must revise this invariant before being enabled.

Recovery checks inputs and calculates `planning_eligible` under the same lock. This is
a read-time observation, not execution authorization. A serving change makes an old
analysis ineligible without rewriting its result. Exact retry returns the original
analysis and current eligibility; new analysis against stale evidence fails.
Future planning MUST recheck freshness in its own insertion transaction using these
primitives, rather than trust a previous GET or rediscover a historical baseline.

## Runtime boundary and qualification

Only baseline and serving-compatibility metadata is inserted. There are no generation,
rebuild, catch-up, validation, activation, canonical, index/visibility work, outbox or
OpenSearch changes. PostgreSQL and the frozen runtime contract suffice during an engine
outage. Downgrade refuses if either new table contains history.

`tests/test_serving_baseline.py` covers semantics, fences, concurrency, bootstrap cycles,
RLS, database constraints and before/after snapshots of every tenant-bearing platform
table outside the two new metadata resources, plus index inventory and search results.
`scripts/serving-baseline-restart.ps1` and `scripts/serving-baseline-opensearch-outage.ps1`
prepare isolated fixtures through the existing real generation workflow, then qualify
evidence operations separately. Restart compares a digest of the complete public evidence
across PostgreSQL/API restarts. Generation Planning remains the next separate task.

Qualification on 2026-09-27: 40 focused provenance tests, 19 registry-compatibility
tests, 228 tests in the dedicated P1.3/runtime regression run, and 393 tests in the
final complete run passed. Ruff format/check passed for 162 files; strict MyPy passed
for 82 source files. The isolated database passed `0028 → 0027 → 0028`; rollback-only
tests separately proved that either baseline or bootstrap-analysis history blocks
downgrade. Declared and applied runtime heads are `0028`. Both live probes passed,
and services were restored healthy. The two pre-existing test-client deprecation
warnings remain.

The live fixture contains a publicly published item: the existing generation validator's
empty-index aggregate check rejected the initial empty fixture with
`GENERATION_COUNT_MISMATCH`. That separate execution-path issue was not changed by this
provenance task. Bootstrap evidence itself is covered without creating any generation.
