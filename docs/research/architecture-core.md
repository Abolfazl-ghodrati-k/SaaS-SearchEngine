# Tapsi Shop Search Platform — Production Architecture

Architecture decision proposal • 6 September 2026 • Design only; no implementation authorized or included.

This document specifies the first deployment for Tapsi Shop and the boundaries of a reusable search service. Numerical settings, capacity estimates, and quality gates are proposed starting points to validate in Phase 0, not measured results. Technology links support capabilities; they do not establish performance on Tapsi Shop data. Pin and verify engine, plugin, model, and license versions before implementation. All runtime components and model inference are self-hosted.

## 1. Executive Summary

Use **OpenSearch as the single lexical and vector retrieval engine**, with a Python search application that owns Persian query understanding, candidate fusion, ranking, and machine-readable APIs. Use a service-owned PostgreSQL database for the accepted catalog projection, source versions, ingestion inbox/outbox, configuration, and compact behavioral aggregates. Reuse the existing Kafka platform for asynchronous transport. Redis accelerates derived data but is not a source of truth. Keep expensive document, category, and image inference in asynchronous workers. Query embeddings run in a bounded CPU inference pool with a lexical fallback.

Deploy a modular application, not a fleet of services for each ranking stage. Query understanding, category prediction, feature lookup, ranker, and personalization are modules in the search deployment. Separate deployable workloads only where resource or failure isolation matters: online search, ingestion/indexing, CPU query inference, batch analytics/ML, and later image workers. The minimum deployment can colocate inference with search while reserving its resources.

The architecture serves exact names, Persian text, brands, and identifiers through lexical retrieval; semantic retrieval improves recall for paraphrases and weak lexical matches. It preserves explicit user constraints, restricts popularity and personalization to relevant candidates, and stops with a structured clarification response when results are not trustworthy. The same API serves the .NET application and future agents without requiring an LLM.

A trusted lexical production release is an intentional intermediate milestone. The complete requested platform includes gated hybrid retrieval, both forms of category prediction, behavioral learning, and later optional personalization and image search. Shipping every ML feature at once would delay establishing a reliable relevance baseline.

Use three search nodes. Evaluate 8 vCPU/32 GiB each as the minimum hypothesis for 250 QPS, and 16 vCPU/64 GiB each as the recommended hypothesis for 500 QPS. These are approval-to-benchmark recommendations, not approval-to-purchase guarantees. The benchmark must include cache misses, index updates, restrictive filters, and a node failure. Reuse reliable shared infrastructure; operating Kafka and Kubernetes from scratch just for this workload is not justified.

## 2. Requirements & Assumptions

| Area | Design interpretation and boundary |
|---|---|
| Catalog | Approximately 2M **sellable variants** and 2K category nodes. Audit whether the supplied product count actually means parent products; variant, offer, and image multiplication changes sizing. |
| Traffic | 2M/day = 23.15 requests/s. 500K during six hours also averages 23.15/s. The remaining 18 hours have the same average. These figures do not identify the peak period or burst shape. Obtain one-second and one-minute distributions. |
| Capacity | Sustained 250 QPS minimum benchmark; 500 QPS recommended benchmark, about 10.8–21.6 times the daily average. Short overload beyond this is handled with admission control and reduced optional work. |
| Latency | Measure at the search ingress, including application processing and internal network, excluding the user's mobile Internet and UI rendering. Target P50 under 100–150 ms, P95 under 400 ms, P99 under 800 ms for admitted interactive requests. Report cache-hit, miss, degraded, and rejected traffic separately. |
| Availability | Proposed 99.9% monthly search success initially: a valid useful response within the contract, including safe lexical degradation. Optional feature availability and result completeness are separate SLIs. Never count a fabricated empty response as success during a search outage. |
| Freshness | Propose offer index visibility P95 ≤5 s and P99 ≤15 s after durable acceptance under normal load; source-to-acceptance lag is measured separately. A configurable 30 s maximum age for a verified current price/stock claim applies to the source coverage checkpoint, not merely the time the search service read its cache. |
| Ownership | Customer catalog owns commercial truth. Search owns its accepted projection and derived retrieval data; checkout owns final price, inventory reservation, and payment. Search never writes predicted categories back silently. |
| Integration | Versioned HTTPS JSON APIs plus a transport-neutral event envelope; Kafka for Tapsi Shop, RabbitMQ adapter where a future customer needs it. No joins to the customer's MySQL schema on the search path. |
| Locale | Persian first, mixed Persian/English, explicit locale, market, currency, and delivery context. Initial IRR integer monetary amounts; display in toman only through an explicit tenant conversion policy. Never guess the unit of an unlabeled budget. |
| Deployment | Single region, preferably three independent failure domains. Existing operated Kubernetes/Kafka assumed available; plain container/VM deployment remains possible. Cross-region active/active is deferred. |
| Updates | Producer supplies monotonic versions and snapshot/checkpoint semantics. Update rate, offer fan-out, document lengths, and image count are unknown inputs to Phase 0. |
| Privacy | Pseudonymous identifiers and bounded retention; optional user history requires an agreed purpose and preference/consent contract. No customer PII is needed in the search index. |

Distinguish a service objective from a contractual SLA. The targets above become contractual only after the measurement boundary, client deadlines, maintenance policy, and error budget are agreed. A 2M-document count alone cannot establish an end-to-end latency promise.

## 3. Search Quality Goals

The first ranking obligation is matching intent and explicit constraints. Next come trustworthy availability, useful diversity, and behavioral improvements. Revenue is an experiment outcome, not permission to rank an irrelevant item first.

Maintain graded judgments on a stratified Persian benchmark: head/torso/tail queries; exact SKU/model; title/brand; mixed scripts; aliases/Finglish; misspellings; broad category; attribute/budget; rare categories; negative constraints; semantic paraphrases; and unanswerable queries. Evaluate new items and anonymous users separately so improvements cannot hide cold-start regressions.

