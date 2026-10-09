# Configuration-driven lexical registry contract

## Task 18 catalog profile grammar

Compiler 1.1 extends the closed field allowlist to the typed catalog paths described
in [rich catalog](RICH_CATALOG.md). Fields select logical names and capabilities;
callers cannot submit engine paths or DSL in search requests. Attribute fields require
`attribute_key`; numeric attributes also require exact `attribute_unit` and
`attribute_scale`. One key has one kind/unit/scale per registry. Different keys can
share a typed attribute path without conflating nested values.

Optional `grouping` pins `mode` (`none`, `canonical_group`, or
`canonical_group_attributes`) and a maximum of eight distinct categorical
`attribute_keys`. Those keys must be registered categorical fields. Missing or
multivalued grouping values select singleton fallback. Grouping/key/type/unit/scale
changes require an independently constructed generation. Optional `replicas` (0–2)
pins physical index redundancy in compiler 1.1. Historical omitted configuration
retains zero replicas; redundant generations require green required copies before
construction/serving qualification. Source registration remains an operator decision.

Historical title and catalog-index-v1 artifacts retain their byte-compatible defaults;
new extended fields compile to catalog-index-v2. Publication never changes an active
or retained generation's semantics. Independent rebuild and rollback use each
artifact's own mapping, analyzer, filter/facet/sort and grouping interpretation.

The lexical registry is a tenant-scoped, source-independent declaration compiled into immutable generation artifacts and executed by `POST /v1/search`. Schema `1.0` admits the closed typed catalog paths described above; historical title artifacts preserve their original field subset. It is not an OpenSearch mapping or query-DSL passthrough.

`POST /v1/lexical-registries/preview` authenticates the tenant, validates the complete candidate atomically, normalizes it, and returns a deterministic digest without persistence. Durable revision publication uses the identical normalization implementation. Neither preview nor publication creates a generation, index, activation, or search-behavior change.

## Identity and version

A candidate has a caller-defined `registry_id`, positive immutable `revision`, fixed `schema_version = "1.0"`, and `surface = "catalog"`. Tenant identity comes only from authenticated claims. The semantic digest excludes tenant, registry identity, and revision, so semantically equivalent configuration has the same digest while durable identity remains `(tenant, registry_id, revision, digest)`. A future generation can bind that tuple without reinterpreting configuration.

## Durable revisions and CAS publication

`POST /v1/lexical-registries/{registry_id}/revisions` accepts a closed publication envelope containing a stable `publication_id`, required nullable `expected_head_revision`, and the complete Task 1 candidate. The path and candidate registry IDs must match. `Idempotency-Key`, when supplied, must equal `publication_id`.

First publication explicitly uses JSON `null` for `expected_head_revision` and must create revision 1. Later publication supplies the public head revision and must create exactly `head + 1`; gaps and lower revisions reject. PostgreSQL serializes creation and advancement by tenant/registry, inserts the immutable revision, and advances the separate head in one transaction. A stale writer receives `REGISTRY_HEAD_CONFLICT`; it must reread the public head and submit a newly identified, explicitly rebased publication.

An exact retry with the same publication identity, revision, digest, and precondition returns the original revision with `duplicate=true`. Reusing that identity with different content or preconditions returns `IDEMPOTENCY_CONFLICT`. A new revision whose semantic digest equals the current head returns `NO_SEMANTIC_CHANGE`; semantic no-ops do not consume revisions. Existing revision rows receive no application update/delete privileges.

`GET /v1/lexical-registries/{registry_id}/revisions/{revision}` reads an immutable normalized revision and verifies its digest after the database round trip. `GET /v1/lexical-registries/{registry_id}/head` supplies the public CAS recovery basis. A publication head is only the latest accepted configuration revision; it is not an active search configuration.

The revision record includes publication ID, prior-head precondition, principal, authenticated source context, request ID, and database publication time. Both revision and head tables use forced tenant RLS. Foreign and nonexistent registry reads return the same tenant-local not-found behavior. Application and worker roles remain non-superuser and non-`BYPASSRLS`.

## Activation intent

