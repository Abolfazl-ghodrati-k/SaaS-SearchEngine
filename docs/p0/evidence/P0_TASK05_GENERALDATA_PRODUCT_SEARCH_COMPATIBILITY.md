# P0 Task 05 — GeneralData Product-Search Compatibility Contract

## Status

This evidence pack is built only from artifacts already supplied in the conversation:

1. The previously supplied `Searchia.zip` source snapshot.
2. The Codex-generated `Searchia.txt` evidence report from the broader backend scan.

No new backend-owner request is required for this draft.

### Important version caveat

The ZIP snapshot does not carry a repository commit hash, and its exact alignment with the repository revision scanned by Codex is not proven. The Codex report describes some higher-level request/condition fields that are not present in the ZIP's exposed `SearchiaSearchParameters_V1` snapshot. Therefore:

- behavioral semantics confirmed by the Codex report are treated as current source evidence;
- exact C# declarations from the ZIP are treated as **snapshot-exact but commit-unverified**;
- exact enum numeric values and any current DTO differences not present in the ZIP remain **OPEN_CONTRACT_QUESTION**;
- this should not block P0 architecture/design. Exact compile-time type reconciliation can occur when the compatibility adapter is integrated.

---

## 1. Exact `SearchProductAsync` declaration available in the supplied ZIP snapshot

```csharp
Task<SearchiaSearchProductResult_V1?> SearchProductAsync(
    SearchiaSearchParameters_V1 parameters
);
```

Namespace:

```text
HIT.Hastim.GeneralData.Queries.QueryACL.Searchia.ISearchiaService
```

The ZIP implementation is:

```text
HIT.Hastim.GeneralData.Queries.QueryACL.Searchia.SearchiaService
```

No cancellation token is present in the supplied snapshot.

---

## 2. Request DTO — ZIP snapshot

`SearchiaSearchParameters_V1`

| Property | Snapshot C# type | Snapshot default / nullability | Adapter use visible in snapshot |
|---|---|---|---|
| Query | `string` | non-nullable annotation | query text |
| PageNumber | `int` | default CLR `0` unless caller sets it | pagination |
| PageSize | `int` | default CLR `0` unless caller sets it | pagination |
| CityId | `long?` | null | city filter |
| Latitude | `double?` | null | geo when non-zero and paired with Longitude |
| Longitude | `double?` | null | geo when non-zero and paired with Latitude |
| UserId | `long?` | null | present in DTO; adapter token is derived independently |
| CategoryIds | `List<long>?` | null | category filtering |
| VendorIds | `List<long>?` | null | vendor filtering |
| ExcludeVendorIds | `List<long>?` | null | present in DTO snapshot; forwarding is not visible in the supplied method excerpt |
| BrandIds | `List<long>?` | null | brand filtering |
| IsAvailable | `bool?` | null | availability |
| IsBNPLSupport | `bool?` | null | BNPL |
| Price | `SearchiaSearchParameters_V1_Price?` | null | min/max price |
| CanDeliverInPerson | `bool` | `false` | delivery constraint |
| SessionId | `string?` | null | accepted; current adapter token is not derived from it |
| Sort | `SortOrderType?` | null | provider sort |
| RequiredFacets | `List<string>` | no initializer visible in snapshot | requested facets |
| ProductIds | `List<long>?` | null | product filter |
| AttributeFilters | `List<SearchiaSearchParameters_V1_AttributeFilter>` | no initializer visible | attribute filters |
| AnalyticsTags | `IEnumerable<string>` | no initializer visible | analytics tags |

Nested price:

```csharp
public class SearchiaSearchParameters_V1_Price
{
    public double? Min { get; set; }
    public double? Max { get; set; }
}
```

Nested attribute filter:

```csharp
public class SearchiaSearchParameters_V1_AttributeFilter
{
    public string AttributeId { get; set; }
    public List<string> Values { get; set; }
    public dynamic? Min { get; set; }
    public dynamic? Max { get; set; }
}
```