Judge product relevance on 0–3 grades, separately recording attribute contradiction, wrong category, and offer eligibility. NDCG@10 is the primary ordering metric; Recall@100/300 tests the candidate generators; MRR tests navigational queries. Report correction precision and destructive-correction rate, category recall and calibration, and false-positive rate on unanswerable queries. Human labels take priority over raw clicks as relevance truth.

Use a monotonic policy: hard constraints first; trustworthy relevance next; bounded business, behavior, session, and user contributions last. A blue Pentel pen is not a satisfactory answer to an explicit red-pen filter. A query-inferred color of uncertain meaning may remain a soft signal with an exposed interpretation. Requests with no relevant result should communicate that rather than inflate apparent coverage with recommendations.

## 6. High-Level Architecture

The synchronous path is: ingress → authentication and admission → immutable request configuration → query understanding → shared candidate cache → parallel lexical/semantic retrieval on a cache miss → fusion → bulk feature/offer enrichment → ranking → deduplication/diversity → final eligibility check → response. Offer enrichment happens before scoring when needed, and validation is repeated for final results if its validity window has expired. No per-result remote call is allowed.

The asynchronous path is: producer API/event → durable acceptance → service-owned catalog projection and outbox → indexing workers → OpenSearch. Separate outbox jobs update derived caches, text features, category predictions, and image features. Batch behavioral processing builds bounded feature snapshots, then publishes versioned snapshots to online consumers. Config and model artifacts are loaded ahead of requests.

| Boundary | Owns | Explicitly does not own |
|---|---|---|
| .NET/customer adapter | Domain mapping, source event versions, catalog export and reconciliation, authoritative offer validation | Search index schema or ranking internals |
| Python search application | Public API, typed query plan, correction policy, fusion, ranking, feature assembly, debug trace | Customer database joins, online image inference |
| Ingestion/indexing workload | Validation, durable versions, tombstones, projection, retries, reindex checkpoints | Synchronous search availability |
| OpenSearch | Analyzed fields, BM25, filtered ANN, aggregations, stable engine pagination | Customer truth, personalization identity, model training |
| Control plane | Config drafts/releases/audits, knowledge rules, model manifests, experiments | A synchronous dependency for every query |
| Offline workers | Embeddings, category learning, analytics, later vision/LTR | An availability dependency for lexical search |

Every stored key and request context includes tenant identity, but V1 has one tenant and a dedicated index namespace. An authenticated tenant registry resolves physical indexes and policies; callers cannot choose an index name. A backend abstraction describes candidate IDs, scores, evidence, filters, and watermarks. Avoid a lowest-common-denominator query language; preserve engine capabilities behind that boundary and record portability costs honestly.

## 7. Data Model

Store four kinds of data independently: authoritative accepted catalog state; rebuildable search documents; versioned derived model/behavior features; and append-only bounded-retention events. The service-owned PostgreSQL projection makes reindexing and replay independent of the customer database. It contains the fields needed by search, not a wholesale copy of the commerce database.

| Entity | Key and essential fields | Persistence / indexing |
|---|---|---|
| Catalog item | tenant, item_id, product_group_id, product domain version, title, descriptions, identifiers, brand, typed attributes, assigned category, deletion state | PostgreSQL canonical accepted projection; OpenSearch retrieval document |
| Offer | tenant, offer_id, item_id, seller_id, market, integer price, currency, stock/status, source version, validity interval and checkpoint | PostgreSQL current projection; Redis derived mirror; bounded nested index fields when multiple offers exist |
| Category | tenant, category_id, parent_id, path IDs, localized names, aliases, ancestor IDs, taxonomy version, status | PostgreSQL; 2K-node in-process graph; denormalized paths in item documents |
| Derived feature | tenant, entity_id, input hash, model/artifact digest, feature schema, calculated_at, confidence, provenance | PostgreSQL metadata and object storage artifacts; selected fields in OpenSearch/online feature snapshot |
| Ingestion state | tenant, source, entity domain/key, source version, payload hash, event_id, projection_revision, accepted_at, outcome | PostgreSQL unique constraints, inbox/outbox, tombstones and reconciliation checkpoints |
| Behavior aggregate | tenant, time bucket, item/category/query key, impressions/examinations/clicks/carts/net purchases, support, decayed scores, feature version | Hour/day aggregates in PostgreSQL; compact serving snapshots; raw events in object storage |
| Configuration | tenant/scope, immutable revision, parent revision, schema, environment, audit, activation state | PostgreSQL plus signed/hashed compiled artifacts cached in-process |

One retrieval document represents a sellable variant. Different ink colors or capacities get distinct item IDs and share a product_group_id. V1 assumes a bounded number of seller offers per item. If offers are multiple, use nested offers so seller, stock, location, and price predicates apply to the **same offer**; independently matching flattened arrays is incorrect. Choose the best eligible current offer for display. Do not store every seller description or user event in the index. A large marketplace offer fan-out triggers a separate offer projection/index design after measurement, not an unbounded nested array.

Architectural example below uses an optional later image feature. Values and confidences are illustrative; vector bytes are omitted. Production text-vector mapping is a 384-dimensional `knn_vector`, not the descriptive object shown here.

