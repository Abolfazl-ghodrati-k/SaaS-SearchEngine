## 17. Behavioral Learning

Behavior improves an already relevant result set. It does not create catalog truth, prove relevance, or justify admitting an otherwise irrelevant product. Start with reliable collection and hourly aggregates; activate a bounded behavioral boost only after logging quality and offline relevance pass their gates. Learning-to-rank is a later consumer of the same versioned evidence.

### 17.1 Event contract and ownership

Use a versioned `BehaviorEvent` envelope independent of HTTP or Kafka. Every envelope has `schema_version`, `event_id`, authenticated `tenant_id`, `event_type`, `occurred_at`, `received_at`, `producer`, `producer_version`, and `consent_scope`. IDs are opaque, and times are UTC RFC 3339. The collector supplies receipt time and authenticated tenant identity; client claims cannot replace these. Retries reuse the event ID. Deduplication uses `(tenant_id, event_id)` and the documented replay window, while order-line outcomes have additional business keys so a retried purchase under a new event ID does not double-count revenue.

| Group | Fields and meaning |
|---|---|
| Search association | `search_request_id`, `search_session_id`, optional `parent_search_request_id`, `query_raw_redacted`, `query_normalized`, `query_fingerprint`, `normalizer_version`, `query_interpretation_id` |
| Identity | Optional tenant-scoped `subject_token`, `identity_epoch`, short-lived `anonymous_session_token`; no phone number, email, address, account name, or raw customer primary key |
| Presentation | `result_set_id`, `impression_id`, `item_id`, `product_group_id`, `offer_id`, absolute one-based `rank`, `page_rank`, `page_number` or cursor generation, `layout`, `surface`, `visible_fraction`, `visible_duration_ms`, `sponsored` |
| Reproducibility | `config_version`, `ranking_version`, `feature_snapshot_version`, `index_generation`, `experiment_id`, `variant`, `assignment_unit`, optional exploration policy and assignment probability |
| Context | Language, device class, application version, coarse market/region required for availability, explicit category context, detected category IDs/confidences; never precise location by default |
| Offer state at presentation | Integer `price_minor`, `currency`, `availability`, `offer_source_version`, `offer_verified_through`, eligibility state and selected seller; copy from the issued result snapshot rather than a later catalog lookup |
| Actions | `action_id`, `dwell_ms`, `quantity`, integer `line_value_minor`, currency, opaque order/order-line attribution token, `previous_search_request_id`, `next_query_fingerprint`, optional cancellation/return reason class |
| Data quality | Client clock offset estimate, `sampling_probability`, collection completeness, bot score class, producer trust class, join status, attribution-rule version |

`event_type` includes `search_requested`, `search_served`, `result_impression`, `result_click`, `product_dwell`, `cart_add`, `cart_remove`, `wishlist_add`, `wishlist_remove`, `purchase`, `purchase_cancelled`, `purchase_returned`, `query_reformulated`, `search_repeated`, `category_navigated`, and `session_ended`. Derive `zero_click_search`, `search_abandoned`, and `skipped_result` in aggregation; clients cannot reliably know these at search response time.

An architectural example of a click contract follows. Fields not applicable to the action are omitted; an absent value is different from a measured zero.

```json
{
  "schema_version": "behavior.v1",
  "event_id": "evt_01J_example",
  "event_type": "result_click",
  "tenant_id": "tapsi-shop",
  "occurred_at": "2026-09-06T09:15:02.140Z",
  "received_at": "2026-09-06T09:15:02.230Z",
  "producer": "shop-web",
  "search_request_id": "sr_7ea",
  "search_session_id": "ss_d28",
  "anonymous_session_token": "anon_opaque",
  "consent_scope": "anonymous_analytics",
  "query_normalized": "خودکار قرمز پنثل",
  "normalizer_version": "fa-norm-3",
  "result_set_id": "rs_942",
  "impression_id": "imp_813",
  "item_id": "pen-bl77-red",
  "product_group_id": "pen-bl77",
  "offer_id": "offer_42",
  "rank": 4,
  "page_rank": 4,
  "layout": "mobile-list-v2",
  "price_minor": 850000,
  "currency": "IRR",
  "availability": "in_stock",
  "offer_source_version": 831,
  "config_version": "cfg_104",
  "ranking_version": "rank_rules_4",
  "index_generation": "items_20260904_2",
  "sampling_probability": 1.0
}
```

Use one document per sellable variant throughout these contracts. Preserve `product_group_id` so training and metrics can aggregate related variants without confusing a red pen impression with a blue pen purchase. Where several sellers exist, price, inventory, seller filters, impressions, and purchases refer to the same selected offer.

An impression means the client measured visibility, initially at least 50% of a result for 500 ms, with the threshold versioned by surface. `search_served` records what the server returned and is not a substitute for exposure. A click may arrive before its batched impression; join with a grace window rather than rejecting valid late evidence. Bind click/impression fields to a signed result token to detect fabricated products, prices, positions, and tenant IDs. The token improves integrity but does not make browser behavior trusted. Accept purchase and cancellation facts only from the authenticated commerce backend. Client purchases remain untrusted diagnostics.

### 17.2 Collection, processing, and storage

The asynchronous collector validates batches, applies quotas, and acknowledges durable acceptance only after a Kafka acknowledgement under the configured replicated durability policy. During broker failure return a retryable status; the SDK retains a bounded local retry buffer. Search responses never wait for the behavior collector. Server-side search audit events use a bounded asynchronous buffer: overflow produces a measurable telemetry-loss counter, never an unbounded memory queue. This means analytics completeness must be monitored; claims of exactly-once end-to-end browser telemetry are inappropriate.

Kafka stores a replayable transport log; append raw validated events to compressed Parquet in self-hosted object storage partitioned by tenant/date/hour. Keep producer Kafka offsets and object manifests so replay and file compaction do not duplicate rows. A Python batch worker reads hourly windows, deduplicates IDs, joins impressions/actions, excludes bots, builds session facts, and publishes versioned aggregate snapshots transactionally to PostgreSQL. DuckDB can execute bounded Parquet aggregation inside the worker when appropriate; it is a batch library here, not a new always-on analytics service. Serving uses compact in-process snapshots and optional Redis caches; search does not join raw events or scan analytical tables.

| Derived table or snapshot | Key | Main values / starting cadence |
|---|---|---|
| Item behavior | Tenant, item, time bucket | Visible impressions, clicks, carts, verified purchases, quantities, net returns; hourly |
| Query-item behavior | Tenant, query fingerprint, item, locale | Eligible exposure and actions, propensity metadata, support count; hourly, only supported pairs |
| Category-item behavior | Tenant, category, item | Category-conditioned tendencies and trends; hourly/daily |
| Query/session outcomes | Tenant, query fingerprint, date, treatment | Zero results, zero clicks, reformulation, successful sessions, latency and evidence completeness |
| Serving feature snapshot | Tenant, feature version, item or supported pair | Smoothed/clipped/decayed features, `generated_at`, source watermark, confidence and support |
| Training manifest | Tenant, dataset version | Input partitions, consent/deletion epoch, attribution definition, feature times, label maturity window, transformations, judgment-set version |

Do not retain every query-item pair forever. Begin with minimum support of 50 measured impressions from at least 20 distinct sessions within 28 days, tune with data, and retain only active supported pairs. Rare queries fall back to category and item priors. If daily scan time exceeds the hourly publication budget or analysts require continuous large arbitrary queries, evaluate ClickHouse then; V1 does not need another stateful cluster for this volume.