The configuration lifecycle boundary is now:

```text
preview → publication → activation intent → compatibility analysis
```

`POST /v1/lexical-registries/{registry_id}/activation-intents` records a client's durable request to activate one explicit immutable revision. Its closed request contains only a stable `activation_id` and `registry_revision`; tenant identity is authenticated, and no generation, index, mapping, routing, or serving inputs are accepted. The target must already exist for that tenant. The database foreign key binds the intent to `(tenant, registry_id, revision)` without copying configuration.

The only current intent state is `requested`. Multiple independently identified intents may target the same revision, and intents for different revisions remain audit history. No ordering among intents implies serving state, and there is no latest-intent or active-registry pointer. An exact activation-ID retry returns the original intent; reuse for a different registry or revision returns `IDEMPOTENCY_CONFLICT`.

`GET /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}` provides tenant-scoped public recovery. Each intent records principal, authenticated source context, request ID, and database timestamps under forced RLS. Application roles cannot update or delete intent history.

Activation intent currently has no runtime side effect. The future boundary remains deliberately separate:

```text
activation intent
→ compatibility analysis
→ registry compilation
→ generation workflow
→ serving activation
```

## Durable compatibility analysis

`POST /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/compatibility-analyses`
durably evaluates one activation intent against an explicit baseline. Its closed request contains a
stable `analysis_id` and a required nullable `baseline_revision`. JSON `null` means there was no
prior registry configuration; it is never interpreted as the current head or revision 1. A non-null
baseline must resolve to an immutable revision in the authenticated tenant and path registry. The
target revision is derived exclusively from the immutable activation intent.

Algorithm `1.0` compares normalized registry values without contacting OpenSearch or interpreting a
physical mapping. It records both immutable semantic digests, a stable ordered list of structured
differences, and one classification. PostgreSQL and the API are sufficient to create and recover an
analysis even while OpenSearch is unavailable.

| Change | Classification |
|---|---|
| Explicit empty baseline | `initial_configuration` |
| Semantically equal revision | `no_change` |
| Weight, facet bucket limit, or pagination size | `query_compatible` |
| Field membership, binding, type, lexical participation, filter, facet, or sort capability | `rebuild_required` |
| Schema, surface, pagination mode, or deterministic tie-break contract | `unsupported` |

When changes overlap, precedence is `unsupported`, then `rebuild_required`, then
`query_compatible`. Evidence is sorted by dimension, subject, and attribute before persistence.
Algorithm version and classification are stored rather than recomputed during recovery.

An exact retry with the same analysis identity, activation intent, explicit baseline, and algorithm
version returns the original row with `duplicate=true`. Reusing the identity for another semantic
input returns `IDEMPOTENCY_CONFLICT`. `Idempotency-Key`, when supplied, must equal `analysis_id`.
`GET /v1/lexical-registries/{registry_id}/activation-intents/{activation_id}/compatibility-analyses/{analysis_id}`
recovers the tenant-scoped audit record. Foreign and nonexistent intents, baselines, and analyses
share local not-found behavior.

Analyses are immutable history under forced tenant RLS. The application role has only insert and
select privileges. Creating an analysis does not compile configuration, create or mutate a search
generation, create an index or mapping, enqueue work, change routing, or affect search results.

The publication head, activation intent, compatibility baseline, and future serving state are four
different concepts. The head is only the newest accepted revision. An intent names a requested
target. The compatibility baseline is supplied explicitly by the caller and is not evidence of what
is serving. No serving-registry pointer exists. The separate serving-baseline layer now
captures actual fixed-runtime semantics and supplies serving-aware compatibility; the
registry-only analysis never acquires that stronger meaning retroactively. Planning,
construction and serving activation remain separate stages.

## Deterministic compilation artifacts

Compilation is a second, revision-derived branch of the registry architecture:

```text
published immutable revision → deterministic compilation artifact
```