```json
{
  "tenant_id": "tapsi-shop",
  "item_id": "sku-bl77-red",
  "product_group_id": "pentel-bl77",
  "is_deleted": false,
  "title": "Pentel EnerGel BL77",
  "normalized_title": "pentel energel bl77",
  "retrieval_aliases": ["پن‌تل انرژل", "خودکار پن تل"],
  "description": "خودکار ژله‌ای با نوک ۰٫۷ میلی‌متر",
  "identifiers": {"model": "BL77", "gtin": null},
  "brand": {"id": "pentel", "name": "Pentel"},
  "category_ids": ["gel-pens"],
  "category_path_ids": ["stationery", "writing", "pens", "gel-pens"],
  "category_path_labels": ["لوازم تحریر", "نوشت‌افزار", "خودکار", "خودکار ژله‌ای"],
  "predicted_categories": [{"id": "gel-pens", "confidence": 0.96, "model": "product-category-1"}],
  "attributes_keyword": {"tip_mm": "0.7", "ink_type": "gel"},
  "attributes_numeric": {"tip_mm": 0.7},
  "tags": ["نوشت‌افزار"],
  "offers": [{
    "offer_id": "offer-492", "seller_id": "seller-12", "market": "ir",
    "price_amount": 1850000, "currency": "IRR", "availability": "in_stock",
    "source_version": 941, "source_checkpoint": "catalog-partition-4:98413",
    "source_confirmed_at": "2026-09-06T07:30:00Z"
  }],
  "text_embedding": {"stored_inline": true, "dimensions": 384, "model": "text-e5-small-1", "input_hash": "sha256:text-content"},
  "image_embedding_refs": [{"image_id": "img-22", "feature_id": "vision-1:sha256:image", "space": "multilingual-clip-1"}],
  "visual_metadata": [{"attribute": "visible_body_color", "value": "red", "confidence": 0.94, "image_id": "img-22", "model": "vision-1", "source": "image"}],
  "popularity": {"score_7d": 0.24, "support": 520, "as_of": "2026-09-06T07:00:00Z"},
  "behavioral_features": {"snapshot": "behavior-20260906-07", "smoothed_ctr": 0.062},
  "versions": {"product_source": 84, "projection_revision": 1092, "taxonomy": 17, "analyzer": "fa-1", "document_schema": 1},
  "freshness": {"accepted_at": "2026-09-06T07:30:01Z", "indexed_at": "2026-09-06T07:30:03Z", "text_features_at": "2026-09-05T23:00:00Z"}
}
```

Keyword/doc-value fields cover tenant, IDs, availability, currency, market, brand, category ancestry, and allowlisted facet attributes. Numeric/date fields cover price, dimensions, ranking aggregates, and freshness. Text fields have raw/exact and analyzed forms where useful. Store display fields in `_source`; omit vector arrays from normal API responses. Use fixed typed attribute definitions and limits on count/value length; reject uncontrolled dynamic mappings. Description length is capped for indexing and a shorter content recipe feeds embeddings. Sparse business metrics need not be copied into every field variant.

The category tree has a single parent per category in V1; product membership may be multiple. Validate cycles, missing parents, cross-tenant references, and depth limits. Store ancestor paths in documents for efficient subtree filters. Compute descendants in the small graph rather than copying every descendant into every item. Category aliases, keyword lists, embedding references, query associations, and category-level behavioral counts live in category/knowledge tables, not recursively expanded into every document. Reparenting produces a taxonomy revision and a resumable fan-out update. Deletion either reparents affected products under an explicit rule or marks the category inactive; it never silently drops the products.

## 8. Catalog Ingestion

Both APIs and broker consumers call the same internal acceptance routine. That routine authenticates the tenant/source, validates the envelope and schema, deduplicates, applies source ordering, persists accepted domain state, allocates a new internal projection revision, and inserts outbox work in one database transaction. API success is `202 accepted` with a receipt; it means durable acceptance, not immediate search visibility. Consumers acknowledge only after this transaction commits. Track accepted, projected, indexed, visible, derived-pending, rejected, and quarantined states separately.

Recommended event contract, also accepted by the API:

```json
{
  "schema_version": "1.0",
  "event_id": "evt-01842",
  "tenant_id": "tapsi-shop",
  "source": "tapsi-catalog",
  "event_type": "offer.replaced",
  "entity_type": "offer",
  "entity_id": "offer-492",
  "parent_item_id": "sku-bl77-red",
  "source_epoch": "catalog-1",
  "source_version": 941,
  "occurred_at": "2026-09-06T07:30:00Z",
  "trace_id": "trace-921",
  "payload": {"price_amount": 1850000, "currency": "IRR", "availability": "in_stock", "market": "ir", "seller_id": "seller-12"}
}
```

Event families: product replacement/deletion; offer replacement/deletion (including price and stock); category replacement/deletion; image replacement/removal; and source snapshot/coverage checkpoints. An image event contains a controlled media reference and content hash, not an arbitrary executable resource. `product.created` and `product.updated` may remain public aliases for a versioned complete product-domain replacement. API adapters for stock-only or price-only producers must supply per-field/domain sequences or an expected base version; they cannot invent a total source order from arrival time.

Ordering rules are contractual:

1. Domain versions are monotonic per tenant/source/entity/epoch. Do not compare product version 84 with offer version 941. Epoch resets require an explicit rebootstrap; random epoch strings have no numeric ordering.
2. Same event ID with the same hash is an acknowledged duplicate. Same ID or source version with a different payload is a conflict requiring quarantine, never last-writer-wins.
3. A lower domain version is stale. A higher **complete domain replacement** can supersede skipped versions; report gaps for reconciliation. A patch must match its base version or wait/request resynchronization. Never drop an older price patch because a newer, unrelated stock patch happened to arrive first.
4. The service assigns a monotonically increasing `projection_revision` per item under transactional serialization. Product, offer, category, and accepted derived-feature changes all reassemble the latest document and advance this revision. Search workers never independently overwrite a complete document with a stale partial view.
5. Derived inference writes use compare-and-set on input hash and model version. If an image changes while an older job runs, discard the old result. Soft-delete state is checked at publication, preventing worker resurrection.

Keep durable tombstones in PostgreSQL, including source high-water version and deletion revision. In OpenSearch retain an `is_deleted=true` tombstone document until all retry/replay windows have closed; every query filters it out. Do not rely on the engine's short-lived deletion version history, which expires. The engine supports strict external version comparisons; use the internal projection revision with `external` writes, treating an equal already-applied revision as an idempotent retry after verifying its identity. Avoid casual use of `external_gte`. [OpenSearch external versioning](https://docs.opensearch.org/latest/api-reference/document-apis/index-document/), [delete version retention](https://docs.opensearch.org/latest/api-reference/document-apis/delete-document/).