### Current-behavior evidence from Codex report

The broader source scan additionally reports that the higher search-handler/request path supports query, product/category/vendor/excluded-vendor/brand IDs, acceptable-condition types, city/lat/lon, price, availability, BNPL, in-person delivery, attribute filters, sort, user/session fields, requested facets, and analytics tags.

Because exact current declaration text for those higher-level types was not included in `Searchia.txt`, exact type-level reconciliation is deferred rather than fabricated.

---

## 3. Referenced enums / value types

### Confirmed enum type

```text
SortOrderType
```

The Codex report confirms these sort behaviors are present in current GeneralData source:

- FastestShipping
- MostDiscounted
- MostPopular
- MostExpensive
- Cheapest
- Bestselling
- MostVipScore
- Newest
- MostVisited

### OPEN_CONTRACT_QUESTION

The exact current enum declaration and numeric values are not contained in the supplied artifacts.

They should **not** block the platform contract because the compatibility adapter can consume the backend enum through the existing compiled interface. Numeric values only become material if the new platform directly shares/serializes that enum across the service boundary.

---

## 4. Response DTO — ZIP snapshot

`SearchiaSearchProductResult_V1`

| Field | Snapshot C# type | Compatibility relevance |
|---|---|---|
| QueryId | `string` | MEDIUM — currently propagated |
| Products | `List<SearchProductResult_V1>?` | HIGH |
| ProductIds | computed `List<long>?` | HIGH convenience projection |
| CategoryIds | `List<long>?` | HIGH |
| BrandIds | `List<long>?` | HIGH |
| VendorIds | `List<long>?` | HIGH |
| MaxPrice | `decimal?` | HIGH when requested |
| MinPrice | `decimal?` | HIGH when requested |
| Attributes | `List<SearchiaAttributeResult_V1>` | HIGH when requested |
| TotalProducts | `int` | HIGH |

Product item:

```csharp
public record SearchProductResult_V1
{
    public long ProductId { get; set; }
    public bool Pinned { get; set; }
}
```

Attribute facet:

```csharp
public record SearchiaAttributeResult_V1
{
    public long AttributeId { get; set; }
    public string AttirubteName { get; set; }
    public List<SearchiaAttributeOption_V1> Options { get; set; }
}
```

Attribute option:

```csharp
public record SearchiaAttributeOption_V1
{
    public string Id { get; set; }
    public string Value { get; set; }
    public long Count { get; set; }
}
```

---

## 5. Confirmed adapter mapping behavior

The supplied GeneralData adapter snapshot shows:

```text
From = (PageNumber - 1) * PageSize
Size = PageSize
```

It maps the provider result as follows:

- `QueryId <- entity.QueryId`
- `TotalProducts <- entity.TotalHits`
- `Products <- entity.Results` in provider result iteration order
- `ProductId <- documentId`
- `Pinned <- provider pinned flag`
- configured category facet -> `CategoryIds`
- configured brand facet -> `BrandIds`
- configured seller facet -> `VendorIds`
- configured final-price facet -> `MinPrice` / `MaxPrice`
- configured attribute facets -> `Attributes[].Options[]`

The current Codex report independently confirms that GeneralData hydrates full product entities from MongoDB and preserves the Searchia-returned product order.

---

## 6. Handler / hydration compatibility contract

Source-supported flow:

```text
GeneralData search handler
→ upstream Redis cache lookup (when enabled)
→ ISearchiaService.SearchProductAsync on cache miss
→ provider returns ordered product IDs + metadata/facets
→ GeneralData hydrates full product entities from MongoDB
→ hydrated result is reconstructed in provider result order
→ caller-facing result
```

### MUST_PRESERVE

The new search provider's selected ranking order must survive compatibility mapping and Mongo hydration.