### 17.3 Position bias, labels, and bounded influence

Raw CTR is confounded by position, interface, eligibility, price, brand familiarity, presentation, and the current ranker. Record all of these available factors. Estimate examination propensity by rank and surface using a small, reviewed exploration treatment: for example, random adjacent swaps among similarly relevant organic results on 0.5–1% of eligible sessions. Never swap blocked products or bypass explicit constraints. Log actual assignment probabilities and keep a baseline holdout. Until this experiment has adequate support, use position-stratified reporting and conservative smoothed behavior; do not advertise fully unbiased learned relevance.

For offline counterfactual learning, a clicked label can receive weight `min(w_max, 1 / max(p_examination, p_min))`; begin testing `w_max = 10`, with effective sample-size and variance checks. Use self-normalized estimators where appropriate and evaluate propensity sensitivity; clipping trades variance for bias. Never divide by the numeric rank. The propensity model corrects a specified observation mechanism, not every source of selection bias, and counterfactual evaluation needs overlap between logging and proposed ranking policies. This follows the counterfactual learning framework of [Joachims, Swaminathan, and Schnabel](https://arxiv.org/abs/1608.04468).

Start production features with Bayesian-smoothed, surface/position-aware rates and support-dependent shrinkage toward category priors. Use independent signals for purchases per eligible impression, cart actions, and recent trends rather than a single opaque popularity number. Dwell is clipped and ignores background tabs; a long open tab does not prove satisfaction. An unclicked result is only a weak negative if likely examined, and returns may reflect fulfillment problems rather than relevance. Maintain gross and cancellation/return-adjusted outcome counts separately. Purchase quantity and monetary value are clipped per session/order to prevent one wholesale transaction from dominating.

Decay can use `weight(age) = 2^(-age / half_life)`: initial candidate half-lives are 7 days for clicks/carts, 28 days for purchases, and 2 days for trends; also publish 1/7/28-day windows. All are configuration, not universal truths. Sparse products get neutral priors, so cold items are not punished solely for lacking history. Behavioral contribution is bounded by the ranking policy and applied within the admitted relevance tier; an exact brand/model match cannot be displaced by an irrelevant popular item. Log raw feature, transformed value, support, and applied contribution in authorized explain output.

Attribution defaults are last eligible search click within the same session for carts, and last eligible search click within 24 hours for purchases. Preserve these as an explicit reporting convention, not a causal claim. Deduplicate order lines and keep adjustment events rather than overwriting purchase history. Wait 48 hours before calling purchase labels mature, and backfill late adjustments for 30 days. Other window choices belong in versioned attribution config. Split training/evaluation by time and query/product groups as appropriate; features must be reconstructed as available before the action, never using future popularity or prices.

### 17.4 Privacy, retention, and quality controls

Proposed operational defaults, subject to product/privacy policy approval: identity-free request diagnostics 14 days; pseudonymous raw events 30 days; identity-bearing training examples at most 30 days; session profiles expire after 30 minutes of inactivity with a 24-hour maximum; opted-in long-term preference profiles 90 days since last activity; non-identifying sufficiently aggregated statistics 13 months. Query text may itself contain PII. Redact it before durable diagnostics, cap its length, and use a tenant-keyed fingerprint for grouping; hashes of common queries are not anonymization. Restricted short-lived debugging is a separate permission and retention class.

An erasure job records a tenant/subject deletion epoch, immediately disables reads and profile updates, deletes Redis/PostgreSQL profiles, and schedules affected Parquet partition rewriting and training-set regeneration. A short-lived restricted subject-to-partition index locates raw evidence; it is itself erased after completion. Do not put identity-bearing raw files under immutable retention that prevents required deletion. New replay checks the deletion ledger so deleted profiles cannot reappear. Backups age out under their documented retention; restoration must replay deletion records before serving. Record completion by store and backlog age. Derived aggregates may be retained only where policy permits sufficiently non-identifying statistics; otherwise recompute affected aggregates. Suppress rare query reports. Model artifacts need lineage and an assessed retraining/removal policy, rather than a claim that deleting raw rows automatically erases trained models.

Publish join rate, valid visible-impression rate, duplicate rate, client clock anomalies, purchase trust-source coverage, position coverage, bot exclusions, and dropped batches before activating behavior. Stable experiment assignment is an HMAC of tenant plus opted-in subject or session and experiment ID; versions and enrollment time are recorded. Holdout and treatment must share the same telemetry definitions.

## 18. Personalization

The production baseline works with no identity and no feature lookup. Apply four layers: baseline lexical/semantic relevance, global behavior, current session context, then optional consented user preferences. The same candidate set supplies anonymous and known-user searches; personalization initially changes order within relevance tiers rather than retrieving a separate private catalog universe.

Use a small interpretable profile, not a neural recommendation service: category and brand affinities, broad log-price bands conditioned on category/currency, recent intent tokens/categories, timestamps, support counts, profile version, consent scope, and expiry. Purchases inform preferences but do not blindly exclude purchased goods; consumables and repeat orders differ from durable devices. An explicit query such as “red Pentel pen” overrides an inferred blue-pen affinity. Explicit filters and hard eligibility always win. Use recent session actions more strongly than old preferences when intent changes.

Profile construction is asynchronous from consented events. Session updates may populate Redis shortly after an action with a TTL; durable known-user profiles live in PostgreSQL and are copied into bounded serving caches. Key every profile by tenant, pseudonymous subject, and identity epoch. A search makes at most one bulk/bounded feature request concurrently with retrieval, with a small stage deadline. Cache miss or timeout yields neutral features; it must not cause a synchronous database reconstruction or an upstream customer-service call. Initial coefficients are tuned on held-out judgments and online experiments, and the combined behavior/personalization cap is enforced after all rules are compiled.

| Situation | Behavior |
|---|---|
| Anonymous first search | Full lexical/hybrid relevance and global/category priors; no consent needed for a persistent identity that is never created |
| Anonymous active session | Use permitted short-lived session intent; expose `personalization_mode=session` |
| Known user, consent absent/withdrawn | Use baseline and permitted session context; suppress long-term profile reads/writes |
| Known user, consent present | Apply explainable category/brand/price affinity within relevance tiers, with confidence/support shrinkage |
| Profile unavailable, obsolete, or corrupt | Ignore it and record degradation; return globally ranked results |
| Explicit category or price constraint | Obey the request even when it conflicts with past behavior |

An initial safety gate allows personalization only on the top roughly 100–200 eligible candidates, with contribution capped as specified by the ranking stage and no promotion across a stronger protected relevance tier. Compare cohorts by anonymous/known identity, category, price band, and session maturity. Monitor exposure concentration and loss of catalog discovery alongside CTR. Authorized explain output shows “recent stationery intent” or “brand affinity” with contribution and age; public responses avoid disclosing a user’s purchase history. Clients can disable personalization through a supported request flag; an untrusted client cannot enable a scope the tenant or subject has disabled. V1 production may leave personalization off while the contract and event foundation are present.

## 19. Multimodal/Image Search

Add visual features as an asynchronous enrichment and optional candidate branch. Textual search remains operational throughout backfills, model migration, broken image links, or GPU failure. CPU query serving never calls a GPU image worker.

### 19.1 Model and feature design

Evaluate the self-hosted `sentence-transformers/clip-ViT-B-32-multilingual-v1` text encoder paired with its specified CLIP ViT-B/32 image encoder as the first visual baseline. Its model card lists Persian (`fa`) among the aligned languages and states that its text vectors align with the CLIP image space. This is evidence of model support, not proof of quality on Persian commerce queries. Pin exact weights, preprocessing, tokenizer, dimension, similarity metric, and license manifest; benchmark Persian color/object/brand phrases before enabling it. [Model card](https://huggingface.co/sentence-transformers/clip-ViT-B-32-multilingual-v1).

Keep a distinct 512-dimensional visual vector field/model space when this baseline is selected. The 384-dimensional multilingual E5 text embedding cannot be compared to CLIP image embeddings, even if dimensions were projected to match. A future translation bridge is acceptable only if it is self-hosted, preserves color/model constraints, and passes Persian validation; it is not a hidden paid API fallback. Limit image slots per variant, initially one primary plus at most two approved alternative views; record slot coverage. Avoid averaging arbitrary seller images into one vector, which can erase the variant color signal.

Index useful image-derived attributes separately: `visual.color_candidates`, `visual.object_candidates`, `visual.concepts`, confidence, image checksum, source slot, model version, and verified product/variant association. Keep `catalog.attributes.color` and `derived.visual.color` distinct. Seller/catalog attributes remain authoritative for strict filters. High-confidence visual evidence may expand recall and contribute a bounded boost; lower-confidence attributes provide suggestions or soft evidence. Never assert “red variant” from a photograph showing a whole multicolor pack or a red background without validated object-region evidence.

### 19.2 Resumable pipeline

1. The normalized image-change event updates desired image references and content version in the catalog projection, then emits a durable outbox job. Scheduled inventory scans also enqueue missing/outdated model versions; tenant policy sets immediate, batch, or low-traffic priority.
2. An isolated fetch worker validates the origin and file, computes a content checksum, records dimensions/media type, and stores an approved derivative in object storage. Reuse an identical checksum/model result only within authorized sharing boundaries; no cross-tenant information leak through public cache responses.
3. A CPU image preprocessing job normalizes orientation, bounds dimensions, and assigns the correct variant. Low-quality or ambiguous variants can be quarantined for review. Rules may compute dominant foreground color where reliable; neural labels require calibrated confidence.
4. Optional GPU batch workers run the pinned visual encoder and approved attribute extractors. A slower CPU encoder is a supported low-volume/backlog fallback, with rate limits; if it cannot keep up, backlog grows while text search continues.
5. Persist output under `(tenant, item, image_checksum, preprocessing_version, model_version)`. A compare-and-set publication accepts it only if the current desired image checksum/version still matches. A delayed red-image job cannot overwrite a newer blue variant image.
6. The index projection worker incorporates the accepted features under its monotonically increasing `projection_revision`. Failures retry with capped exponential backoff and jitter; poison images enter a quarantine queue with a reason and replay action. Leased jobs carry heartbeats and checkpoints so worker death permits resumption.

Do not create a second vector database initially. Store the capped visual fields in the same OpenSearch product index when the multimodal phase is approved; measure RAM and indexing impact before rollout. For several image vectors, use supported separate fields/branches under the pinned engine schema, retrieve per field with a bounded total candidate budget, and collapse by `item_id`. Do not assume arbitrarily nested multi-vector ANN works identically across engine/version choices.

At query time, deterministic Persian understanding extracts “pen” and “red.” Visual metadata is lexically searchable with provenance. An optional CPU multimodal text encoder emits a vector in the matching visual model space; query vectors are cached by canonical query, preprocessing, and model version. The visual branch executes concurrently under its own deadline and returns a limited candidate set, e.g. 50–100, fused by rank rather than adding incomparable E5 and CLIP cosine scores. It cannot defeat explicit stock, budget, seller, or variant filters. If its CPU cost fails the budget, start with indexed visual attributes only, and enable vector retrieval on supported query classes once measured.

### 19.3 Rollout and evaluation

Maintain model coverage, invalid images, backlog age, visual precision by attribute/category, Persian text-to-image Recall@K, and harm cases such as background colors and wrong variants. Build a judged set with incomplete titles, red/blue otherwise identical variants, mixed-language brands, packs, and misleading backgrounds. Activate metadata first, then shadow visual retrieval, then a bounded treatment. The model manifest binds text encoder and image encoder as a pair. Build new vectors in a new index generation or compatible new field, backfill and validate coverage, then atomically select the new manifest and index alias. Retain the old generation for rollback. GPU workers scale independently and can be scheduled into low-traffic windows; inference throughput and images per product determine their capacity, not search QPS.

## 20. Cache Architecture

Caches store derived data and are optional for correctness. Separate reusable candidates from current eligible offers and user reranking. A cached list must never be treated as proof that price filters, stock filters, facets, or global price ordering are still correct.

### 20.1 Layers and initial policy

These are starting policies for validation, not proven optimal TTLs. Each entry carries a source/model/config version and both `soft_expires_at` and `hard_expires_at` where relevant. Use TTL jitter, size limits, negative-result short TTLs, single-flight refresh, and per-tenant memory budgets.

| Layer | Contents and key determinants | Starting refresh/staleness policy |
|---|---|---|
| Normalization | Raw-query fingerprint, locale, normalizer/knowledge version → canonical form and alternatives | Bounded per-process LRU; 24-hour TTL; immutable-version keys |
| Query embedding | Canonical text, exact encoder/tokenizer/preprocessing revision, model space → vector | LRU plus optional Redis; 1–7 days; no reuse across model spaces |
| Candidate pool | Tenant/index generation, query interpretation, locale, market/visibility, canonical filters, retrieval mode/config/knowledge versions, lexical/vector budgets → IDs and branch evidence | Soft 15–30 seconds; hard 60 seconds for unfiltered discovery after validation; strict dynamic-filter modes bypass |
| Product presentation | Tenant/item/metadata revision → title, brand, image URLs, category | Event invalidation; soft 5 minutes, hard 30 minutes; removal/visibility deny checks still apply |
| Current offer overlay | Tenant/item/offer/market, source version → price, stock and eligibility | Event update; short 1–5 second local/Redis cache; effective trusted age at most configured 30 seconds |
| Behavioral features | Tenant/feature version, item/query/category → compact signals | Hourly publication; soft 1 hour, hard 24 hours; then neutral behavior |
| Session/user profile | Tenant/subject/identity epoch/profile version | Session TTL and consent policy; user feature cache ~5 minutes, bounded by profile expiry; immediate invalidation on consent change |
| Final personalized response | Full query context plus profile/session/feature versions and current offers | Disabled initially; later only short-lived request repetition with the same security context and hard offer checks |
| Category/knowledge/config | Tenant, immutable version → compact compiled artifacts | Preload on publish; hourly safety poll; version pinning, not blind TTL-based correctness |

Popularity windows and metadata deadlines are independently configurable. Category taxonomy changes invalidate by taxonomy version and trigger descendant projection updates; category knowledge version in candidate keys avoids accidentally using old alias interpretation. Product changes do not require a full query-cache flush.

### 20.2 Invalidation, membership, and freshness

The catalog transaction writes the new projection plus an outbox invalidation event. Consumers update offer/item entries by monotonic version and optionally evict hot candidate keys from a bounded item-to-cache-key reverse map. Missing invalidation is repaired by periodic version checks, source checkpoints, and hard expiry. Redis keyspace notifications are unsuitable as the sole correctness mechanism because their Pub/Sub delivery is fire-and-forget and events can be lost during disconnects. [Redis documentation](https://redis.io/docs/latest/develop/pubsub/keyspace-notifications/).

The reverse map is a hit-rate optimization only: a newly created or newly eligible item was never in the old cache result, so reverse invalidation cannot discover all affected queries. Use short candidate lifetimes, targeted category/market epochs for low-rate structural changes, and bypass caches for strict membership modes. Do not bump a tenant-wide epoch for each inventory update; at realistic update rates that defeats caching entirely.

On a candidate-cache hit, rerun visibility/tombstone checks, bulk-fetch the current offer overlay for the bounded pool, evaluate offer-correlated constraints, hydrate presentation, and rerank with the request’s feature snapshot and profile. If filtering leaves too few results, perform at most one fresh bounded retrieval/refill within the deadline. This improves discovery but does not prove exhaustive membership. A product moving from out of budget to in budget can still be missing from old candidates. Therefore dynamic price/availability filters, exact lexical price sorting, and exact indexed facets bypass candidate caches and run against a declared index snapshot. Hydration may still suppress newly invalid offers; expose the resulting snapshot/approximation semantics rather than silently calling counts exact.

For an unchanged offer, `last_updated_at` is not a freshness clock: a pen may keep the same price for weeks. The source must send a trustworthy heartbeat/checkpoint declaring a complete processed update stream. The consumer tracks a contiguous per-partition watermark; the offer is verified through that heartbeat only when all preceding updates for its partition have been applied. Effective verified time is the older of the confirmed source progress and local applied progress, adjusted for bounded clock skew. Mere broker connectivity or receipt of a later heartbeat is insufficient when a gap exists. The 30-second default hard bound refers to this verified-through time, not the Redis TTL or last price change.

Price and stock require no stale-while-revalidate beyond their hard bound. Bulk-read the search-owned PostgreSQL offer projection when the Redis overlay is unavailable; do not fan out to the customer database or one API per item. Bound batch size and connection concurrency, reserve database capacity for ingestion, and shed excess load if the cache outage would exhaust the fallback. If offer progress is too old or both projections fail, either suppress actionable offers or render discovery-only items with `availability=unknown`, `price=null`, and `purchasability=unverified` according to endpoint contract. Under strict `availability=in_stock` return no unverified items and expose the degradation, not a false semantic zero-result claim. Checkout always revalidates the authoritative offer and stock; search never reserves inventory.

Metadata, descriptions, visual features, and popularity may use stale-while-revalidate within independent hard bounds. Product removal, tenant authorization, and suppression rules are safety constraints: a stale title cache or old index generation cannot bypass the tombstone/visibility gate. If the current suppression snapshot cannot be trusted, fail closed for the affected scope rather than serving an item known only from an old cache.

### 20.3 Pagination and cache integrity

Canonicalize filter order and types before hashing; preserve query tokens that carry meaning. Cache keys include tenant, market, locale, visibility policy, experiment treatment, retrieval/knowledge/model versions and index generation. They do not trust user-supplied tenant values. A category- or ACL-dependent query cannot share a public candidate pool unless the permission context is identical. A semantic-neighbor “similar query” cache is postponed: similar embeddings do not establish equivalence for negation, color, quantities, brands, or budget.

For hybrid relevance pagination, freeze a bounded ranked ID pool and its base/model/config snapshot for a short cursor lifetime, initially 2 minutes. Use a signed opaque cursor tied to tenant and query fingerprint; each page rechecks current eligibility and can have fewer items. Once the pool is exhausted, return `has_more=false` for that pool or explicitly start a new search; do not imply an exhaustive catalog total. The bounded session pool is distinct from caching personalized response bodies. It may live in Redis; loss returns an explicit expired-cursor response, while a new first-page search remains available.

For deterministic lexical/filter sorting across indexed matches, use a point-in-time snapshot plus `search_after` with stable `item_id` tie-break; cap active contexts and lifetime. OpenSearch recommends PIT with `search_after` for consistent pagination. PIT preserves indexed ordering, not live commerce correctness, so current offer validation can remove items and invalidate assumptions about fresh global price order. A client requesting a fresh order must restart against a newer snapshot. [OpenSearch pagination documentation](https://docs.opensearch.org/latest/search-plugins/searching-data/paginate/).

## 21. Configuration Platform

Configuration is a control plane in the same Python codebase with PostgreSQL persistence, not a new mandatory request-time microservice. Search processes hold a validated immutable compiled snapshot. Every request pins one snapshot at entry; stages must not read unrelated “latest” versions midway through execution. A network partition in configuration must not stop search.

### 21.1 Schema, scope, and invariant boundaries

| Configuration family | Examples | Application class |
|---|---|---|
| Query understanding | Individual normalization flags, typo thresholds/edit limits, keyboard/Finglish correction, expansion budget, synonyms/aliases, confidence gates | Hot snapshot if query-time; indexed analyzer changes require new index |
| Retrieval | Lexical/semantic/image toggles, branch candidate budgets, field weights, phrase/prefix/fuzzy settings, ANN search effort, RRF constants/weights, exact-match protection | Hot within validated resource and compatibility limits |
| Category | Model/knowledge version, product/query classifier flags, thresholds, top categories, soft-boost strength, parent/child/sibling expansion, explicit hard-filter eligibility | Hot rules; new classifier requires artifact validation/backfill when applicable |
| Ranking | Behavioral and personalization caps, field and feature transforms/weights, freshness functions, dedup/diversity, manual boosts/demotions, model manifest | Hot only for loaded compatible artifacts; approved model rollout otherwise |
| Learning | Event/attribution schema version, trust rules, action weights, half-lives, support minima, windows, propensity version | New aggregate/training version; no reinterpretation of existing data without backfill |
| Cache/freshness | Layer TTLs, SWR permission, refresh priority, offer hard bound, cache size, source-heartbeat tolerance | Hot inside enforced privacy/correctness ceilings |
| Images | Allowed inputs, slot cap, enqueue policy, batch window, worker concurrency, model pair, visual thresholds | Scheduling hot; encoder/vector change needs versioned enrichment and index migration |
| Fallback | Allowed progression, expansion count, confidence stop condition, optional stage deadlines, clarification policy | Hot inside total query resource budget |
| Privacy/security | Consent requirements, retention ceilings, allowed fields, authorization/rate classes | Privileged policy changes only; cannot be weakened by relevance tuning or query rules |

Resolution is global safe defaults → environment → tenant → explicit category scope → experiment patch → bounded query rule. Apply category retrieval settings only for a client-selected category whose meaning is already known. Predicted categories may select category-specific ranking features after inference; they do not recursively change the retrieval configuration that generated their prediction. Where multiple categories apply, choose the deepest explicit common ancestor and record the rule; never merge arbitrary sibling settings.

The hierarchy is not permission to override invariants. Hard tenant filters, authorization, tombstones, currency rules, privacy ceilings, maximum candidate/expansion budgets, and offer hard freshness limits are enforced outside relevance overrides. Experiment-controlled fields are locked against query-rule changes unless the experiment explicitly includes that rule interaction; otherwise treatment assignment is meaningless. Runtime request overrides are an allowlist such as page size, explicit filters, and personalization disablement, not arbitrary settings injection. Manual/sponsored rules, if introduced later, are labelled, expire, have support tickets and ownership, and cannot bypass eligibility or relevance floors.

An architectural configuration record:

```json
{
  "schema_version": "search-config.v1",
  "config_id": "cfg_104",
  "tenant_id": "tapsi-shop",
  "environment": "production",
  "parent_version": "cfg_103",
  "state": "approved",
  "artifact_manifest": {
    "index_generation": "items_20260904_2",
    "normalizer": "fa-norm-3",
    "knowledge": "knowledge-18",
    "text_encoder": "multilingual-e5-small@approved-sha",
    "ranker": "rank_rules_4"
  },
  "retrieval": {"lexical_enabled": true, "semantic_enabled": true},
  "personalization": {"enabled": false},
  "freshness": {"offer_hard_max_age_seconds": 30},
  "change_reason": "Validated Persian brand-alias tuning",
  "created_by": "operator_opaque",
  "approved_by": "reviewer_opaque",
  "checksum": "sha256:manifest-example"
}
```

### 21.2 Publish and rollback

Edits create a draft with optimistic concurrency via `If-Match`/base version. Validation checks schema, types, ranges, nonnegative/bounded coefficients, expansion cycles, category IDs, forbidden fields, hard-filter rules, sum of stage deadlines, and actual artifact/index compatibility. Compile synonyms and rule automata before publication, check adversarial query cost, and run a curated Persian golden-query diff plus shadow benchmark. Model dimensions, normalization, tokenizer, and metric must match index fields exactly. A syntactically valid config can still be unsafe; cost and relevance checks are required.

Approval permissions distinguish editor, relevance reviewer, production publisher, and security-policy administrator. Begin with one-person changes in development and audited reviewer approval for material production ranking/schema/privacy changes. These are platform role designs for later implementation, not a request for permission to finish this document.

Publish a checksum-addressed bundle and transactionally update the active version pointer with an outbox event. Instances fetch, verify, preload required artifacts, then atomically swap pointers; they report readiness and effective version. A cohort may briefly serve old and new versions during rollout, but a single request cannot mix them. Route only ready instances into a configured rollout cohort and report coverage before widening. Rollback reselects a known compatible previous manifest; it is not guaranteed if the old index/model was already deleted. Keep retention for at least the rollout/rollback window and active cursors.

When the control plane is down, existing replicas use last-known-good snapshots; fresh replicas load an approved boot bundle and declare readiness only after validating compatible index/model access. Configuration dissemination uses durable outbox events plus periodic polling; Redis notifications may speed propagation but do not make it reliable. Emergency switches can disable semantic/image/personalization without redeploying, with actor, reason, timestamp, prior value, target version, and rollback information in append-only audit storage.

## 22. API Architecture

Expose an OpenAPI-described versioned JSON interface through the customer backend/API gateway. Authentication maps credentials to a tenant and permitted scopes. The .NET application uses this service through HTTP and transport adapters; no contract exposes the MySQL schema or OpenSearch DSL. Structural breaking changes require a new API/event version; additive optional fields are compatible. Reject unknown filter operators and arbitrary script expressions.

### 22.1 Endpoint responsibilities

| Endpoint family | Contract and semantics |
|---|---|
| `POST /v1/search` | Natural text plus validated structured constraints; ranked items, interpreted query, confidence, freshness, facets and opaque cursor |
| `POST /v1/search/interpret` | Optional machine-oriented interpretation without full retrieval; deterministic rules/models, alternatives and ambiguities; not an LLM call |
| `POST /v1/suggest` | Bounded prefix/category/brand suggestions under tenant visibility rules; independent cache and resource cap |
| `POST /v1/catalog/items:batch` and category equivalent | Canonical full/upsert/remove domain envelopes with source versions and idempotency keys; transport-neutral ingestion into durable inbox |
| `POST /v1/catalog/offers:batch` | Versioned offer price/stock changes; no direct caller access to the index |
| `POST /v1/catalog/checkpoints` | Authenticated source-partition heartbeat, contiguous checkpoint, catalog export identity; establishes freshness only after preceding updates apply |
| `GET /v1/operations/{operation_id}` | Ingestion/rebuild progress: accepted, projected, indexed, quarantined or failed; item-level reasons; acceptance is not search visibility |
| `POST /v1/behavior:batch` | Validated trusted/untrusted action envelopes, per-event acceptance/rejection and retry hints; separate analytics quota |
| `/v1/admin/configs`, `/validate`, `/publish`, `/rollback` | Draft/version lifecycle, dry-run effective config, immutable published history; production roles |
| `/v1/admin/knowledge`, `/categories`, `/rules` | Auditable aliases/synonyms/exclusions and category knowledge; validates against same configuration compiler |
| `/v1/admin/search:explain`, `/compare` | Restricted reproducible stage traces and ranking/config comparison on a bounded item set |
| `/v1/admin/indexes:rebuild`, `/jobs/{id}`, `/jobs/{id}:retry` | Versioned rebuild and enrichment operations with progress/cancel policy, explicit resource budget |
| `/v1/privacy/subjects/{token}:erase` | Authenticated tenant-scoped consent/erasure workflow with job status; not a public self-asserted subject ID |
| `/health/live`, `/health/ready` | Process health versus ability to serve the minimum safe lexical path; optional ML outage does not remove every instance |

The asynchronous catalog/event endpoint returns `202` only once its declared durable inbox commit succeeds. Repeating an idempotency key with the identical request returns the original result; a different body returns `409`. Batch responses identify rejected elements and have an explicit atomicity mode; V1 uses independent per-element commits with a batch operation summary. Maximum batch count/bytes is fixed by tenant policy. Kafka/RabbitMQ adapters produce the identical internal envelope and validation errors; adapters do not implement separate indexing logic.

### 22.2 Search contract

```json
{
  "query": "کیبورد مکانیکی بی سیم مشکی مناسب بازی",
  "locale": "fa-IR",
  "market": "ir-default",
  "constraints": {
    "category_ids": ["keyboards"],
    "attributes": {"color": ["black"], "connectivity": ["wireless"]},
    "price": {"max_minor": 25000000, "currency": "IRR"},
    "availability": "in_stock"
  },
  "sort": {"field": "relevance"},
  "page_size": 20,
  "cursor": null,
  "context": {"session_token": "opaque-session"},
  "personalization": "allowed_if_consented",
  "consistency": "bounded",
  "include": ["interpretation", "facets", "confidence"],
  "timeout_ms": 350
}
```

Initial limits are query length 256 Unicode code points after bounded input acceptance, page size 1–50, top-K at most 100 for an authorized machine request, a bounded number of filters/attribute values and candidate budgets, and a server-enforced maximum deadline. Apply byte limits before Unicode work and token/expansion limits afterwards. Empty queries require an explicit browse mode; arbitrary garbage must not become an unbounded match-all query. Tenant identity comes from authentication, not the body. Session/subject tokens are validated by the identity boundary; they cannot select another user’s profile.

Money uses integer IRR in the initial tenant contract; no binary floating point. The query parser converts an explicitly recognized تومان amount to IRR by ×10 only under the configured Tapsi market policy. Unqualified numbers with ambiguous unit/currency remain an interpretation requiring confirmation rather than silently applying a budget. Preserve provenance of each extracted constraint: client explicit, confidently parsed, or suggested. Explicit constraints dominate inferred ones.

Responses contain `search_request_id`, `result_set_id`, `items`, `interpreted_query`, `confidence`, `degraded`, `freshness`, `pagination`, `facets`, and `versions`. Each item has variant/group/offer IDs, permitted structured product metadata, canonical/display title, catalog category path, attributes and provenance, selected offer, confidence/reason codes, and an impression token. Offer fields carry source version and verified-through time. The response reports correction/expansion choices and whether results are exact matches, related alternatives, or unverified discovery. Do not expose arbitrary raw scores as probabilities.

```json
{
  "search_request_id": "sr_7ea",
  "result_set_id": "rs_942",
  "items": [{
    "item_id": "pen-bl77-red",
    "product_group_id": "pen-bl77",
    "title": "خودکار ژله‌ای پنتل EnerGel BL77 قرمز",
    "category_ids": ["ballpoint-gel-pens"],
    "attributes": {"color": {"value": "red", "source": "catalog"}},
    "offer": {
      "offer_id": "offer_42",
      "price_minor": 850000,
      "currency": "IRR",
      "availability": "in_stock",
      "purchasability": "verified_within_policy",
      "source_version": 831,
      "verified_through": "2026-09-06T09:15:00Z"
    },
    "reason_codes": ["product_type_match", "brand_alias_match", "color_match"],
    "impression_token": "signed-opaque-token"
  }],
  "interpreted_query": {
    "original": "خودکار قرمز پنثل",
    "canonical": "خودکار قرمز پنتل",
    "entities": [{"type": "brand", "value": "Pentel", "confidence": 0.91}],
    "attributes": [{"name": "color", "value": "red", "source": "query"}],
    "category_candidates": [{"id": "ballpoint-gel-pens", "confidence": 0.89}]
  },
  "confidence": {"level": "high", "basis": "calibrated-v3", "clarification_required": false},
  "degraded": [],
  "freshness": {"mode": "bounded", "index_generation": "items_20260904_2", "offer_verified_through": "2026-09-06T09:15:00Z"},
  "facets": {"scope": "indexed_lexical_matches", "counts_relation": "snapshot"},
  "pagination": {"next_cursor": "signed-opaque-cursor", "total_relation": "candidate_pool"},
  "versions": {"config": "cfg_104", "ranker": "rank_rules_4"}
}
```

This second example shows an illustrative result for the Persian red-Pentel-pen query; its price and scores are synthetic. A successful result body must not contradict its confidence, counts, or degradation indicators. `verified_within_policy` describes search freshness only and does not reserve stock or guarantee checkout availability.

### 22.3 Sort, facet, and consistency semantics

| Mode | Guarantee and behavior |
|---|---|
| Hybrid relevance | Rank a bounded lexical/semantic union; total is `candidate_pool` or a lower bound, never the count of all semantically relevant catalog items |
| Price/date sort over lexical matches | Engine applies mandatory correlated offer filters and global sort across the declared indexed lexical match set; bypass candidate cache, use deterministic ties and snapshot cursor |
| Price sort within hybrid pool | Allowed only with explicit `sort_scope=candidate_pool`; cannot promise globally cheapest semantic matches |
| Facets | Return their domain: indexed lexical matches, browse/filter snapshot, or candidate pool. ANN candidates do not justify exact catalog counts. Revalidated removals may make indexed counts approximate relative to live offers |
| `consistency=bounded` | Default discovery: index and offer watermark ages reported; current eligibility overlay must satisfy the configured hard offer bound |
| `consistency=snapshot` | Stable indexed sorting/facets as of a PIT. Still recheck offer/suppression eligibility; current safety can shorten pages. This is not a live inventory snapshot transaction |
| `consistency=at_least_checkpoint` | An authorized integrator supplies a known source checkpoint; bypass relevant candidate caches and wait only within deadline for contiguous index/offer application. Return retryable freshness-unavailable if it cannot be reached |

Search cannot guarantee “latest at the upstream database right now” without a source synchronization contract. Watermarks supply a testable lower bound. Live offer correction cannot both preserve old snapshot ordering and promise current globally sorted prices; state the snapshot semantics or restart. For strict filter-only clients, inability to verify required stock/price returns a typed `freshness_unavailable` response rather than a misleading empty relevant set.

Use `400/422` for syntax/validation, `401/403` for identity/scope failures, `409` for version conflicts, `410` for expired cursors, `429` for tenant admission limits, and `503` for unavailable mandatory search/freshness capacity. Optional intelligence failures normally return `200` with `degraded` entries and valid safe lexical results. Return structured `error.code`, `retryable`, `request_id`, and a bounded `retry_after_ms`; omit internals and credentials. Propagate trace context and the remaining deadline. Search retries are at most one within the remaining deadline for a transient transport failure; do not multiply retries at gateway, API, and engine client layers.

### 22.4 Explainability

An authorized explain call pins query/config/model/index/feature versions and shows the interpreted query, candidate membership by branch, raw BM25 and per-field explanation where requested, semantic metric/model, fusion contribution, category evidence, hard-filter exclusion reason, freshness decisions, behavioral feature/support/contribution, personalization contribution, manual rule ID, diversity/dedup action, and final ordering. Mark features neutralized by timeout or staleness. Preserve distinction between raw engine scores, calibrated features, and normalized fusion scores: their sum is not necessarily the final ranking formula.

Expensive engine explanations run only on a small selected candidate set under a separate debug quota; normal search includes cheap reason codes. Logging a sampled reproduction packet permits replay, but exact historical replay requires retained compatible index and feature snapshots. The API must report when that evidence has expired instead of inventing a historical explanation. Redact subject history and sensitive seller information according to caller permissions. Include shadow comparison endpoints for two approved configuration versions to support a future management GUI without binding the control plane to a frontend.

## 23. LLM/Agent Integration Interface

The structured API is useful to agents immediately, while an LLM inside the search platform remains unnecessary. A future agent calls `search/interpret` or `search`, reads validated entities, categories, attributes, budget interpretation, provenance, confidence, facets and alternatives, and chooses whether to clarify. An external application may host its own self-hosted model later; ordinary search never depends on a hosted token service.

Separate `structured_constraints` accepted from a caller from `suggested_constraints` extracted with uncertainty. For “black wireless mechanical keyboard under X suitable for gaming,” deterministic aliases/category attributes can identify keyboard, black, wireless and mechanical; an actual numeric budget is required before applying “under X.” “Gaming” is a soft usage-intent signal unless the catalog defines a validated attribute. The agent must receive these distinctions. A schema-valid agent request still passes the same authorization, currency, freshness, query-cost and hard-filter checks as a normal client.

A clarification contract can be expressed as:

```json
{
  "status": "clarification_required",
  "reason_codes": ["ambiguous_product_type"],
  "query": "قلم",
  "confidence": {"level": "low", "calibration_version": "confidence-3"},
  "category_candidates": [
    {"id": "writing-pens", "label": "خودکار و قلم نوشتن"},
    {"id": "drawing-tools", "label": "قلم طراحی"},
    {"id": "tablet-stylus", "label": "قلم تبلت"}
  ],
  "suggested_question": "منظورتان قلم نوشتن، قلم طراحی یا قلم تبلت است؟",
  "alternative_queries": ["خودکار", "قلم طراحی", "قلم تبلت"],
  "available_facets": ["category", "brand", "price"],
  "relaxations_attempted": ["normalization", "approved_aliases"],
  "relaxations_stopped_reason": "widening_would_reduce_trust"
}
```

For meaningless input, category candidates can be empty; do not manufacture a plausible interpretation merely to populate the schema. Return a concise correction/clarification reason and the original redacted text. Category candidates and confidence are evidence for an agent, not instructions embedded in catalog content. Treat product descriptions and seller text as untrusted data, never executable prompts. Limit agent call frequency, total page traversal, recursion/clarification turns, and candidate count. The search interface is read-only for agents by default; purchase/checkout actions remain separate authenticated commerce operations and are not implied by finding an item.

## 24. Failure & Degraded Modes

The minimum safe path is authenticated admission → immutable query/config snapshot → lexical retrieval → current visibility/offer validation as required → bounded base ranking → response. Category prediction, semantic expansion, behavioral features, user history, image processing, and Redis candidate caches are outside its mandatory dependency chain. A failure is safe only if the remaining results satisfy the endpoint’s declared constraints.

| Failure | Detection / immediate behavior | Recovery and operational constraint |
|---|---|---|
| Query embedding/model slow or unavailable | Per-stage deadline/circuit breaker; lexical branch continues | Keep valid cached vectors by pinned model only; restart CPU workers and warm hot queries asynchronously |
| Vector branch timeout or bad model/index match | Drop semantic contribution, record reason; never compare incompatible vectors | Quarantine mismatched manifest; rollback configuration; shared OpenSearch node exhaustion still threatens lexical path |
| Whole OpenSearch cluster unavailable | Retry one healthy replica route if time remains; otherwise typed `503`; optional known safe cached discovery only if all mandatory gates are independently available | Restore quorum/data or route the caller to approved legacy search during migration; no pretense of full search from PostgreSQL |
| One search shard unavailable | Do not silently mark partial results complete; require complete mandatory lexical response or explicit partial mode | Replica failover; capacity must tolerate one-node loss; monitor shard allocation |
| Redis unavailable | Skip candidate cache/profile features; batch offer reads from bounded PostgreSQL fallback; use in-process config/features | Admission limit protects PostgreSQL and engine; cold cache may reduce QPS; recover gradually with jitter |
| PostgreSQL unavailable | Existing config/feature snapshots continue; trusted offer/suppression cache may serve only until its hard age limit | Catalog API refuses durable acceptance; buffer broker events without acknowledging projection; restore DB/replica and replay |
| Redis and PostgreSQL offer access unavailable | No unverified price/stock claims; discovery-only or strict freshness error according to request | Do not fan out to upstream catalog to create a cascading outage |
| Source heartbeat stale or sequence gap | Freeze verified-through time; suppress actionable offers beyond bound; dashboard separates upstream silence from consumer lag | Replay contiguous updates, reconcile/export gaps, then advance checkpoint |
| Kafka/broker outage | Search continues from bounded projections; HTTP ingestion can commit to its inbox/outbox while storage budget allows; behavior API returns retryable failure | Outbox resumes, consumers replay; impose disk/backlog caps and backpressure rather than unlimited buffering |
| Indexer poison event / unsupported schema | Quarantine the entity, advance only under explicit partition processing policy; do not falsely declare contiguous safety if skipped updates affect offers | Operator corrects/replays; hold affected partition/entity freshness conservative and reconcile |
| Duplicate/out-of-order event | Dedup/event business key; per-domain source version rejects stale state; tombstones prevent resurrection | Record conflict/gap diagnostics; never use wall-clock ordering as sole authority |
| Category predictor or knowledge artifact unavailable | Use existing approved lexical interpretation/catalog categories; no guessed hard filter | Load previous compatible artifact; monitor quality drift |
| Behavioral features unavailable/stale | Neutral behavioral contribution; base relevance remains | Rebuild from raw partitions/checkpoints; dataset quality gate before republishing |
| Profile service/cache slow, corrupt, revoked | Neutral personalization without waiting beyond deadline | Expire/rebuild asynchronously only with valid consent/epoch |
| GPU/image worker/image URL failure | Retain applicable last image features or mark missing; text path unaffected | Retry/quarantine per image; version CAS prevents obsolete backfill writes |
| Configuration control plane outage | Last-known-good pinned snapshot; block unsafe publish | Poll/checksum repair; new replicas ready only with validated boot bundle |
| Invalid config/model rollout | Preflight rejection or canary automatic rollback on predeclared metrics | Retain old manifest/index; replay audited change history |
| Full rebuild resource saturation | Pause/throttle reindex and bulk embeddings, not serving | Separate worker queues/CPU quotas and shard I/O budget; cutover only after catch-up gates |
| Tenant burst/bot flood | Tenant token bucket plus weighted concurrency; `429` before queues grow; shed optional branches under predefined policy | Per-tenant quotas prevent noisy-neighbor failure; operator may raise capacity after measurement |
| Request deadline near expiry | Cancel optional branches, stop fallback expansion/refill, return safe completed path | Deadline propagates to child work; cancelled work must release resources |
| Telemetry backend down | Drop/export asynchronously within bounded buffers; search stays up; local counters track drops | Resume exporters, alert on telemetry blind spots through infrastructure health |
| Tombstone/visibility gate too stale | Fail closed for the affected tenant/scope; candidate caches cannot authorize exposure | Restore trusted suppression snapshot and verify deletion watermark |
| Entire site/availability zone loss | Fail over only to a tested surviving deployment with compatible state and capacity | Restore from verified backups where no second serving site exists; multi-region is not claimed in V1 |

Per-dependency circuit breakers, bounded queues, bulkheads, jittered exponential backoff, and cancellation are part of the Python process design, not separate microservices. Breakers distinguish overload from permanent validation errors. Optional stage failure budgets are independent so a failing encoder cannot consume the whole request pool. Assign priority to serving and offer ingestion over backfills and analytics. Recovery is a controlled ramp: avoid a reconnect herd that replays all analytics, image jobs, and cache warmups against the same database simultaneously.

Shared lexical/vector infrastructure has one material limit: lexical fallback works for a vector operation failure, not for total loss of the shared cluster. Accepted simplicity requires replicas, admission control, separate query concurrency pools, and realistic N−1 testing. If sustained vector workload demonstrably harms lexical isolation despite these controls, splitting becomes a later evidence-driven decision.

Runbooks define owner, signal, emergency switch, data correctness consequence, rollback path, and replay/reconciliation command contract. Test fault injection for every mandatory dependency, a stale-but-healthy upstream, cache loss during bursts, out-of-order deletion/recreation, node loss during reindex, and config rollback under live cursors. Do not equate `200` with success: a degraded response lacking required stock guarantees belongs in a separate SLI.

## 25. Observability

Use OpenTelemetry instrumentation and a self-hosted collector, export metrics to the existing Prometheus/Grafana environment, traces to an existing compatible trace store (or a small Tempo deployment if none exists), and structured logs to the existing log backend. Avoid deploying three new observability clusters merely to match a reference diagram. OpenTelemetry provides vendor-neutral traces, metrics, and logs as interoperable signals. [OpenTelemetry documentation](https://opentelemetry.io/docs/concepts/signals/).

### 25.1 SLIs and dashboards

| Dashboard | Metrics and diagnostic slices |
|---|---|
| Serving SLO | Admitted and offered QPS, 2xx/4xx/5xx/429, timeout/cancel rate, end-to-end P50/P95/P99 by cache status/query class/tenant tier; gateway and server durations separately |
| Search path | Normalization/correction counts, expansion budget used, lexical/vector latency and candidates, branch timeouts, fusion/ranking/hydration durations, optional feature hit/miss, confidence and stopping reasons |
| Freshness/correctness | Source heartbeat age, contiguous source checkpoint age, inbox age, consumer offsets, projection lag, refresh-visible index watermark, offer verification age, stale offers suppressed, tombstone delay, version conflicts |
| Engine/capacity | CPU, run queue, heap/GC, resident/off-heap memory, page-cache pressure, disk IOPS/latency/free space, segment merges, vector query cost, thread queue/rejections, shard balance and replica health |
| Cache/features | Hit/miss by layer, saved retrieval time, key count/evictions, bytes/tenant, stale hits rejected, refresh collisions, PostgreSQL fallback QPS/latency, feature age/coverage |
| Indexing/enrichment | Accepted/projected/indexed/quarantined rates, retries, backlog age, coalescing rate, image/model coverage, CPU/GPU throughput, full-build progress, alias generation and manifest consistency |
| Quality | Zero-result versus no-trustworthy-result versus freshness-unavailable; zero-click, reformulation, time to successful click, carts/purchases per eligible session, position CTR, judged NDCG/Recall, known/anonymous cohorts |
| Learning/privacy | Impression/action join completeness, event drops/duplicates/bots, propensity support, label maturity, profile/consent coverage, erasure backlog and age, retained-data policy violations |
| Config/experiments | Active version distribution, rejected publish, canary/holdout metrics, treatment imbalance, exposure and telemetry completeness by variant |

Never use query text, product ID, user ID, session ID, or request ID as Prometheus labels. Use bounded labels for status, branch, query class, selected high-level category and tenant tier; per-tenant labels are acceptable only while cardinality is controlled. Detailed IDs belong in access-controlled logs/traces and sampled diagnostic stores. Query distributions use top-K privacy-filtered aggregates and length/language/frequency buckets.

### 25.2 Tracing and logs

One trace spans gateway admission, config pin, normalization/understanding, candidate cache, optional category/query encoding, parallel lexical/semantic/image calls, feature/profile read, fusion, current offer validation, rank/diversify and serialization. Each span records its deadline, result count, relevant version, cache/degradation code, and cancellability. Link ingestion traces by event/operation ID from inbox acceptance through projection, derivation, bulk-index acknowledgement and refresh-visible checkpoint. A successful bulk acknowledgement is not necessarily search visibility, so instrument both milestones.

Use default trace sampling around 1% for healthy traffic and tail-sample errors/slow requests under a fixed ingestion budget; exact rates are load-tested. Keep aggregate latency metrics unsampled. Structured logs include timestamp, service/build, tenant scope, request/trace/event IDs, config/index/model versions, outcome, durations, candidate counts, and redacted error class. Raw queries and profiles are off by default. Diagnostic retention/permissions follow Chapter 17; a log body must never contain credentials, query URLs with tokens, or checkout customer details.

### 25.3 Alerts and response

Set an initial 99.9% monthly successful-search availability objective for valid admitted requests, separately reporting admission rejection and offered traffic to avoid hiding overload. Set the specified P95 <400 ms and P99 <800 ms as external latency objectives under the validated workload; chart cache-cold and degraded modes independently. Alert on multi-window error-budget burn, not a single slow request. Examples to tune during soak testing: P95 >400 ms for 10 minutes with minimum traffic; P99 >800 ms sustained; optional semantic failure >5% for 10 minutes; disk free <25% with decreasing headroom; growing oldest backlog beyond freshness target; no valid offer heartbeat approaching its 30-second safety deadline. Paging requires user impact or imminent data loss; model-quality drift and image backlog generally create tickets.

A stale-upstream alert must fire even when Kafka lag is zero. An isolated partition/entity gap remains visible rather than disappearing in averages. Page on any observed tenant leak or false verified-purchasability decision. Use synthetic Persian queries, known stock changes, deletions, and model/brand probes in a dedicated monitored fixture tenant; production-safe probes must not pollute behavioral aggregates. Set ownership for serving, catalog freshness, relevance, ML enrichment, privacy, and configuration so each alert has a responder.

## 26. Security

Implement tenant/security boundaries in V1 even though the first deployment serves only Tapsi Shop. This does not require tenant-specific microservices. Derive tenant identity and scopes from authenticated credentials, namespace every row/cache key/event/object path/index alias, and prevent caller-supplied index names, arbitrary SQL/search DSL, or cross-tenant model/behavior lookups.

| Boundary | Required control |
|---|---|
| Public/customer integration | TLS; short-lived audience-bound service tokens or rotated scoped API keys at gateway; separate browser search/session tokens from ingestion/admin credentials |
| Service-to-service | Workload/service identities, mutual TLS where supported by existing platform, least-privilege broker/database/search roles, network segmentation; no need to add a service mesh solely for V1 |
| Search authorization | Server-side mandatory tenant/visibility/market filters plus current suppression gate; authorize item/offer detail and debug calls, not only collection endpoints |
| Index/data access | V1 separate tenant index namespace for the large first tenant; backend credentials limited to its intended aliases; PostgreSQL composite tenant keys and optional RLS defense in depth; object/broker ACL namespaces |
| Admin/config | Role separation, strong admin authentication, least-privilege fields, optimistic concurrency, immutable audit trail, reviewed production publish, narrowly scoped emergency switch |
| Abuse/resource use | Per-tenant/client rate and concurrency caps, query byte/token limits, bounded fuzzy/regex-like expansion, filter count, top-K/page/cursor limits, restricted explain endpoints, request cancellation |
| Behavior/identity | Pseudonymous scoped tokens, consent gates, trusted server purchases, fraud/bot filtering, retention/erasure workflow; no cross-tenant identity graph |
| Secrets/artifacts | Secret manager or existing Kubernetes secret controls, encryption at rest/backups, key rotation, pinned image/model hashes, dependency/license manifest, trusted artifact mirror and deployment validation |
| Logs/exports | Redaction at source, restricted query diagnostics, no PII/credentials in labels, encrypted transport/storage, export permissions and retention audit |
| Images/remote URLs | Isolated allowlisted fetch worker, no serving-tier arbitrary URL fetch, DNS/IP/redirect validation, private/link-local/metadata address denial, byte/pixel/time/decompression limits, media-type validation and safe decoding |

The threat model includes broken object authorization, resource exhaustion, and SSRF from image fetching; these are recognized API risks, and the controls above are specific design responses. [OWASP API Security Top 10](https://owasp.org/API-Security/editions/2023/en/0x11-t10/).

PostgreSQL RLS, if enabled, is defense in depth: use a non-owner application role without `BYPASSRLS`, scope transactions carefully, and test pooled-connection tenant reset. PostgreSQL documents that table owners and bypass roles are normally exempt from row policies; enabling a policy alone is not a complete tenant isolation proof. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html). Index alias names alone are also insufficient authorization: prohibit bypass with raw concrete-index requests and test enforced tenant predicates for every API path, batch, retry, snapshot, and export.

Later shared-index small tenants require mandatory tenant filters, tenant-aware routing and negative isolation tests; large/noisy tenants can receive separate shard/index groups or dedicated clusters without API changes. Apply tenant quotas to ingestion backlog, behavior logs, model jobs, index storage and cache memory as well as query QPS. Work queues use fair scheduling so one tenant’s image backfill cannot starve another’s offer updates. Do not train or share cross-tenant behavioral preferences by default; reusable platform code does not imply shared private customer data.

Treat catalog strings, synonyms submitted by editors, model outputs, image metadata and agent inputs as untrusted. Escape display content, validate attribute types/lengths, disallow executable config and unsafe regex rules, and sandbox image decoding. Fetch redirects must repeat address validation to prevent an approved URL redirecting to a metadata endpoint. Read-only search/agent credentials cannot publish settings, ingest products, impersonate users, or purchase products. Test credential rotation, expired tokens, replayed event IDs, permission revocation during cursor pagination, cross-tenant cache collisions, and restores that must honor deletion ledgers. Security review should confirm the implementation against these concrete boundaries before production migration.