Use keyed work ordering by item where possible; PostgreSQL serialization and revisions remain the correctness mechanism across transports. Kafka offers replayable partition offsets; outbox publication is at least once. A publisher crash after sending but before marking completion produces a harmless duplicate. API ingestion can continue during a Kafka outage because accepted changes and work remain durable in PostgreSQL; the indexer can drain the same durable work directly under leases. Consumers still enforce idempotency, so enabling this fallback cannot double-apply changes.

Retries use exponential backoff with jitter, a capped attempt count, per-entity isolation, and a quarantine/dead-letter record containing reason and receipt. Poison data must not block a whole partition indefinitely. Disk/backlog limits trigger ingestion throttling before accepting data that cannot be durably retained. Pending accepts are never silently expired. Reconciliation consumes producer snapshots/checksums, compares entity versions/counts/deletion manifests, and requests missing updates through the public contract. Suggested cadence: targeted gap checks continuously; incremental reconciliation hourly; a full inventory/version audit daily, tuned to update volume.

A source heartbeat must assert coverage through a specific change-stream checkpoint, including deletes; an unqualified 'I am alive' ping cannot make stale offer data fresh. If the producer cannot supply this guarantee, use an upstream bulk validation endpoint for requested offers or return explicit freshness uncertainty after the hard bound. Do not make every ordinary query synchronously fetch the customer database.

## 9. Indexing Architecture

Incremental work is assembled from the current canonical projection, analyzed, enriched with available valid derived features, and bulk-written using its projection revision. Missing embeddings do not delay lexical visibility. Batch sizes are bounded by bytes and count; tune initially around 250–1,000 documents/bulk, with separate priority lanes for stock/deletion, normal metadata, and low-priority backfills. Coalesce repeated changes for the same item for at most one second under the offer freshness target. Acknowledged indexing is distinct from search refresh visibility; maintain refresh-confirmed progress watermarks, not just broker consumed offsets.

Source-watermark tracking must represent a **contiguous completed prefix per partition**, with holes retained. An unordered maximum offset is not proof of freshness. If source domains share an index document, the document retains each source version as well as the internal projection revision. Visibility probes compare selected known versions through search. Publish effective stale age from producer coverage through accepted/projected/index-visible checkpoints; refresh time alone cannot identify upstream lag.

OpenSearch document updates can rewrite document/vector index structures; frequent price/stock changes therefore cost more than a tiny scalar database update. Limit included offer fields, coalesce safely, and benchmark realistic update rates while serving. Initially accept this cost to keep a single retrieval engine. If updates cause sustained merge pressure or freshness/latency misses at measured loads, first tune bulk/refresh settings and isolate indexer CPU; then consider separating volatile offers or vector retrieval behind the existing interfaces. Do not claim Redis hydration solves candidate completeness.

Full builds use blue/green generations such as `tapsi-items-g0001` and `g0002`. A release manifest pins document schema, analyzer/normalizer, taxonomy basis, embedding model/dimension/content recipe, query model artifact, and compatible ranking/config versions. The serving request pins a physical generation from this manifest; an alias is an operational pointer, not permission to mix a new query encoder with an old vector index.

Rebuild protocol:

1. Register a new generation and a replay starting checkpoint before the snapshot. Export a consistent service-owned catalog snapshot, or an upstream export with a documented high-water mark. Keep enough event/outbox history to cover the build and rollback window.
2. Bulk-load the snapshot with stored projection revisions and checkpoint completed ranges. Workers resume from durable checkpoints, avoiding duplicate GPU work with content-addressed embeddings. Use separate resource quotas so reindexing cannot exhaust serving nodes.
3. Replay changes from the captured checkpoint into the new generation. A replay older than the snapshot is harmless because projection revisions and tombstones reject stale writes. If no consistent snapshot exists, require a validated snapshot-plus-change protocol or pause ingestion briefly at the source boundary; an arbitrary export plus latest events is not a correctness proof.
4. Continue feeding both generations, using each generation's analyzer and model pipeline. Compare counts, missing/deleted IDs, per-domain version checksums, partition watermarks, facet correctness, golden queries, and offline relevance. Warm query/model caches and ANN pages at a controlled rate.
5. Verify fresh coverage and model completeness, then atomically publish a compatible serving manifest. Swap engine aliases in one alias operation for operational tools. Requests already holding the old manifest finish on the old generation; do not demand a cross-system atomic transaction between config and aliases.
6. Canary the new generation, then route all new requests. Keep the old generation current for an initial 48-hour rollback window and until live cursor TTLs expire. Roll back by republishing the old manifest; if the old generation fell behind, catch it up before returning traffic. Release old data only after audited checks and retention approval.

Budget for both generations, replicas, temporary segments, snapshot storage, and potentially both query-model artifacts. Embedding migrations never compare cross-version vectors. Analyzer changes require rebuilds; query-time weight/knowledge changes generally do not. Category prediction, rankers, and vision features follow the same model manifest/canary/rollback rules, although a ranker-only migration need not reindex.

## 10. Query Understanding

A typed query plan separates raw input, safe normalization, alternative interpretations, explicit filters, inferred soft constraints, entities, intent, language/script evidence, category candidates, and confidence. The plan records rule/model versions and transformations. It is usable without an LLM.

Processing order matters:

1. Authenticate and apply limits: initially ≤256 Unicode characters, ≤32 meaningful tokens, bounded filter/facet count. Reject excessive bodies and pathological inputs; offer a structured error rather than silently truncating a model identifier. Keep the original query for authorized short-retention debugging.
2. Decode Unicode, normalize safe character variants and whitespace, remove forbidden controls from retrieval text, and retain a reversible transformation record. Detect protected spans such as model codes, units, decimals, hyphenated standards, quoted phrases, and brand names before aggressive changes.
3. Segment mixed scripts; identify exact SKUs/GTINs, brands, known product phrases, and typed attribute/unit expressions. Parse explicit structured filters directly. Explicit natural-language constraints require high-confidence parsing; ambiguities remain exposed interpretations.
4. Classify intent with rules and statistics: identifier lookup, product/category search, attribute search, informational/unsupported, empty/browse, or ambiguous. Predict categories from this safe representation, using locally loaded models.
5. Build the original lexical plan plus approved contextual aliases. Generate bounded alternatives for corrections, keyboard layout, morphology, and transliteration; select at most two high-value alternatives. A correction candidate needs catalog/query vocabulary support and must preserve protected entities/numbers.
6. Embed the safe query representation, including high-confidence canonical brand aliases where evaluated. Do not concatenate every speculative synonym into the embedding. Dispatch retrieval under a common deadline.
7. Use returned evidence to decide whether one bounded fallback round is warranted. Preserve the original query in the response, and expose any applied correction.

