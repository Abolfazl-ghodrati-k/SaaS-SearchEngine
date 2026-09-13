## 29. Search Evaluation

Evaluation is a release dependency, beginning before the new search engine is built. Measure the incumbent, each proposed retrieval stage, and the complete user journey against the same catalog, query population, eligibility rules, and attribution definitions. The targets below are proposed engineering acceptance criteria; they are not measurements of Tapsi Shop's current system.

### 29.1 Relevance collections

Create three versioned collections:

1. **A representative collection:** begin with approximately 3,000 distinct queries sampled from at least four weeks of privacy-filtered production traffic. Stratify head, torso, tail, categories, devices, language/script, anonymous/known users, and stock/filter conditions. Report both traffic-weighted and query-macro results so popular queries cannot hide poor tail search. Final sample size follows confidence-interval width, not this initial planning number.
2. **A Persian and commerce challenge collection:** initially about 1,000 curated query cases covering Arabic/Persian character variants, digits, ZWNJ, spelling, Finglish, keyboard errors, transliterated brands, exact model identifiers, units, negation, ambiguous brands, constrained queries, and legitimately unavailable products. Include pairs that must normalize together and pairs that must remain different. Include the supplied red Pentel pen example with title-only, structured-color, and image-only evidence variants.
3. **An evolving failure collection:** reviewed zero-result searches, reformulations, complaints, new categories/products, and deliberate irrelevant/meaningless inputs. Keep a frozen release subset separate from the development queue to avoid tuning on the test set.

Pool incumbent, lexical, semantic, hybrid, and manually identified results; randomize presentation and hide engine identity. Persian-speaking assessors grade query-product pairs 0–3: irrelevant, related but does not meet intent, relevant substitute, exact or strong fulfillment. Preserve hard-constraint violations separately: a relevant expensive product still fails an explicit maximum-price requirement. Double-label a sample, measure disagreement, and adjudicate disputed exact-intent cases. Version query, catalog snapshot, stock/price context, judgment guideline, labels, taxonomy, analyzer/config, model, and index generation.

Split by query family and time, keeping variants of the same query and near-duplicate products from leaking between training and evaluation. For category models, also group variants from the same product family. Human judgments are the release authority; behavior contributes examples and weak labels, not automatic ground truth.

### 29.2 Offline scorecard

| Area | Metric and interpretation |
|---|---|
| Ranking | Primary NDCG@10, with gains `2^grade−1` and log discount; report NDCG@5/20 and per-slice paired differences. Queries with no known relevant items form a separate abstention set instead of silently receiving zero NDCG. |
| Exact intent | MRR@10 and HitRate@10 on navigational/model/SKU queries; top result hard-constraint violation count. |
| Retrieval | Judged Recall@100/200, Precision@10, candidate overlap and fusion contribution. Pooling does not enumerate every relevant item in two million products, so label this **recall against judged pools**, not absolute corpus recall. |
| ANN implementation | ANN Recall@K against exhaustive vector search for sampled queries using the same model and filters. This measures ANN approximation error; human-judged semantic relevance is a separate metric. |
| Persian and correction | Beneficial correction precision, coverage, false-correction rate, normalization invariance, preserved-distinction failures, and clean-query regression. Report automatic correction separately from suggestions. |
| Category | Product and query top-1/top-3 accuracy, macro-F1, hierarchical distance, confidence calibration, precision at the auto-boost/auto-filter threshold, and abstention coverage. Test missing and incorrect supplied categories. |
| Confidence/fallback | Relevant-result precision by confidence bucket, harmful widening rate, unnecessary clarification, accepted empty results, and recall recovered by each relaxation stage. A lower zero-result rate is not an improvement if irrelevant exposure rises. |
| Cold start/personalization | Separate anonymous/new-product/new-user cohorts; relevance changes, useful diversity and personalization strength. Exact-intent correctness must remain stable. |
| Image extension | Attribute extraction precision/recall by attribute and category, text-to-image judged retrieval, misleading background/color errors, and recall recovered when textual metadata omits visual evidence. |

Use paired query bootstrap confidence intervals with query-family clustering for offline differences. Bootstrap strata with fixed traffic weights rather than letting the sample's category mix change the comparison. Report label coverage and unjudged-result rates. Freeze the primary metric and critical slices before evaluating a release; exploratory slices generate follow-up work rather than retroactive success criteria.

### 29.3 Online definitions and clean attribution

Use a stable experiment assignment and an opaque signed exposure token linking the served response to `tenant_id`, request ID, result-set ID, config/index/model versions, experiment arm, ordered product IDs and time. A search response is not an impression until the client records actual rendering; individual product impressions require viewport visibility. Deduplicate transport retries by event ID. An omitted click is not proof of a skipped result, and missing client telemetry is not proof of abandonment.

Define the following once, then version the metric specification:

| Metric | Proposed definition |
|---|---|
| Search CTR | Fraction of valid rendered search responses with at least one attributed product click; also show click/impression rate by observed position and exposure. |
| Search Success Rate (SSR) | Fraction of eligible search sessions with a search-attributed add-to-cart or purchase, or a qualified product click with adequate dwell and no immediate same-intent reformulation. Proposed session break: 30 minutes inactivity; proposed dwell/reformulation cutoffs: 20/60 seconds. Validate these proxies against manual sessions before locking them. Missing dwell never counts as satisfied. |
| Conversion | Fraction of eligible search sessions with an attributed purchase within a fixed 24-hour window; mature cohorts before comparison. Report quantities, gross value, cancellation/return-adjusted value separately. |
| Other outcomes | Add-to-cart rate, zero-result and no-trustworthy-result rates, zero-click rate, reformulation rate, time to successful click, and successful sessions per assigned user. Revenue per assigned user is a secondary, high-variance metric. |
| Data quality | Exposure/impression/click join coverage, duplicate rate, client event loss, timestamp skew, missing version fields, allocation ratios, and event delay by arm. |

