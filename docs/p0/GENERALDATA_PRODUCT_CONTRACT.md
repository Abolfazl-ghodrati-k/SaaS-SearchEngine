# GeneralData product-search compatibility contract — design baseline

Task 05 recorded 2026-09-12. **Sufficient for architecture and adapter design; integration acceptance remains open.** Source E06 is the supplied [Task 05 pack](evidence/P0_TASK05_GENERALDATA_PRODUCT_SEARCH_COMPATIBILITY.md), archived unchanged. SHA-256: `f2cd8135deb4d4502b1c99683a8ec1cf083d5479c26b9cb339a8eee48ec61c74`.

## Evidence status

This review directly reads E06 and the earlier [Searchia report E03](evidence/Searchia.txt). E06 attributes declarations to a prior ZIP snapshot, but this review does not independently inspect or authenticate that ZIP. Treat declarations as **reported snapshot-exact, commit-unverified**; treat the broader current behavior as supplied E03 source evidence. The snapshot and scanned repository revisions are not proven aligned.

The four fixture outlines are **SOURCE_DERIVED_UNVERIFIED**. They contain placeholders, such as `T`, `Attributes=[...]` and an unspecified enum value, and are neither executable fixtures nor measured incumbent outputs. No fixture, adapter integration or benchmark is claimed to have passed. The pack is useful design evidence; it does not close every migration acceptance gate.

## Contract accepted for design

Reported GeneralData interface:

```csharp
Task<SearchiaSearchProductResult_V1?> SearchProductAsync(
    SearchiaSearchParameters_V1 parameters
);
```

Preserve this existing GeneralData boundary where practical, independently of Catalog's interface. The reported declaration has no cancellation token; adding one to callers is not automatically authorized. Translate to the clean platform API behind the abstraction, retaining the current handler/cache/hydration operating model.

| Surface | Design baseline |
|---|---|
| Requests | Preserve supported query, page/size, filters, facets, sort, geography, availability, delivery and identity semantics. E06 contains reported exact snapshot property types; do not reconstruct broader current DTOs from assumptions. |
| Pagination and groups | Offset `(PageNumber - 1) * PageSize`; provider grouping uses parent/attribute/value identity. Preserve the total field, pagination inputs and coherent result-set semantics. Exact legacy grouped-total meaning remains unverified. |
| Results and hydration | Map provider results in order into `Products` and its `ProductIds` projection; GeneralData emits hydrated entities in that order. Preserve still-consumed pinned state, total, query ID, category/brand/vendor IDs, price bounds and attribute options/counts. Equivalent adapter ordering does not require reproducing the incumbent ranking algorithm. |
| Errors | Retain supported null-on-provider-failure behavior unless deliberately revised. A valid successful zero-result response is a distinct outcome; its exact final public envelope remains an integration check. Do not fabricate empty success to hide a provider failure. |
| Identity | JWT-derived subject/guest behavior stays behind the adapter where required; handler UserId/SessionId are not silently substituted as the actual token. No production identities or token values are needed for fixtures. |
| Cache | Cache-hit bypass remains in the existing handler flow. This provider contract covers cache misses; end-to-end cache identity/freshness checks remain required for the affected rollout, without collecting production hit ratios. |
| Provider wire | Bulk arrays, headers, URLs, serialized filter/facet/group syntax and provider response/status envelopes may be translated. They are not a required native-platform wire contract. |

## Deferred type and integration checks

| Question | Handling and gate |
|---|---|
| Snapshot/commit alignment and additional acceptable-condition fields | Reconcile against the actual compiled target during adapter integration. Preserve E03-supported filtering requirements; do not silently drop fields absent from the snapshot. No new owner/source rescan is requested now. |
| Exact enum ordinals | Map the existing compiled enum to semantic platform sort values. Numeric ordinals are only a cross-service contract issue if deliberately serialized/shared; do not introduce that coupling by default. |
| Snapshot ExcludeVendorIds forwarding ambiguity | Preserve the broader supported exclusion behavior and test its mapping when reconciling the current adapter. Absence in one excerpt is not permission to ignore the constraint. |
| Price and identifier types | Snapshot request prices are nullable double; output prices nullable decimal, product IDs long, and attribute min/max dynamic. Freeze price units and numeric conversion/validation with the catalog contract; do not silently round, overflow or coerce values. |
| DTO spelling/defaults | Preserve the reported `AttirubteName` spelling at the caller boundary where it exists; internal naming can differ. CLR page defaults of zero and non-null annotations without initializers do not prove valid caller defaults or runtime non-null values. Reconcile behavior at integration instead of imposing new caller validation now. |
| Grouped TotalProducts | The adapter copies provider TotalHits, whose grouped meaning is not evidenced. Before qualifying/migrating this operation, define and test pagination/total semantics and establish compatibility or document a deliberate difference. Merely choosing an internally consistent count does not prove legacy equivalence. This does not block unrelated P0 design or catalog work. |
| Zero-result envelope and missing hydrated entities | Verify successful empty versus failure mapping and behavior when hydration cannot find an ID. Preserve the selected engine's surviving order. Do not claim a concrete existing controller envelope from an outline. |
| QueryId and Pinned consumers | Retain existing propagation/fields while exact downstream usage is unknown; do not remove them for purity. Resolve only if proposing a behavior change. |

Before any proposed above-adapter change, record R03's four answers: abstraction limitation, what breaks without change, exact affected callers, and whether translation can avoid it. No above-adapter change is selected by E06 acceptance.

## Acceptance outlines and readiness

Retain E06's four cases: page 1 grouping/facets with expected order `501,503,502`; page 2 with offset 3 at page size 3; valid zero results; mocked dependency failure returning null. These are shapes for later concrete fixtures on a known catalog snapshot. Complete actual facet values, sort, totals and expected caller output before executing acceptance tests. Source-derived expectations must remain labeled until verified.

Task 05 closes the product slice's design-evidence request. Compile-time reconciliation and the material semantic checks above remain at adapter integration/operation qualification and before affected migration; they do not justify prolonged production logging discovery or backend redesign. Store, suggestion, recommendation and Catalog matching/image contracts remain separate slices. Every retained primary synchronous operation still has its individual ≥50-QPS single-pod obligation plus mixed/scaling tests. No P1 implementation has started.

[Task 06](CATALOG_UPDATE_CONTRACT.md) is now frozen as Tapsi source-side connector evidence. Its mappings inform that connector; the separate [canonical ingestion contract](CANONICAL_INGESTION_CONTRACT.md) governs Core identity, commercial/inventory state, ordering modes and deletion correctness.