`POST /v1/lexical-registries/{registry_id}/revisions/{revision}/compilations` accepts
only a stable `compilation_id`. It reconstructs and verifies the exact published normalized
revision, then compiler `1.0` produces a closed artifact with structural schema version `1.0`.
Compilation does not require an activation intent or compatibility analysis. Different compilation
IDs for the same revision and compiler version are independent resources with identical semantic
output.

The artifact separates platform-managed index invariants from registry-managed capabilities.
Platform fields cover schema marking, authenticated tenant isolation, item identity, incarnation and
revision fencing, projection integrity, lifecycle eligibility, and search eligibility. These fields
cannot be configured by registry callers. Registry fields compile logical names and physical paths,
indexed types, analyzed/exact/disabled lexical modes, boosts, filter operators, facet limits, and sort
directions. The artifact also contains controlled search, filter, facet, sort, cursor pagination,
analyzer, and strict index-property contracts.

| Registry semantic input | Compiler `1.0` output |
|---|---|
| Schema `1.0` and catalog surface | Artifact source-contract markers |
| Logical field name, path, and type | Typed registry field and controlled index property |
| Search participation and lexical mode | Ordered `match` or `term` search field, or explicit disabled field |
| Weight | Search-field boost |
| Filter capability and operators | Typed item-ID filter contract |
| Facet capability and bucket limit | Typed item-ID facet contract |
| Sort capability and directions | Typed item-ID sort contract |
| Cursor default and maximum sizes | PIT/search-after pagination contract |
| `item_id:asc` tie-break | Mandatory deterministic sort tie-break |

The compiler checks that its closed policy covers every property of the normalized registry and field
models. A future accepted property or unsupported schema therefore fails explicitly instead of being
silently omitted.

The compiled semantic digest is SHA-256 over canonical JSON of the typed artifact: object keys and
all compiler-produced arrays have deterministic ordering, and transient tenant, resource, request,
principal, source, and timestamp identity is excluded. Compiler version is stored separately and is
not forced into the digest, so future compiler versions that produce identical artifact semantics may
legitimately share a digest. Artifact schema version is inside the artifact and digest because it
defines the structure being interpreted.

`GET /v1/lexical-registries/{registry_id}/revisions/{revision}/compilations/{compilation_id}`
recovers the immutable artifact and re-verifies its typed structure and digest. Compilation stores
only PostgreSQL state. It neither contacts OpenSearch nor creates a generation, work item, mapping,
index, alias, route, or serving change.

Durable generation planning combines separate durable inputs:

```text
activation intent
        +
compatibility analysis
        +
compiled target artifact
        +
exact serving baseline/fence
        ↓
immutable generation plan
```

## Supported fields

The [serving-baseline provenance contract](GENERATION_PLANNING.md) now supplies exact
immutable observations of the fixed serving runtime and a separate serving-aware
compatibility resource. Historical registry comparisons remain explicitly not
planning-eligible. Legacy serving has no fabricated registry identity and conservatively
requires rebuilding for a compiled target. Bootstrap explicitly observes no serving
generation. Generation Planning is implemented by schema `0029` as an immutable,
execution-free decision. It transactionally rechecks the 0028 serving fence and binds
the activation, compiled target and serving-aware analysis. Schema `0030` adds the
separate [generation construction](GENERATION_CONSTRUCTION.md) boundary: exactly one
existing `search_generation` identity is durably bound to the plan and compiled-runtime
provenance in `creating` state. Schema `0031` adds
[compiled OpenSearch index construction](COMPILED_INDEX_CONSTRUCTION.md): the exact typed
artifact creates and verifies one owned empty index before the generation moves only to
`building`. Schemas `0032`–`0034` add plan-bound rebuild B, catch-up C, and immutable
readiness observation D. Schema `0035` adds the separate [plan-bound activation
boundary](PLAN_BOUND_GENERATION_ACTIVATION.md), which re-proves D and the original
serving fence before changing lifecycle state. None of these later stages is implicitly
started by registry publication, compilation, planning, or construction.

| Path | Type | Lexical mode | Filter | Facet | Sort |
|---|---|---|---|---|---|
| `title` | `text` | analyzed | no | no | no |
| `item_id` | `keyword` | optional exact | `equals`, `in`, `exists` | bounded | `asc`, `desc` |