The replacement does **not** need to reproduce Searchia's ranking algorithm; it must preserve the order returned by the selected new ranking engine through the existing backend mapping/hydration flow.

---

## 7. Pagination / grouping / total-hit semantics

### CONFIRMED_FROM_CODE

Pagination request:

```text
offset = (PageNumber - 1) * PageSize
size   = PageSize
```

Current product grouping is reported as enabled with fields:

```text
parent_id
attributeId
attributeValueId
```

The adapter assigns:

```text
TotalProducts = provider entity.TotalHits
```

### OPEN_CONTRACT_QUESTION — grouped total semantics

The supplied artifacts do **not** prove whether Searchia's `totalHits` under grouping represents:

- raw matching documents,
- top-level groups,
- subgrouped sellable variants,
- or another Searchia-specific count.

Therefore the contract is:

> `TotalProducts` must remain consistent with the pagination semantics selected for the replacement result set, but the exact legacy Searchia grouped-total definition is not frozen because it is not evidenced.

This should be validated by acceptance tests for the replacement rather than blocking P0.

---

## 8. Result-order semantics

### MUST_PRESERVE

1. Provider returns an ordered result list.
2. Adapter maps IDs in that order.
3. GeneralData hydration must emit products in the same order.

Changing this behavior would cause ranking/relevance output to be reordered by Mongo retrieval order and is therefore incompatible.

---

## 9. Consumed fields

### REQUIRED_FOR_COMPATIBILITY

Based on the current evidence:

- ordered product IDs
- pinned state where current caller paths use it
- total product count
- query ID where currently propagated
- category IDs
- brand IDs
- vendor IDs
- min/max price
- attribute IDs
- attribute option IDs/values/counts
- result order

### PRESENT / POSSIBLY USED BUT EXACT CALLER CONSUMPTION NOT FULLY PROVEN

- any Searchia response field not mapped into `SearchiaSearchProductResult_V1`
- provider search time
- raw document/source fields
- Searchia score fields
- Searchia status/details beyond success/failure mapping

These do not need to be cloned into the replacement contract without a proven caller.

---

## 10. Null / empty / failure semantics

| Situation | Adapter behavior supported by evidence | Handler behavior supported by evidence | Contract status |
|---|---|---|---|
| Successful search with hits | non-null result; `Products` contains ordered items | hydrate and return result | MUST_PRESERVE |
| Successful provider response with entity + zero `results` | source mapping produces a non-null result and `.ToList()` yields an empty product list; `TotalProducts` comes from `TotalHits` | exact final public envelope has no supplied fixture | SOURCE_DERIVED_UNVERIFIED |
| HTTP non-2xx | adapter ultimately returns `null` | Codex report says product-null propagates as null | MUST_PRESERVE unless deliberately changed |
| provider `statusType != SUCCESS` | adapter returns `null` | product-null propagates | MUST_PRESERVE unless deliberately changed |
| missing/null entity | adapter returns `null` | product-null propagates | MUST_PRESERVE unless deliberately changed |
| exception/deserialization/most adapter failures | caught/logged; adapter returns `null` | product-null propagates | MUST_PRESERVE unless deliberately changed |

### Important distinction

A valid zero-result result must not automatically be treated as a provider failure.

For the replacement adapter, success-with-zero should be represented as a successful non-null search result with zero products unless integration testing proves the existing public handler intentionally collapses it differently.

---

## 11. Cache-miss path

Confirmed source behavior:

- GeneralData has a distributed Redis search cache.
- A cache hit returns the final hydrated result and prevents product/store Searchia calls.
- The compatibility contract here applies to the **cache-miss provider path**.
- Exact production cache hit ratio is not needed for this contract.

---

## 12. Four compatibility fixtures

No exact current test/staging fixture instances were included in the supplied artifacts.

The following are therefore intentionally labeled:

`SOURCE_DERIVED_UNVERIFIED`