For causal release analysis, use assignment before retrieval and intent-to-treat denominators containing every eligible assigned user/session, including failed searches. Do not allow the treatment to improve CTR by dropping slow or unsuccessful responses from its denominator. Operational rendered-response CTR remains useful but is insufficient alone.

Carry the search exposure token through click, cart, and order line. Default attribution is the last eligible search-origin product click preceding that product's cart/order within the specified window; record competing touches and do not attribute the same order line to multiple searches in the primary metric. Log assignment separately from exposure. Keep exploration traffic in a separately labeled analysis and training policy. Never fabricate clicks for shadow results.

For behavioral learning, raw CTR by rank is diagnostic, not an unbiased relevance label. Start with shrinkage, minimum support, decay, and bounded boosts; later estimate examination propensities from a small, explicitly reviewed experiment that only swaps similarly relevant eligible results. Record actual selection probabilities. Evaluate clipped IPS/SNIPS with effective sample size and sensitivity to clipping; use doubly robust estimation only when the needed outcome model and support diagnostics exist. Unsupported candidate policies need live testing. The statistical motivation is documented in [Joachims et al., *Unbiased Learning-to-Rank with Biased Feedback*](https://www.cs.cornell.edu/~tj/publications/joachims_etal_17a.pdf).

Exploration must preserve tenant, availability, explicit filters, and a relevance floor; a proposed ceiling is 1% of eligible sessions until quality and privacy review approve more. Use pseudonymous short-lived IDs, redact likely PII from queries, record collection purpose/consent where applicable, and apply retention/deletion to experiment and derived training data. Sensitive query classes are excluded from exploratory training. An identity opt-out receives contextual/base search and remains eligible for privacy-compatible aggregate operational measurement.

## 30. Benchmark Against Existing Search

The stated 2,000,000 requests/day is approximately 23.1 QPS. The stated 500,000 requests over six hours is also approximately 23.1 QPS. Neither establishes the actual peak distribution. Capture one-second and one-minute peaks, burst durations, concurrency, query/filter/top-K mix, cacheability, product update rates, and client retry behavior before sizing or setting a migration date.

### 30.1 Reproducible comparison

1. Record incumbent latency at the same service boundary proposed for the new platform, including errors, deadline expirations, fallbacks and client cancellation. Separately measure browser/network latency where available. Record resource consumption and searchable catalog freshness.
2. Export an approved catalog snapshot and product/category revisions. Preserve the corresponding query timestamp/filter/context. Replaying an old query against today's stock can create an apparent relevance or freshness difference that neither engine caused.
3. Replay privacy-filtered production queries against both engines without behavioral writes or downstream purchases. Use the same content and eligibility rules, then compare identifiers, relevance labels, categories, exact-intent hits, zero-result quality, typo/Persian suites, latency and resources.
4. Decompose new-system results into lexical baseline, lexical with corrections, semantic-only diagnostic, hybrid, category boosts, behavior and personalization. Use ablation reports to justify each added cost. Keep semantic-only diagnostic results out of the serving recommendation.
5. Mirror a sampled, asynchronous, rate-limited fraction of live requests after the old engine has accepted them. Exclude user-specific context unless the benchmark has the necessary privacy controls. Shadow timeouts and queue saturation must never delay the incumbent. Cap shadow QPS and disable mirroring on incumbent saturation.
6. Compare shadow responses by request ID, content/version lag and configuration version. Shadow shows latency, availability, distribution and judged relevance differences. **It cannot demonstrate new-system CTR, conversion or user satisfaction, because users did not see its results.** Those require randomized live exposure.

### 30.2 Required load matrix

| Workload | What the benchmark must establish |
|---|---|
| 250 and 500 QPS sustained | Full 2M-product catalog, representative filters/pagination/long queries, normal writes, and real measured cache mix. Establish resource curves and P50/P95/P99 with error counts. A 30–60 minute steady period after warm-up is a starting procedure, not evidence until run. |
| No/shared-cache failure | Cold process/model startup and cache-disabled serving. Capacity must not depend on an invented 90% cache hit rate. Verify bounded queues and load shedding. |
| Burst ramp | Replay measured bursts; initially test a 1,000-QPS 60-second stress burst to locate saturation. The burst is a characterization workload, not an unmeasured committed capacity claim. |
| N−1 search capacity | Remove one search node while indexing and serving the topology's declared target: 250 QPS for the minimum candidate, 500 QPS for the recommended candidate; let replicas relocate only within controlled bandwidth. Demonstrate the declared lexical degraded envelope and quantify which optional stages are disabled. If full hybrid is required under N−1, size and test that explicitly. |
| Failure combinations | Lose one API instance, Redis, embedding worker/service, event broker, PostgreSQL primary, or one availability domain; test individually and credible combinations. Preserve meaningful quality and record freshness/availability impact. |
| Recovery/rebuild | Full reindex plus incremental writes, model backfill, replay after outage, poison-message isolation, snapshot restore and alias rollback. Measure recovery duration and excess disk/CPU. |

Use an open-loop arrival generator with bounded clients and separately counted scheduling delays so overload does not appear as lower offered traffic. Count timed-out requests as failures, not absent latency samples. Report CPU, resident memory, JVM heap/GC, page faults, disk bandwidth/IOPS, network, vector/index sizes, indexing throughput, query embedding throughput and hardware cost per million searches. Save workload seed, generator host limits, hardware, engine/model versions, config, warm-up and raw histograms with every result.

## 31. Migration Strategy

### 31.1 Proposed release gates

These are initial negotiation points with product, operations and catalog owners. Latency comes from the user's requirement; relevance/business margins express a proposed maximum tolerated loss. P0 must establish current baselines, business sensitivity and achievable sample size before owners accept these values. No gate below is claimed already achieved.

| Gate | Proposed acceptance | Rationale / how measured |
|---|---|---|
| Correctness/security | No open critical tenant leakage, deleted-product resurrection, explicit filter violation, unauthorized config or replay/version correctness defect; all contract/property and critical intent suites pass. | These are correctness requirements, not averaged relevance trade-offs. |
| Healthy latency | P95 <400 ms at the topology's declared load: 250 QPS minimum candidate, 500 QPS recommended candidate; full catalog, representative traffic and normal indexing. Report P50 goal <100–150 ms and P99 goal <800 ms. No hidden timeout exclusions. | Required service boundary must be agreed. Both topology sizes are unmeasured estimates until this gate passes. Percentiles of stages are not added to prove end-to-end latency. |
| Availability | Proposed 99.9% monthly eligible-search success SLO; meaningful lexical degraded results can satisfy availability, but marked failures, rejected eligible traffic and fabricated-success empty responses cannot. | Request-based error budget is 0.1% of eligible requests; 43.2 minutes in 30 days is only the equivalent under uniform traffic. Availability SLO is separate from optional semantic coverage and relevance/freshness SLIs. |
| N−1 | At the topology's declared 250/500-QPS target after losing one search node, preserve the latency/error envelope using declared optional-feature shedding; pass explicit lexical relevance checks. | Full hybrid at 500 QPS under failure is a stronger and more expensive promise. Record it separately; do not imply it from healthy measurements. |
| Price/stock freshness | Durable accepted-event → search visibility: proposed P95 ≤5 s and P99 ≤15 s. Measure upstream commit → durable acceptance and end-to-end visibility separately; P0 negotiates the upstream budget. Current offer claims require source coverage/checkpoint verification within the configurable 30 s hard age. | A recent cache read or applied event is not proof that unseen source changes are absent. Hard-bound breach hides current price/availability claims or rejects requests requiring current offers, according to the response contract; it never renews age by rereading old data. |
| Metadata freshness | Proposed P95 ≤60 s and 99.9% ≤5 min; deletion/takedown uses the stricter commercial-data class. | Slower text/image/model backfills have separate budgets. Owner-agreed policies override this proposal. |
| Offline relevance | Primary NDCG@10 point estimate ≥incumbent; one-sided 95% paired lower confidence bound on absolute difference >−0.01; each preregistered critical slice passes its agreed bound, and no unresolved severe exact-intent regression. | A one-point tolerance on a 0–1 scale is a proposed uncertainty/impact margin, not permission to silently degrade a vital category. Seek positive improvement, particularly in Persian/typo and tail queries. |
| Zero-result quality | Valid zero-result rate does not increase materially; recovered results pass human relevance thresholds. Proposed harmful-recovery rate <1% on the labeled fallback suite. | Keep legitimately empty inventory and meaningless queries separate. No arbitrary reduction target can be justified before the baseline exists. |
| Online relevance/business | One-sided 95% lower bound on relative SSR lift >−1%, search CTR >−1%, and attributed purchase-conversion lift >−2%, with valid attribution and matured outcomes. | Proposed non-inferiority limits balance sensitivity and sample cost; product may require zero tolerated loss. “Not statistically significant” is not non-inferiority. |
| Operations | Verified backup restore, failover, replay/reconciliation, index/model/config rollback and controlled load shedding; no unresolved high-severity incident in the agreed soak period. | A proposed 14-day soak should include ordinary peaks and a representative trading cycle. Longer seasonal validation may be needed. |

Index lag is its own SLI: queue lag, verified source-coverage age, durable ingestion age and searchable revision lag must all be visible. A near-zero consumer lag does not establish freshness if the upstream stopped publishing. Use end-to-end sentinel updates and per-tenant source watermarks with explicit revision/checkpoint coverage; do not use the maximum consumer timestamp as proof that every product is current. Measure hard-freshness suppressions, failed authoritative refreshes and coverage loss. A system that hides most products to avoid stale-price errors has degraded usefulness and must not claim an unqualified healthy state.

Availability and freshness can conflict during upstream failure. Serve content only within each allowed stale window; for price/stock beyond the hard bound either obtain bounded authoritative validation through the integration adapter or apply the documented suppression/unknown-availability policy. Never make the full catalog database a synchronous per-search dependency. If this prevents useful fulfillment of an eligible request, count it as a freshness/availability failure according to the declared response contract; do not reset the clock by recaching old data. Use multi-window burn-rate alerts and stop rollout when either error budget is burning too quickly.

### 31.2 Statistics and traffic allocation

Assign users stably using a tenant-specific keyed hash; assign anonymous sessions stably with a privacy-compatible identifier and avoid switching an active session across engines. Keep ranking exposure and telemetry behavior equal. Start with A/A instrumentation verification. Check sample ratio mismatch, differential missing joins, bots, carryover, catalog mix and outcome maturity before interpreting lifts. A detected SRM invalidates the result until explained and repaired; see [Microsoft Research's SRM diagnosis study](https://www.microsoft.com/en-us/research/publication/diagnosing-sample-ratio-mismatch-in-online-controlled-experiments-a-taxonomy-and-rules-of-thumb-for-practitioners/).

Pre-register primary SSR, non-inferiority guardrails, assignment unit, eligibility, margins, confidence method, stopping rule and minimum full business cycles. Analyze with user-clustered uncertainty when a user creates multiple sessions; account for stratification and skewed conversion/revenue. Use a fixed-horizon analysis or a specified sequential method. Continuous dashboard watching is not permission to stop at a favorable p-value. Requiring all preregistered safety guardrails to pass does not justify cherry-picking one positive secondary metric.

Traffic volume alone does not determine test duration. For illustration only, with a hypothetical 3% conversion rate and a 2% relative non-inferiority margin (0.06 percentage points), a one-sided 5% test at 80% power requires roughly one million **independent** observations per arm under a simple equal-arm binomial approximation. Repeated-user clustering, delayed conversions and small treatment allocations can increase the requirement substantially. Actual rates and assignment-unit counts are unknown; 2M searches/day is not 2M independent users/day. P0 must calculate power using real baselines before approving the margin or schedule.

### 31.3 Rollout and rollback

1. **Offline acceptance:** compare frozen content and judgments; correctness and critical slices pass. Keep incumbent primary.
2. **Shadow:** increase a bounded asynchronous sample as capacity allows; compare latency, errors, index coverage and judged deltas. Shadow writes no behavior-training labels.
3. **Internal and 1% canary:** verified assignment, telemetry and immediate operational guardrails. This step checks safety and joins; it is usually underpowered for purchases.
4. **5–10% then randomized 50/50 experiment:** ramp only after declared observation windows pass. Freeze material config/model changes during each confirmatory experiment. Preserve an uncontaminated holdout and adequate outcome maturation.
5. **Progressive 25/50/100% service migration as applicable:** progress only when offline, operational and statistically powered online gates pass. If earlier experiment exposure was already 50%, do not pretend another 50% step adds causal evidence; use it for operational soak.
6. **Retire incumbent:** continue feeding both indexes throughout the rollback window, proposed at least 14 days after full cutover. Verify completeness and retained log offsets before stopping the old pipeline. Retain required snapshots and documented restore procedures.

Rollback routes new requests to the incumbent through one traffic-control switch and restores the previous last-known-good config/model/index manifest. Do not replay already-rendered exposure as if it came from the old engine. Invalidate versioned candidate keys by generation, pin in-flight cursors to their old generation until expiry, and retain event checkpoints for forward recovery. Rehearse rollback time and behavior before first user exposure. Operational rollback can trigger immediately on severe correctness or SLO incidents; a disappointing business result follows the preregistered statistical rule unless emergency harm warrants stopping early.

## 34. Risks and Open Questions

| Assumption / risk | Impact and decision | Evidence or owner needed |
|---|---|---|
| “500k between 10:00–16:00” describes a peak | It has the same average as the stated daily volume. Size from measured one-second bursts, query cost and update concurrency; retain 250–500 QPS as the explicit initial capacity target. | Traffic histograms, campaign peaks, retries, tenant/API breakdown. |
| More retrieval always improves search | Larger candidate pools increase CPU and permit weaker matches. Add a generator only with measured incremental relevant recall; stop widening when confidence is insufficient. | Labeled failure cases and per-generator ablations. |
| Persian support means one analyzer | Normalization is necessary but does not solve brand transliteration, units, IDs or colloquial language. Maintain curated tested knowledge and measured correction precision; accept intentional abstention. | Persian relevance owner and annotation budget. |
| An open embedding model will work well enough | Multilingual support is not proof of Persian retail quality or query throughput. Benchmark the chosen small CPU model on actual queries and product text; keep lexical deployment usable. | Model license, corpus evaluation, CPU/quantization benchmarks. |
| Real-time stock with a disconnected upstream | No cache strategy can guarantee unseen updates. Negotiate publish latency, per-field hard staleness and suppression semantics; checkout remains the transaction authority. | Catalog owner, upstream SLA, stock/reservation meaning. |
| Canonical product identity is obvious | Product, variant, merchant offer and SKU may differ. Wrong granularity causes duplicated results, stock errors and invalid event ordering. | ID ownership, offer aggregation and deletion rules before schema approval. |
| Upstream emits useful revisions | Wall clocks alone cannot reliably order independent writers. Require entity/commercial-field revisions or adapter-assigned durable sequencing and reconciliation. | .NET adapter contract, bootstrap/replay boundary, price-stock transaction semantics. |
| Strong high-availability requirements are cheap | Replicas, failure domains, disk headroom and spare CPU have real cost. A topology proven at 500 healthy QPS does not prove 500 QPS during node loss or rebuild. | Budget, failure-domain map, accepted degraded envelope and RTO/RPO. |
| Search freshness can be inferred from Kafka lag | Empty queues can coexist with stopped publishers or stuck individual entities. Require source watermarks, sentinel checks and DLQ-age alerts. | Upstream observability and source reconciliation access. |
| Behavior is unbiased truth | Positions, price, promotions, selection, fraud and unavailable inventory confound clicks. Delay learned ranking until exposure instrumentation and controlled comparisons exist. | Attribution, propensity support, bot exclusions, privacy review. |
| Image color is product color | Backgrounds, packaging and multi-variant images can contradict the offered variant. Keep confidence/provenance and category-specific extraction gates; async failures cannot block text. | Representative image labels, image/variant mapping and usage rights. |
| Almost everything can be hot-configured | Analyzer mappings, embedding dimensions and incompatible schemas need new generations. Validate tuning envelopes and explicitly classify rebuild-required changes. | Named config owners, revision audit, rollback drills. |
| Existing Kubernetes/Kafka implies spare capacity | Shared-cluster quotas and correlated failures can defeat the plan. Reuse only after capacity and ownership checks; optional Redis is justified by measured benefit. | Platform inventory, support ownership and outage history. |
| Migration gates can be fixed before baseline | A one-percent relative business loss might be unacceptable or statistically impractical to exclude. The proposed margins require owner acceptance and power analysis; insufficient evidence keeps incumbent primary. | Current CTR/conversion/SSR, independent-user counts and financial sensitivity. |
| Tenant ID alone provides isolation | It is necessary but insufficient. Scope every lookup, cache/config key, event and credential now; defer broad self-service tenancy until quotas and adversarial isolation tests exist. | Authentication integration, data-residency and retention requirements. |

Other decisions to close in P0: currency and price-unit representation; category DAG versus single-parent tree; facet semantics; variant deduplication; treatment of unavailable offers and takedowns; maximum top-K/page depth; source reconciliation frequency; regional inventory context; admin staffing; accessible annotation tooling; retention/deletion obligations; and incumbent rollback support duration.

## 35. MVP

The minimum trusted production release is **high-quality Persian lexical search with reliable catalog synchronization, configurable relevance, measured outcomes and rollback**. It is an intermediate production stop, not the completed requested hybrid platform. If this release cannot meet the existing engine's relevance and business gates—particularly where the incumbent already has useful semantic coverage—it remains shadow-only until the hybrid release closes the gap.

| MUST HAVE for a production traffic slice | SHOULD HAVE soon after the foundation | FUTURE / separately gated capability |
|---|---|---|
| Independent tenant-scoped API; structured filters and safe pagination; CPU lexical retrieval; strong title/brand/category/attribute scoring; Persian normalization preserving identifiers; curated aliases; conservative typo recovery; explicit empty/low-confidence semantics. | Measured semantic retrieval and RRF hybrid fusion; query embedding cache if useful; calibrated query/product category predictors. **Lexical + semantic support is mandatory before declaring the overall hybrid platform complete.** | Heavy rerankers/LTR, learned correction, advanced long-term personalization, broad multi-tenant self-service and dedicated tenant placement. |
| API/event transport adapter; durable idempotent inbox/outbox; version/order handling; deletes; bulk snapshot and incremental indexing; reindex generations and replay/reconciliation; per-field freshness enforcement. | Fine-grained invalidation optimizations; more comprehensive alias tooling; optional shared Redis; automated relevance reporting and admin UI. | Asynchronous image features, multimodal candidate retrieval, optional GPU batch acceleration. |
| Versioned validated auditable config and knowledge; last-known-good rollback; index backups/restore; authentication/authorization and isolation tests; PII minimization; bounded requests and resource quotas. | Carefully bounded, bias-aware global behavior boosts after adequate signal collection. | Neural personalization, complex feature-store infrastructure, streaming training and bandit optimization. |
| Search/request/exposure contracts and minimal rendered-impression/click/cart/purchase telemetry; traces, latency/error/freshness dashboards; offline suite; comparison with incumbent; controlled canary/A/B evidence for migration. | Explain tooling that helps analysts compare configurations and inspect query failures. | Advanced experiment platform and model registry UI; structured external-agent integrations beyond the base machine-readable API. |
| Load, N−1/degradation and recovery verification for the declared topology; operator runbooks; reliable lexical fallback for every optional feature. | Tune full hybrid under N−1 if measured business value justifies additional headroom. | Higher capacity and cross-region operation after measured demand and explicit reliability requirements. |

Core contracts already include model/config versions, confidence, detected entities and clarification fields, so later capabilities extend an existing interface. Do not postpone catalog correctness, security, measurement or recovery into a final “hardening” phase.

## 36. Development Roadmap

Phase IDs are dependency identifiers, not promised calendar weeks. Each phase ends with an independently reviewable artifact and go/no-go decision. Performance numbers must come from the shared full-catalog benchmark rather than isolated laptop demonstrations. Across all phases, applicable tenant isolation, correctness, relevance and latency suites remain mandatory; the entries below name the additional focus.

**Dependency graph:** P0 → P1 → P2; P2 → P3 and P4; P4 → P5; P3 → P6 → P7; P4 → P8 → P9; P4 → P10; P4+P6 → P11; P3 → P12, with any deployed optional feature included in P12's capacity matrix. P3 permits a lexical production stop only if migration gates pass; P4 is the first complete text-hybrid release. P5–P12 are selectively ordered by measured value and staffing, not all started simultaneously.

### P0 — Baseline, contracts and acceptance agreement

- **Objective/components:** establish incumbent scorecard, catalog/query sampling plan, benchmark harness design, glossary, transport-neutral schemas and decision log; no new retrieval implementation.
- **Dependencies:** architecture approval; named catalog, search relevance, operations, analytics and privacy owners; read-only incumbent/data access.
- **APIs:** draft search, catalog upsert/delete/bulk, category, event-envelope, rendered-exposure/behavior and config contracts; error/version semantics and compatibility policy.
- **Data:** approved representative catalog export, revisions, query/traffic sample, incumbent responses, availability/price rules and aggregate conversion baselines.
- **Tests:** schema examples and malformed/duplicate/out-of-order contract cases; annotation agreement pilot; replay privacy checks; inventory the incumbent's failure behavior.
- **Performance benchmark:** measure incumbent QPS/latency/resources/freshness and actual burst/update distribution; define 250/500-QPS and N−1 workload specifications.
- **Relevance benchmark:** produce initial frozen judgments and Persian challenge cases, score incumbent, identify critical slices and calculate experiment power.
- **Observability:** specify metric denominators, stage boundary, exposure joins, lag sentinels, dashboards and trace fields.
- **Exit:** approved contract pack, reproducible incumbent baseline, acceptance margins/SLO ownership and prioritized gaps; missing data documented rather than invented.
- **Risks:** inaccessible logs, skewed samples, unclear product/offer semantics, missing revisions and unmeasurable purchase attribution.

### P1 — Search foundation and correct catalog projection

- **Objective/components:** Python modular API and worker service, OpenSearch lexical index, PostgreSQL canonical projection/inbox/outbox/config, API plus existing-Kafka adapter, bulk bootstrap and incremental indexing.
- **Dependencies:** P0 contracts and source revision/checkpoint agreement; deployment and secret-management foundations.
- **APIs:** implement basic search/filter/cursor, catalog/category API/event equivalence, operation status, config revisions and health/readiness; establish exposure/event collection contract in the client integration.
- **Data:** representative then full 2M-product catalog, taxonomy, source revisions, deletes/tombstones, snapshot boundary and replayable updates.
- **Tests:** duplicate/reorder/property tests, crash after every durable boundary, poison events, stale revision rejection, partial update races, tenant authorization, initial rebuild/catch-up and generation switch.
- **Performance benchmark:** bulk ingest throughput and disk growth, incremental visibility lag at expected/peak writes, lexical query baseline and backpressure under concurrent indexing.
- **Relevance benchmark:** exact-title/brand/model retrieval, structured filter correctness and category/variant dedup sanity; quantify gap to incumbent.
- **Observability:** ingestion stages, per-entity/source lag, DLQ age, document coverage, query traces, source watermarks, accepted-versus-applied revisions.
- **Exit:** complete searchable projection, deterministic replay and delete correctness; index switch/rollback verified; restricted test traffic only.
- **Risks:** index mapping growth, offer identity mistakes, snapshot race gaps and underestimated update fan-out.

### P2 — Persian lexical relevance and trustworthy fallback

- **Objective/components:** reviewed Persian analyzer/normalizer, protected IDs/units, curated scoped aliases, conservative correction, phrase/prefix/fuzzy controls, field scoring, confidence/abstention and explain tooling.
- **Dependencies:** P1 index, config versioning and reliable data; Persian relevance owner.
- **APIs:** return normalized interpretation, applied correction, alternatives, confidence and facets; authorized explain; knowledge/config validate/preview/publish/rollback.
- **Data:** P0 judgments, brand/category vocabulary, common misspellings and contrast pairs; no unreviewed behavioral synonym promotion.
- **Tests:** normalization idempotence and preserved distinctions, correction thresholds, no-result honesty, constraints under fallback, config validation and old-generation compatibility.
- **Performance benchmark:** preprocessing/fuzzy worst cases, bounded fallback count, cold/warm lexical P95 at 250/500 QPS, maximum safe candidate counts.
- **Relevance benchmark:** incumbent comparison across Persian, exact intent, tail, typo and mixed-script slices; harmful corrections and broadened-result precision.
- **Observability:** transformation/correction/fallback counts by version, abstention rate and slow-query samples with redaction.
- **Exit:** offline lexical relevance gate and latency allocation pass; severe exact-intent failures resolved; usable internal search stop.
- **Risks:** alias over-expansion, fuzzy cost, morphology destroying model tokens and overconfident empty-result rescue.

### P3 — Production reliability, measurement and safe lexical migration

- **Objective/components:** multi-instance service, replicas/restore, freshness policies, admission control, degraded modes, optional measured-benefit caching, minimal A/A and stable A/B routing, analytics joins and operator runbooks.
- **Dependencies:** P2; source freshness agreement; client impressions/clicks and server cart/purchase attribution. If lexical quality misses a migration gate, P4 precedes production cutover.
- **APIs:** signed exposure IDs, idempotent behavior ingestion/status, operational/config rollback controls, structured degraded responses and privacy deletion workflow.
- **Data:** production-shaped replay/shadow sample, load distribution, mature outcomes, baseline assignment units and retention policy.
- **Tests:** restore, broker/DB/cache/search/API failure, node loss, reconciliation, hard staleness, tenant abuse/rate limits, A/A allocation/join checks and one-switch rollback.
- **Performance benchmark:** full load matrix including the topology's declared 250/500-QPS target healthy and N−1 with declared lexical degradation; no-cache serving; rebuild/restore and recovery throughput.
- **Relevance benchmark:** offline gates plus shadow labeling; then adequately powered live non-inferiority guardrails and degraded-lexical slice quality.
- **Observability:** SLO/error budget dashboards, end-to-end lag, degradation reasons, assignment/exposure telemetry, conversion maturity and privacy processing status.
- **Exit:** section 31 gates, operator drills and staged migration pass; trusted lexical MVP. Otherwise incumbent remains primary and gaps become P4 work.
- **Risks:** hidden client event loss, cache dependency, insufficient N−1 headroom and underpowered business conclusions.

### P4 — CPU semantic retrieval and complete text hybrid

- **Objective/components:** benchmark small self-hosted multilingual embeddings, versioned asynchronous product embedding/backfill, bounded CPU query inference, integrated OpenSearch ANN, parallel lexical/vector generation and RRF fusion with lexical fallback.
- **Dependencies:** P2; P3 production controls before live release. Begin with multilingual-e5-small as the benchmark candidate; no assumed quality or throughput guarantee.
- **APIs:** existing search gains semantic configuration, model version/debug fields and opt-out; admin model/index generation validation and activation.
- **Data:** product text with stable embedding input hashes, representative Persian queries, judgments and exact-vector recall subset.
- **Tests:** query/document encoder compatibility, correct prefixes/pooling/tokenization, dimension/version mismatch rejection, stale job rejection, embedding outages and generation rollout/rollback.
- **Performance benchmark:** per-core query embeddings at production concurrency, cold/cache-miss inference, ANN recall/cost curves with filters, backfill rate/disk headroom, healthy hybrid at the topology's declared 250/500-QPS target and N−1 lexical fallback.
- **Relevance benchmark:** lexical-versus-hybrid ablations, semantic-only diagnostic, ANN approximation recall, human-judged tail/typo gains and exact-intent non-regression.
- **Observability:** model coverage, inference queue/deadlines/cache, vector misses/errors, candidate contribution and semantic-disabled share.
- **Exit:** measured incremental benefit and all live release gates pass; lexical always works without the model. This is the first complete text-hybrid platform stop.
- **Risks:** Persian domain mismatch, CPU inference saturation, vector memory, broad semantic false positives and inconsistent model generations.

### P5 — Product and query category intelligence

- **Objective/components:** simple calibrated classifier/centroid baseline using taxonomy/title/attributes and available embeddings, asynchronous product predictions, bounded query-category soft boosts and configurable hierarchy expansion.
- **Dependencies:** P4, reliable taxonomy and catalog truth; simpler lexical/rules baseline retained for comparison.
- **APIs:** prediction metadata, candidate category/path/confidence, protected supplied category, admin thresholds and review/override endpoints.
- **Data:** reviewed category labels, product-family/time split, category aliases and low-confidence examples across 2k categories.
- **Tests:** taxonomy revisions, parent moves, missing/misclassified products, no silent truth overwrite, empty predicted subtrees and hard-filter safeguards.
- **Performance benchmark:** query inference overhead, batch prediction speed and subtree/boost query cost under the existing budget.
- **Relevance benchmark:** macro-F1/top-K/calibration and search NDCG/recall delta; wrong-category robustness and abstention precision.
- **Observability:** confidence/drift/abstention by category, supplied-versus-predicted conflict and boost contribution.
- **Exit:** calibrated soft boosts improve held-out/live results; hard filters remain disabled unless independently justified by high-precision evidence.
- **Risks:** long-tail category sparsity, taxonomy drift and recall destruction by overconfident predictions.

### P6 — Bias-aware behavioral intelligence

- **Objective/components:** reproducible batch aggregation, smoothing/decay/minimum support, query/category/product popularity, bounded relevance-gated boosts; optionally a narrowly scoped propensity experiment.
- **Dependencies:** P3 accurate exposure and outcome joins with sufficient history; applies to lexical or hybrid serving. No online dependency on raw analytics storage.
- **APIs:** versioned behavioral feature snapshots and admin weights/windows/caps; exposure policy/propensity fields when exploration is enabled.
- **Data:** validated impressions/clicks/cart/purchase/returns, source ranking and prices/stock at exposure, bot filtering and mature attribution windows.
- **Tests:** dedup/retraction and late events, point-in-time joins, return corrections, cold-start defaults, feature expiry, privacy erasure and popularity/relevance cap invariants.
- **Performance benchmark:** events/day throughput including per-result impressions, batch completion/freshness, serving snapshot lookup cost and expired-feature fallback.
- **Relevance benchmark:** offline ablation and bias/support diagnostics, long-tail exposure and exact-intent invariants; live SSR/conversion non-inferiority and useful uplift.
- **Observability:** join/label coverage, feature age/support, cap activations, propensity effective sample size, drift and cohort exposure.
- **Exit:** evidence of benefit with stable attribution, bounded relevance impact and base-ranking fallback; otherwise collect signals while boosts remain off.
- **Risks:** position/selection bias, feedback loops, fraud, sparse query pairs and unbounded aggregation cardinality.

### P7 — Session and optional user personalization

- **Objective/components:** short-lived session intent followed by consent-compatible decayed category/brand/price affinities; cheap bounded reranking inside a relevance-qualified candidate set.
- **Dependencies:** P6 and approved identity/retention/deletion policy; anonymous baseline remains fully supported.
- **APIs:** optional opaque subject/session reference and personalization opt-out; authorized explanation and preference deletion/status.
- **Data:** point-in-time session and known-user features with purpose/expiry metadata; dedicated anonymous/new-user evaluation cohorts.
- **Tests:** cross-user/tenant key isolation, opt-out/erasure, stale/missing preference fallback, changed-intent queries and exact-item protection.
- **Performance benchmark:** reranking latency/concurrency, bounded feature lookup timeout, candidate-cache reuse and per-user memory growth.
- **Relevance benchmark:** within-relevance ordering, cold-start non-regression, session success and diversity; randomized user-level outcome comparison.
- **Observability:** personalization coverage/strength, feature age, timeout/opt-out rate and cohort metrics without identity labels in monitoring.
- **Exit:** measurable benefit with privacy tests and baseline fallback; long-term layer can remain off if session context provides equivalent value.
- **Risks:** intent lock-in, shared-device identities, leakage and weak value relative to complexity.

### P8 — Asynchronous image enrichment

- **Objective/components:** image-change jobs, bounded fetch/decode validation, resumable CPU/optional GPU workers, image hashes and model-versioned attributes/embeddings, batch windows and backlog quotas.
- **Dependencies:** P4 generation conventions and object/blob artifact storage; catalog image/variant mapping and rights review.
- **APIs:** image reference/version events, job/model status and reprocess controls; textual search API behavior stays available throughout backfill.
- **Data:** representative product images and human attribute labels including background/packaging/variant traps.
- **Tests:** SSRF/oversized file defenses, corrupt images, retry/resume, duplicate/outdated jobs, image replacement/deletion and worker/GPU loss.
- **Performance benchmark:** CPU/GPU throughput, memory, queue clearance and batch cost; image jobs must not reduce search-serving capacity.
- **Relevance benchmark:** color/object/attribute precision by category and confidence calibration; no automatic text indexing below validated thresholds.
- **Observability:** queue age, failure type, artifact/model coverage, processing cost and version drift.
- **Exit:** accurate traceable attributes and complete job lifecycle; optional enrichment works independently of serving availability.
- **Risks:** misleading colors, wrong variant linkage, image quality, licensing and unaffordable CPU fallback throughput.

### P9 — Multimodal retrieval and visual attributes

- **Objective/components:** index validated visual metadata, separate compatible multimodal vector field/generation, self-hosted text-to-image query encoder and a bounded optional retrieval branch fused with text candidates.
- **Dependencies:** P8 quality gates and P4 fusion/deadline framework; compatible shared text-image model space, never compare arbitrary text/image vectors.
- **APIs:** existing text search supports image evidence weights/flags/explanations; future query-by-image is a separately scoped upload/async contract if needed.
- **Data:** image-only-evidence queries, labeled distractors and structured-versus-visual attribute contradictions.
- **Tests:** visual provenance precedence, incompatible embeddings, partial coverage and image/vector/query-encoder failure; preserve explicit filters and text-only operation.
- **Performance benchmark:** extra vector memory/search latency and query encoder CPU at concurrency; backfill alongside serving and N−1 stage shedding.
- **Relevance benchmark:** red-pen and similar missing-text attribute recall, Precision@10, harmful color/object matches and text-only non-regression.
- **Observability:** unique relevant visual contribution, low-confidence visual exposure, encoder fallback and coverage by category/model.
- **Exit:** incremental measured search value and operational gates pass; otherwise keep enrichment available for catalog review only.
- **Risks:** visual ambiguity, heavier query encoding and cost without useful retrieval gain.

### P10 — Structured agent integration and clarification contract

- **Objective/components:** consumer SDK/examples and contract conformance for natural language plus explicit constraints; rules-based entity/attribute interpretation, clarification options and authorized explanations. Base machine-readable fields already exist from P1/P2.
- **Dependencies:** P4 for complete text-hybrid consumption; existing API security and field schemas. No LLM runtime dependency.
- **APIs:** documented search/query-understanding, explicit currency/budget/category/availability/attribute semantics, bounded top-K/cursor, confidence/alternatives and structured clarification submission.
- **Data:** representative agent-style requests, contradictory constraints, unsupported attributes and meaningless inputs.
- **Tests:** filter preservation, unit/currency ambiguity, explanation permissions, input limits and semantic equivalence between structured requests and interpreted queries.
- **Performance benchmark:** parsing/serialization and maximum accepted structured request cost; keep deadlines and tenant quotas intact.
- **Relevance benchmark:** constraint satisfaction, interpretation precision and appropriate clarification versus unjustified inference.
- **Observability:** interpretation/clarification outcomes, unsupported-constraint rate, consumer version and safe usage metrics.
- **Exit:** external test consumer fulfills searches without HTML scraping or hidden assumptions; ambiguous filters request clarification.
- **Risks:** treating guessed constraints as facts, ambiguous currencies and scope creep into an internal LLM platform.

### P11 — Learning-to-rank and selective heavier reranking

- **Objective/components:** reproducible offline feature generation, simple tree/rank model baseline, versioned artifact registry and optional top-candidate CPU reranker with strict timeout; only escalate model complexity after an ablation proves value.
- **Dependencies:** P4 plus P6 sufficient, bias-audited labels, feature contracts and experiments; personalization/image features are optional inputs with defaults.
- **APIs:** compatible ranker manifest, shadow score/evaluation, staged activation/rollback and feature-level explain access.
- **Data:** temporal splits, point-in-time features, human judgments and support-aware behavioral labels; experiment exposure policy preserved.
- **Tests:** train/serve parity, missing/default features, monotonic/cap constraints, model incompatibility, timeout fallback and reproducible training/rollback.
- **Performance benchmark:** feature extraction and scoring versus candidate count; P95/P99 CPU cost, artifact reload and concurrent serving; no expensive scoring over all documents.
- **Relevance benchmark:** NDCG/cold-start/critical slices and counterfactual diagnostics followed by live non-inferiority plus positive primary evidence.
- **Observability:** feature drift/missingness, ranker coverage/timeouts, latency, score decomposition and experiment results.
- **Exit:** sufficient measured benefit at acceptable cost and stable rollback; otherwise retain configured deterministic ranking.
- **Risks:** label leakage, bias amplification, feature skew, overfitting and extra tail latency.

### P12 — Measured scaling and additional tenants

- **Objective/components:** load-driven shard/replica/API-worker tuning, per-tenant quotas/config/index namespaces, onboarding/reconciliation automation and dedicated placement when resource/security needs justify it.
- **Dependencies:** P3 production reliability; rerun capacity/relevance checks for all optional features actually deployed. Can occur earlier than P5–P11 if growth requires it.
- **APIs:** tenant onboarding, scoped credentials/quotas, namespace migration/status and protected administrative lifecycle operations.
- **Data:** measured per-tenant query/update distributions, SLOs, deletion/retention rules and isolation requirements.
- **Tests:** adversarial cross-tenant filters/cache/config/events/cursors, noisy neighbor isolation, rolling upgrades, restore-per-tenant, shard moves and scale-down safety.
- **Performance benchmark:** revised peak and N−1 workloads plus onboarding/reindex contention, memory/storage growth and cost per million queries; select hardware from measured curves.
- **Relevance benchmark:** each tenant's baseline and critical language/category suites; capacity changes preserve result correctness and ANN quality.
- **Observability:** bounded-cardinality tenant views, resource quotas, SLO/error budgets, throttling and placement capacity.
- **Exit:** added tenants/capacity meet explicit contracts with no isolation gaps or incumbent-tenant regression; keep simpler shared deployment until justified.
- **Risks:** noisy neighbors, too many tiny shards, cross-tenant configuration mistakes and operational staffing growth.

## Where We Start Building

After architecture approval, the first implementation milestone is **P0: an incumbent benchmark and approved data/API contracts**. It does not implement a new search engine.

1. Confirm product/variant/offer identity, revision ownership, price units, inventory context, taxonomy rules, freshness semantics and source snapshot/replay boundaries with the .NET/catalog owners.
2. Draft versioned JSON/OpenAPI/event schemas for search, catalog/category mutations, bulk snapshots, durable acknowledgement/status, exposure/behavior, config and errors; include valid, duplicate, stale and conflicting examples.
3. Obtain a privacy-filtered catalog/query sample and read-only incumbent access; record access purpose, retention and deletion procedure.
4. Capture incumbent latency/error/freshness/resource baselines and actual one-second/minute traffic and update histograms; document the measurement boundary.
5. Build the replay/measurement harness around the incumbent, with timestamped catalog context and no side effects; specify the later full-catalog 250/500-QPS/N−1 matrix.
6. Create the initial Persian challenge set and blinded judgment pilot, including exact model IDs, harmful corrections, the red Pentel pen case and meaningless-query clarification cases.
7. Define event attribution, SSR/CTR/conversion denominators and exposure IDs with analytics; audit current telemetry and estimate test power from independent assignment units.
8. Produce the contract pack, initial benchmark report, labeled dataset manifest, open-decision register and negotiated release-gate sheet for review. P1 begins only after those artifacts resolve the integration blockers.

No implementation code is included in this architecture deliverable.
