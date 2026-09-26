# Configuration-driven lexical registry contract

The lexical registry is a tenant-scoped, source-independent declaration of the search behavior a future query planner and generation compiler may use. Schema `1.0` is deliberately limited to paths already present in the generic title index document. It is not an OpenSearch mapping or query-DSL passthrough.

This first P1.3 slice is validation and preview only. `POST /v1/lexical-registries/preview` authenticates the tenant, validates the complete candidate atomically, normalizes it, and returns a deterministic digest. It creates no registry row, generation, index, activation, or audit event. Durable publication, activation, rollback, and generation binding are subsequent P1.3 tasks.

## Identity and version

A candidate has a caller-defined `registry_id`, positive immutable `revision`, fixed `schema_version = "1.0"`, and `surface = "catalog"`. Tenant identity comes only from authenticated claims. The normalized digest excludes tenant identity, so equivalent configuration has the same semantic content digest across isolated tenants. A future generation can bind `(tenant, registry_id, revision, digest)` without reinterpreting the configuration.

## Supported fields

| Path | Type | Lexical mode | Filter | Facet | Sort |
|---|---|---|---|---|---|
| `title` | `text` | analyzed | no | no | no |
| `item_id` | `keyword` | optional exact | `equals`, `in`, `exists` | bounded | `asc`, `desc` |

Logical field names use lowercase identifier syntax and are independent of physical OpenSearch field syntax. Both logical names and bound paths are unique. Private platform fields such as tenant, incarnation, revisions, generation metadata, lifecycle, and implementation hashes cannot be referenced.

Searchable fields have a relative lexical boost greater than zero and at most `10`. The default is `1.0`. A boost is only a future relative query-planning input; it is not a relevance guarantee. Non-searchable fields cannot carry a weight. Non-finite values are invalid.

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

Future schema versions may add typed paths and capabilities. They must use explicit new enum/version values; schema `1.0` meanings cannot be silently broadened. Semantic/vector fields, synonyms, arbitrary analyzers, full lexical execution, persistence, publication, and activation are non-goals of this slice.