An allowlisted parser handles colors, dimensions, units, negation, category, brand, and simple budget phrases. For "black wireless mechanical keyboard under X", extract product type and attributes only when recognized in that category schema. An unknown X or missing currency prompts clarification. The platform promises structured search, not general natural-language reasoning. Unsupported clauses are returned in `unparsed_constraints` instead of quietly ignored.

## 11. Persian Search Architecture

Use a versioned shared normalization specification and fixtures for both ingestion and query processing. OpenSearch provides Persian and Arabic normalization components, decimal-digit handling, and a Persian analyzer. Customize the field analyzers because broad default stopword removal and normalization may damage ecommerce identifiers and short phrases. NFC/ICU capabilities are available; ICU requires its plugin and a matched engine/plugin version. [Persian analyzer](https://docs.opensearch.org/latest/analyzers/language-analyzers/persian/), [ICU normalization](https://docs.opensearch.org/latest/analyzers/character-filters/icu-normalization/).

| Problem | Primary representation | Controlled alternative / safeguard |
|---|---|---|
| ي/ی and ك/ک | Canonical Persian ی and ک in shared normalized text | Raw display/identifier field retained; engine token normalizers must produce equivalent query/document tokens even if their internal canonical character differs. |
| Persian/Arabic/Latin digits | Convert digit values to ASCII for matching and typed parsing | Preserve raw string; decimal separator, thousands separator, magnitude and unit remain semantic. `۱۲۸GB` must not match `256GB` through normalization. |
| Unicode / copy-paste controls | NFC; normalize NBSP/whitespace; remove bidi formatting controls from retrieval text | Do not blanket NFKC/case-fold exact identifiers. Add a compatibility-folded recall field only after fixtures establish safe behavior. Escape controls in logs. |
| ZWNJ / نیم‌فاصله | Preserve canonical display; main tokenization treats ZWNJ as a word boundary | Add a compact compound alternative for known forms so `نوشت‌افزار`, `نوشت افزار`, `نوشتافزار` meet. Do not join every whitespace boundary globally. |
| Punctuation | Normalize quotation/dash variants; tokenize sentence punctuation | Protect `USB-C`, `C++`, `A52`, `0.7`, `20W`, `S24+`, and negative phrases; retain exact/compact identifier fields. |
| Arabic marks/tatweel | Remove decorative marks in a recall representation | Keep raw and strict forms; no indiscriminate merging of distinct letters or category terms. |
| Mixed Persian/English | Per-token script handling, lowercase Latin lexical fields | Preserve case-sensitive exact codes if catalog declares them; avoid English stemming of model/brand tokens. |
| Transliteration / Finglish | Curated brand/product aliases, e.g. `Pentel`, `پن تل`, approved spelling variants | Vocabulary-constrained transliteration candidates. Generic transliteration is ambiguous; keep original English/Finglish path and demand evidence. |
| Keyboard-layout mistakes | Map plausible keyboard sequences only as alternatives | Require substantial improvement in dictionary/entity coverage and calibrated correction confidence; never rewrite a valid model code. |
| Repeated characters / garbage | Detect implausible repetitions and non-content spans | Collapse only an alternative token, retaining valid brand words and codes; completely nonsensical input can remain unanswerable. |
| Typos | Edit distance 1 for plausible ≥4-character words | At most distance 2 for ≥7-character words in a fallback with sufficient support. Start with ≤20 expansions/token and two suspect tokens; tune on Persian fixtures. No fuzzy numbers/SKUs/short brands by default. |
| Plural / morphology | Conservative suffix alternatives such as category-appropriate ها/های forms | No universal aggressive stemming; retain full tokens, curated exceptions, and phrase meaning. |
| Abbreviations / colloquial words | Reviewed scoped vocabulary, unit and ecommerce phrase dictionaries | Low-confidence inferred mappings are boosts/suggestions; don't turn brand names into generic product classes. |

Maintain the knowledge layer in the control plane with rule ID, direction, equivalent/expansion/exclusion type, scope, locale, confidence, owner, provenance, review state, activation interval, and revision. For example `USB-C`, `Type-C`, `تایپ سی` may map to a canonical connector concept. `mobile`, `گوشی`, `تلفن همراه` is scoped to phone intent; `airpods` must not automatically mean all wireless headphones, because a brand-specific request is different.

V1 compiles reviewed multiword aliases into bounded phrase/entity query clauses so updates can activate with a config snapshot. It does not need to distribute mutable synonym files to every search node. If engine-side synonym analysis is later chosen, use query-time graph-aware handling for multiword aliases and test rollout compatibility; token graphs are meaningful for query phrase relationships. [OpenSearch synonym graph filter](https://docs.opensearch.org/latest/analyzers/token-filters/synonym-graph/).

Manual curation starts the dictionary. Reformulation and click/purchase pairs later suggest additions; ML suggestions enter a review queue. Validate expansions against a negative-query suite, prevent rule cycles and combinatorial fan-out, and version every release. Exclusion mappings encode contextual disambiguation or explicit user negation; they cannot become global product suppression by accident. Index-time word/analyzer changes require rebuilding; query-time knowledge changes use a new configuration/cache namespace.

Correction policy initially requires an estimated correct-interpretation probability ≥0.90 and a ≥0.15 advantage over the original for automatic replacement; these are calibration targets, not universal model-score thresholds. Between those bounds show "did you mean" or merge a limited alternative with provenance. Until enough labels exist, only reviewed equivalences auto-apply; statistical corrections remain suggestions. Report destructive correction rate on valid-query controls, not only recovery on intentionally misspelled queries.

## 12. Lexical Retrieval

Use OpenSearch/Lucene inverted indexes and BM25 with field-aware query boosts. Start with an exact identifier path, a high-precision title/brand/phrase path, and a broader analyzed title/category/attribute path. Require meaningful query-term coverage for multiword queries and allow only a measured relaxation in fallback. Phrase and brand/entity agreement are separate signals, not just duplicate copies of the same boosted text.

Initial **tuning values**, all config controlled:

| Field / signal | Relative weight / policy |
|---|---|
| Exact item/model/GTIN | Dedicated intent path; protected exact match, no fuzzy mutation |
| title / normalized title | 5.0; avoid counting identical raw and normalized matches twice |
| phrase match | Additive relevance evidence within bounded query scoring |
| brand canonical/approved alias | 3.0 when brand intent exists |
| structured searchable attributes | 3.0; explicit filters remain hard constraints |
| assigned category label/ancestry | 2.0; avoid broad ancestor text dominating |
| curated keywords/tags | 1.5 |
| description | 0.5; long seller text cannot dominate short exact titles |
| seller text | 0 by default; keyword seller filter supported |
| image-derived labels | Separate provenance/weight, off until validated |

Do not adopt BM25F by name if merely using field boosts. Begin with the engine's BM25 baseline and measured boosts; tune BM25 length normalization only on evidence. Explanations identify matching fields and query clauses.

Autocomplete is a separate endpoint and query profile: a small curated suggestion/title-prefix index with edge n-grams or completion, minimum useful prefix length, and aggressive expansion limits. Avoid full description n-grams and leading wildcard scans over 2M documents. Prefix/fuzzy expansion can become expensive, so cap terms/candidates and reserve it for suitable queries. [OpenSearch autocomplete trade-offs](https://docs.opensearch.org/latest/search-plugins/searching-data/autocomplete/).

Default lexical top-K is 300 item IDs with compact match evidence, after tenant, deletion, catalog-policy, and explicit structured filters. Facets come from a separately scoped engine aggregation over the defined lexical match set, not a pretend count of all semantic neighbors. Disjunctive facets deliberately remove their own facet filter while retaining other hard constraints; label whether counts are approximate and what data snapshot they represent.

## 13. Semantic Retrieval

Start with self-hosted `intfloat/multilingual-e5-small`, 384 dimensions, as the specific model to benchmark and adopt only if it clears Persian relevance and CPU gates. It uses `query:` and `passage:` prefixes, normalized embeddings, and a bounded input length; the model card describes multilingual coverage and warns about weaker low-resource performance. These are reasons to test Persian ecommerce, not assume it works well. Export a pinned artifact to ONNX Runtime, compare FP32 with calibrated INT8 on the target CPU, and validate ranking drift before quantization rollout. [Model card](https://huggingface.co/intfloat/multilingual-e5-small).

Document text recipe: canonical title, brand, compact assigned category labels, curated attributes, and a bounded useful description. Exclude price, stock counts, boilerplate, seller SEO repetition, and behavioral scores; those change independently and should not trigger embeddings. Truncate predictably by field priority, retaining product identifiers and key attributes. Deduplicate jobs by content hash plus model/tokenizer/recipe revision. Keep original English model names beside Persian labels to improve cross-script alignment.

The CPU query pool runs outside the async event loop, with fixed thread counts, a short bounded queue, optional microbatches only when they fit the latency budget, warmed models, and deadline cancellation. Cache embeddings by tenant policy, safe normalized query, locale, interpretation/normalizer revision, exact model digest, and content recipe. Approved identical query representations can share embeddings; approximate semantic cache reuse is disabled initially because nearby vectors may differ in color, negation, or model number.

Store one text vector per item in the same generation as its lexical document. Use Lucene HNSW with cosine similarity on normalized vectors, beginning with graph parameters such as M=16 and construction effort=128, verified against the pinned engine's supported controls. Runtime search effort is engine-specific: benchmark supported query candidate/oversampling parameters instead of assuming another backend's `ef_search` semantics apply. Start with 150 returned semantic candidates. For narrow filter subsets, benchmark exact vector scoring versus filtered ANN; exact scoring over millions is forbidden.

ANN retrieval must apply mandatory tenant, deletion, explicit category, offer, and attribute predicates inside retrieval where supported, followed by final current-state validation. Postfiltering only 150 global neighbors can destroy recall under restrictive filters. Measure Recall@K against exact search on representative subsets and filter selectivities. Missing or incompatible vectors cause lexical-only results for those items; report embedding coverage by category and age.

Do not train a new embedding model in V1. Later alternatives are evaluated through the same interface against latency, memory, language quality, and license requirements. Query and document encoders share one embedding space/version. A model migration creates a new generation or explicitly separate versioned field; never silently mix dimensions or use cosine similarity across models.

## 14. Hybrid Candidate Generation

Run lexical retrieval and the query-embedding→ANN branch in parallel under an absolute request deadline. Exact identifiers may skip semantic work. Candidate-cache hits bypass both branches but retain source evidence and require eligibility/freshness checks. The default miss retrieves lexical 300 plus semantic 150, deduplicates by item ID (≤450), and retains exact identifiers before truncating to at most 300 scoring candidates. A later visual branch returns up to 100 candidates within the same bounded total budget; it does not grow every downstream stage unboundedly.

Fuse candidate ranks with weighted Reciprocal Rank Fusion initially: `F(d) = Σ_g w_g / (60 + rank_g(d))`, absent branches contributing zero. Start lexical weight 1.0, text semantic 0.7, visual 0 until enabled; tune against judgments. RRF avoids directly adding unrelated BM25 and cosine scales. RRF score is neither a relevance probability nor sufficient evidence that a top ANN neighbor is relevant. Preserve each branch's raw score, rank, matching terms/entities, and model version for later ranking/confidence.

The query plan first applies hard constraints to each generator. After fusion, validate item/offer state, collect cheap relevance evidence, and reject contradictions. The ranker operates on that bounded eligible set. Inferred category boosts influence order; low-confidence category guesses never restrict every generator. A configured related-category branch always keeps the user's explicit category constraint unless the user chooses a visibly suggested broader search.

Fallback is **one budgeted second round**, not eight sequential network searches:

| Level | Action | Trust / stopping rule |
|---|---|---|
| 0 | Safe normalization, approved aliases, normal lexical+semantic | Stop if sufficient relevant candidates exist; a small result set can still be excellent. |
| 1 | Up to two plausible typo/layout/compound alternatives and contextual synonym expansions, batched into bounded queries | Original retained; reject identifier/number changes and unsupported expansions. |
| 2 | Remove inferred category preference; expand parent/child or related subtree and semantic search effort within configured caps | Never drop explicit budget, exclusion, availability, tenant, or user category filters. |
| 3 | Optional validated visual branch or a broader *suggestion* | Run only when enabled and time remains; do not consume the full latency budget to avoid an honest empty result. |
| Stop | Return trustworthy subset or clarification/no-match state | No evidence threshold met, alternatives disagree, remaining time insufficient, or quality would regress. |

In practice select the most promising Level 1–3 action from evidence; do not run all levels. Permit one extra retrieval only if roughly 100–120 ms remain; otherwise return safe results with suggested alternatives. Optional branches can be disabled immediately. User hard constraints never relax automatically.

Relevance confidence is separate from interpretation confidence and completeness/freshness. For each candidate estimate `P(human relevance grade >= 2 | term coverage, exact entities, phrase evidence, attribute contradictions, lexical/semantic agreement, calibrated similarity, correction confidence, category agreement)`. Train a small calibrated logistic model when labels exist; until then use an auditable ordinal rule gate and return `confidence_kind=heuristic`, not an unearned probability. Calibrate per query family where enough data exist, and validate with reliability plots, Brier score and unanswerable-query false acceptance. Popularity, stock, and user affinity cannot create relevance confidence.

Proposed calibrated decision policy: accept candidates with probability ≥0.65; require ≥0.80 plus adequate key-constraint evidence for a high-confidence top answer. Values must be tuned to judged precision. Answer confidence summarizes eligible top evidence and interpretation agreement; it is not the maximum cosine score. A meaningful query with no available item is `no_match`; nonsense or conflicting interpretations is `clarification_required`; a timed-out backend is `unavailable`/`partial`, not low relevance.

## 15. Category Intelligence

Implement **both** product-side and query-side predictors through distinct versioned interfaces. They share the taxonomy and training pipeline, not necessarily identical models.

Product-side V1 starts with rules/brand-attribute cues and a regularized linear classifier over word/character TF-IDF features trained on catalog-assigned categories. This is CPU-efficient and useful when labels are adequate. Compare it with cosine similarity to category prototypes formed from labeled product embeddings; use whichever adds measured value, or combine confidence-calibrated signals. Handle severe class imbalance with hierarchy-aware evaluation, per-class support thresholds, and parent fallback. Later supervised embedding-based models or image features are additions, not prerequisites.

Store predicted top three categories/path IDs, confidence, model/taxonomy version, input hash, and provenance separately from `assigned_category`. A high-confidence disagreement creates an admin review suggestion; it does not overwrite the supplied category. If no catalog category exists, a tenant policy may assign a *provisional search category* with a confidence threshold and clear provenance, while the original remains null. Retrain on reviewed/catalog labels and monitor mislabeled training data.

Query-side prediction begins with phrase/alias rules and category keyword/prototype similarity, followed by a small query classifier when judged/query-click evidence is sufficient. Keep inference in-process; reuse the query embedding if available rather than requiring a second neural model. Category embeddings are 2K small vectors that fit in memory, so no separate category-vector database is needed. A category model outage simply removes the boost.

| Setting | Initial policy |
|---|---|
| enabled / max candidates | true / 3 where model data exists; rules-only otherwise |
| category ranking | Medium/high baseline evidence or calibrated confidence ≥0.70; confident category matches precede modifier-only matches, with lexical relevance inside each group. Coherent taxonomy branches may represent one type intent. Legacy soft contexts retain their ≤0.10 contribution. |
| hard predicted filter | Disabled by default; explicit user category filters always apply |
| optional hard-filter threshold | At least 0.98 **and** validated slice precision/recall; still retain an unfiltered lexical recall branch for inferred intent |
| ancestor expansion | Usually include the predicted subtree's parent for fallback, depth ≤1 |
| child expansion | Descendants of a predicted parent through ancestry filters, bounded by taxonomy |
| sibling expansion | Off by default; suggested/soft fallback only, top two related siblings |
| unavailable / uncertain | No prediction boost/filter; lexical+semantic continue |

The 0.98 number alone is insufficient: use calibrated held-out evidence, ambiguous-query controls, and a recall budget. If narrow retrieval has too few relevant items, remove inferred constraints before broad semantic expansion. Track product macro-F1, hierarchical distance, top-three recall, query category precision/recall, coverage, and calibration by category. Parent predictions are often more useful than false precision among 2K leaves.

## 16. Ranking Pipeline

| Stage | Size | Work and cost policy |
|---|---|---|
| Retrieval | 300 lexical + 150 semantic (later visual ≤100) | Index lookup/ANN; no model across the catalog during a request |
| Fusion and relevance evidence | ≤450 unique normally, capped to 300 | RRF plus exact/phrase/entity evidence; compact fields only |
| Eligibility and cheap ranking | ≤300 | Bulk current offer/feature lookup; vectorized/compiled numeric scoring, typed constraints, no N+1 RPC |
| Behavior/context/user adjustments | Top 100 | Smoothed time-decayed features, local session/profile snapshot, bounded boosts |
| Optional LTR | Top 100 | Small tree ranker in CPU process; only after feature logging and evaluation |
| Optional cross-encoder | Top 20–40 | Off by default; permit only if measured latency/quality trade-off wins; shed first under pressure |
| Grouping/diversity and final display | Default 20, API maximum 100 | Keep desired variants, cap excessive near-duplicates, hydrate/check selected offers and serialize |

V1 scoring uses explicit evidence tiers rather than a universal sum of raw scores. First reject hard-filter violations, deleted/banned items, and clear attribute/category contradictions. Exact identifier matches occupy a protected tier for identifier intent. Other candidates must pass a relevance gate. Within the same tier, calculate a normalized base-relevance score from configurable lexical evidence, calibrated semantic evidence, attribute/phrase agreement, and bounded category evidence. Initial relative weights (to tune) are lexical 0.55, semantic 0.25, attribute/phrase 0.10, category 0.10. If semantics are unavailable, use the lexical profile and its own thresholds; do not penalize all results by dropping a feature to zero without renormalization.

Add bounded signed contributions only within a relevant tier: global behavior ±0.08, freshness/context ±0.03, optional personalization ±0.05, curated merchandising ±0.03 on a 0–1 base scale. Missing behavior/profile contributes neutral zero. Caps are safe starting proposals, with a final combined adjustment cap ±0.12. A minimum relevance floor, protected exact-match tier, contradiction gates, and constrained near-tie movement together prevent popularity from defeating obvious relevance. Do not rely only on one numerical cap if base-score calibration changes. Paid placement, if ever added, needs an explicit separate labeled policy; it is off.

Use item ID as deterministic tie-breaker and record all feature/weight versions. A debug response identifies each tier, raw field evidence, normalized relevance components, behavior support/decay, user contribution, rule ID, penalties, final score, branch omissions, and eligibility removals. This is an auditable additive explanation for V1; a future tree ranker exposes features and model attribution without pretending BM25 is the entire final score. Engine `_explain` is sampled/admin-only because it adds cost.

Deduplicate at sellable-item ID across branches, then group by product_group_id for presentation. A red-item query must retain the red variant when a family also contains blue. Diversification starts with configurable group/seller caps and small near-tie adjustments; semantic MMR is postponed until there is evidence it helps broad exploratory queries. Do not diversify away an exact requested SKU. Pagination pins ranking inputs as described in the API chapter.

**Worked request — `خودکار قرمز پنثل`.** These are synthetic catalog examples and scores, not observed Tapsi products. The catalog has A: red Pentel pen with structured ink-color red; B: a Pentel BL77 whose title lacks color but a verified variant-specific image supplies red appearance; C: red pen of another brand; D: blue Pentel pen; E: red tablet stylus. A body color alone does not prove ink color, so B needs clarification of the color concept or adequate additional evidence before an explicit ink-color filter can match it.

1. The API resolves tenant, market/currency, safe config `fa-1/rank-1`, and request ID. The anonymous request works with no identity/profile.
2. Normalize script variants/ZWNJ if present; this actual input needs no digit conversion. Extract `خودکار` as pen concept and `قرمز` as red. `پنثل` is not silently treated as an existing brand. A curated/validated spelling candidate proposes Pentel/`پن تل`/`پنتل`, retaining the original token.
3. Assuming catalog vocabulary and context give the correction high confidence, expose `interpreted_query=خودکار قرمز پن تل` and its reason. Query category prediction proposes pens/gel pens, say 0.93 calibrated confidence, as a soft boost. Color from free text is `color=red` with provenance; the caller can confirm `ink_color=red` as a hard filter.
4. A cache miss starts lexical 300 and semantic 150 in parallel. Lexical retrieves A and C by product type/color, A/B/D through approved Pentel aliases; semantic helps B despite a short English title. When enabled, the aligned visual branch or indexed visual metadata adds B, with source/confidence recorded. E does not become relevant merely because it is red.
5. Fusion joins IDs and evidence; current offer filters remove unavailable/budget-violating offers. Ranker rejects D for an explicit red requirement and E for wrong product type. C remains a lower-tier alternative only if brand was inferred, not an explicit brand filter.
6. Illustrative scores: A base 0.92 + behavior 0.03 = 0.95; B base 0.88 + behavior 0.04 = 0.92; C base 0.68 + behavior 0.06 = 0.74. B's red evidence is lower-confidence than A's catalog attribute. If visual evidence is unavailable, B may remain a weaker text match or be absent; textual search still works.
7. A known user who recently chose EnerGel can receive a bounded +0.04 for B: B 0.96 versus A 0.95. This is permitted near-tie reranking among relevant products. No history means no adjustment; C cannot jump above A solely through popularity or preference. Long-term blue preference never overrides the red query.
8. Return structured products, matched features, applied correction, categories/facets, answer confidence, offer freshness, and a signed result token. Admin debug shows the numeric decomposition; public output contains only the safe explanation fields. If no red item is trustworthy, return fewer results and clarification rather than making up a match.

**Low-confidence request — `ززژ ۱۲ ؟؟`.** Safe normalization yields repeated rare letters plus `12`; preserve the number. Token vocabulary coverage is weak, no supported model identifier is found, and category predictions disagree. Try at most the supported layout/correction alternatives; none passes the correction gate. A normal ANN query may still return neighbors, but no lexical/entity evidence and low calibrated relevance prevent treating neighbor rank one as a good answer. Suppose the highest relevance estimate is 0.18 and alternatives remain below 0.30: stop, return `clarification_required` with no primary results, reason `unrecognized_intent`, and safe suggestions to specify a product type or model. These numbers are illustrative outputs of a future calibrated model; rules-only V1 returns ordinal `low` with `confidence_kind=heuristic`. Do not invent category options from pure noise. For meaningful but ambiguous `قلم`, provide supported category candidates such as writing pen, drawing tool, and tablet stylus with evidence and facets. The agent receives this structured ambiguity through Section 23, not HTML.