Logical field names use lowercase identifier syntax and are independent of physical OpenSearch field syntax. Both logical names and bound paths are unique. Private platform fields such as tenant, incarnation, revisions, generation metadata, lifecycle, and implementation hashes cannot be referenced.

Searchable fields have a relative lexical boost greater than zero and at most `10`. The default is `1.0`. The compiled POST runtime applies that boost to analyzed text or exact identifiers. Non-searchable fields cannot carry a weight. Non-finite values are invalid.

Facetable keyword fields may set `facet_bucket_limit` from 1 through 50; the normalized default is 10. Analyzed text cannot be filtered, faceted, or sorted. Sort compilation must add the declared stable `item_id:asc` tie-break. No scripts, arbitrary aggregations, analyzers, mappings, or query fragments are accepted.

## Pagination

Schema `1.0` supports cursor pagination only, matching the frozen deterministic lexical `PIT + search_after` direction. `default_size` and `maximum_size` are each 1 through 100, and the default cannot exceed the maximum. Offset/deep-page configuration is rejected.

## Examples

Valid candidate:

```json
{
  "schema_version": "1.0",
  "registry_id": "catalog-default",
  "revision": 1,
  "surface": "catalog",
  "fields": [
    {"name": "title", "path": "title", "type": "text", "searchable": true, "weight": 2},
    {"name": "identifier", "path": "item_id", "type": "keyword", "filterable": true, "sortable": true}
  ],
  "pagination": {"mode": "cursor", "default_size": 20, "maximum_size": 100}
}
```

Invalid examples include `title` with `sortable=true`, a negative or infinite boost, `tenant_id` as a path, duplicate names or paths, `mode="offset"`, a bucket limit above 50, and any extra `mapping`, `query`, `script`, or `analyzer` property. The API returns the existing bounded structured `SCHEMA_VALIDATION_FAILED` response and never partially accepts a candidate.

Future schema versions may add typed paths and capabilities. They must use explicit new enum/version values; schema `1.0` meanings cannot be silently broadened. Semantic/vector fields, synonyms and arbitrary analyzers remain outside this grammar.

## Task 18 analyzer version amendment

Compilation creation now accepts an optional `compiler_version` of `1.0` or `1.1`.
New compilations default to `1.1`. The compiler identity is a semantic idempotency
input: explicit reuse with another version returns 409; an omitted version on an
existing identity retry retains that compilation's stored version.

Version 1.0 reconstructs its original artifact and physical settings without change.
Version 1.1 compiles `catalog_text_v2`/`zwnj_space_v2` with literal escaped ZWNJ-to-space
rule bytes. Digests and immutable plan/generation/construction provenance distinguish
them. Registry publication/compilation still does not alter a serving index; use the
existing managed generation workflow. Retained generations/rollback keep their own
semantics.

## Historical compiled serving amendment — 2026-10-04

The following section records the earlier title-only capability boundary. The catalog
profile grammar above supersedes its missing-field and grouping statements.

The [compiled POST search contract](PUBLIC_SEARCH.md) now executes stored searchable
fields/weights, item-ID string filters, facets, configured ID ordering and opaque
pages. Every request verifies the generation-specific plan and compilation digest.
It never follows the publication head or substitutes a later compiler's output.
Both old and new retained artifacts remain immutable. The fixed GET route and its
legacy serving-baseline contract continue to exist; compiled-runtime baseline
admission remains reserved rather than falsely describing POST semantics as GET.
The conservative planner requires a new generation to change POST behavior.

Operational admission for this explicit ungrouped profile is 1,000 complete engine
candidates, 100 per PIT batch, 120 seconds and 16 live sessions per source. An exact
admission failure rejects rather than dropping required facets or truncating matches.
Facet bucket limits and page-size defaults/maxima are artifact-bound. These local
bounds do not qualify production capacity or all required P1 retrieval profiles.
Numeric/boolean-valued fields, ranges, richer entity applicability, offer sorting,
grouping/deduplication and grouped/offset pagination remain unimplemented P1 work.