They define acceptance-shape cases, not claimed historical Searchia outputs.

### Fixture 1 — Page 1 success

Synthetic input shape:

```text
Query = "phone"
PageNumber = 1
PageSize = 3
CategoryIds = [1001]
BrandIds = [2001]
VendorIds = [3001]
RequiredFacets = [category, brand, seller, final-price, attribute]
AttributeFilters = [...]
Sort = a valid current SortOrderType
```

Synthetic provider-compatibility result:

```text
Products:
  501 pinned=false
  503 pinned=true
  502 pinned=false
TotalProducts: T
QueryId: synthetic-q-1
CategoryIds: [1001]
BrandIds: [2001]
VendorIds: [3001]
MinPrice: 100
MaxPrice: 900
Attributes: [...]
```

Expected hydrated product order:

```text
501, 503, 502
```

The exact value `T` is not fabricated; its grouped-total meaning remains open.

### Fixture 2 — Same query page 2

Same filters, sort and synthetic snapshot:

```text
PageNumber = 2
PageSize = 3
```

Expected contract:

- provider offset is `3`;
- IDs returned by the replacement remain in engine rank order;
- hydrated order equals provider order;
- total remains semantically consistent across page 1/page 2;
- grouped total-hit semantics remain unverified.

### Fixture 3 — Valid zero result

Synthetic valid request whose filters match no products.

Expected adapter compatibility shape:

```text
non-null successful result
Products = []
TotalProducts = 0
facet fields = empty/null according to returned successful facet data
```

Final public envelope remains integration-time verification because no concrete current test fixture was supplied.

### Fixture 4 — Dependency failure

Synthetic mocked failure:

```text
provider HTTP non-2xx
→ adapter returns null
→ search handler returns/propagates null
→ existing controller/envelope behavior is preserved
```

No production failure should be induced.

---

## 13. MUST_PRESERVE

- GeneralData caller can remain behind the existing search abstraction.
- ordered IDs / result rank order
- hydration preserving provider order
- pagination input semantics
- caller-visible total count field
- facets currently mapped/consumed
- suggestion/recommendation are separate contract slices, not part of this product slice
- null-as-provider-failure behavior unless intentionally changed through a later explicit contract decision
- valid zero result must remain distinguishable from dependency failure
- current personalization input semantics should remain compatible where required
- existing upstream cache can continue bypassing the provider on hits

---

## 14. TRANSLATE_BEHIND_ADAPTER

The replacement does not need to preserve internally:

- Searchia `bulkSearch` endpoint
- one-element array envelope
- `ApiKey` header convention
- Searchia URL/path layout
- Searchia filter syntax
- Searchia facet syntax
- Searchia grouping request syntax
- Searchia response envelope
- Searchia status strings

These can be translated inside the compatibility implementation.

---

## 15. OPEN_CONTRACT_QUESTIONS

These are explicitly non-blocking for P0 unless Astra can identify a concrete correctness decision that depends on them:

1. Exact current `SortOrderType` numeric values.
2. Exact commit alignment between the supplied ZIP declarations and the repo version scanned by Codex.
3. Exact current declaration of higher-handler acceptable-condition fields described by Codex but not present in the ZIP snapshot.
4. Whether legacy Searchia grouped `totalHits` means groups or raw documents.
5. Exact caller-facing public envelope for successful zero results.
6. Exact production/staging fixture values from a known catalog snapshot.
7. Whether `QueryId` has a downstream consumer beyond response propagation.
8. Which caller paths materially depend on `Pinned`.

---

## 16. Adapter-design readiness

This product-search slice is sufficient to proceed with architecture and compatibility-adapter design if the following rule is accepted:

> Compile-time DTO differences and the remaining legacy Searchia server semantics are integration-time verification items, not reasons to redesign TapsiShop backend contracts or block P0.

The replacement should remain behind the GeneralData search abstraction and preserve the behaviorally material contract listed above.
