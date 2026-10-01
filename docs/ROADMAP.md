# Search SaaS Roadmap

This is the canonical, living roadmap for delivery status, dependencies, gates, amendments, and postponed work. Architecture rationale remains in [TAPSI_SEARCH_ARCHITECTURE.md](TAPSI_SEARCH_ARCHITECTURE.md). Phase identifiers describe dependencies, not calendar commitments. Every phase requires applicable tenant-isolation, correctness, relevance, latency, recovery, and independently reviewable acceptance evidence.

## Status overview

| Phase | Name | Status | Depends on | Current note |
|---|---|---|---|---|
| P0 | Baseline, contracts and acceptance | COMPLETE | — | Design tasks 05–15 are frozen/completed; readiness handoff is recorded. |
| P1 | Search foundation and correct catalog projection | IN PROGRESS | P0 | Canonical ingestion, durable work, projection, indexing, generations, snapshots, and local search are implemented; the full P1 exit is not evidenced. |
| P2 | Persian lexical relevance and fallback | NOT STARTED | P1 | No Persian relevance/analyzer delivery evidence found. |
| P3 | Production reliability and lexical migration | NOT STARTED | P2 | No production qualification or migration evidence found. |
| P4 | CPU semantic retrieval and text hybrid | NOT STARTED | P2, P3 for live release | No embedding/ANN implementation found. |
| P5 | Product and query category intelligence | NOT STARTED | P4 | Design only; resolver/model choice remains open. |
| P6 | Bias-aware behavioral intelligence | NOT STARTED | P3 | Event contract is foundation design, not serving features. |
| P7 | Session and optional user personalization | NOT STARTED | P6 | No personalization implementation found. |
| P8 | Conversational Commerce Foundation | NOT STARTED | P10 | Amendment-defined future phase. |
| P9 | Intelligent Seller & MCP Integration | NOT STARTED | P8, P10 | Amendment-defined future phase. |
| P10 | Structured agent integration and clarification | NOT STARTED | P4 | No external consumer conformance evidence found. |
| P11 | Learning-to-rank and selective reranking | NOT STARTED | P4, P6 | No ranker implementation found. |
| P12 | Measured scaling and additional tenants | PARTIAL | P3 | P1 has tenant isolation; advanced qualification/onboarding is not evidenced. |

Status is deliberately conservative: implementation evidence is not an exit gate. P0 is complete as a design/readiness phase; P1 is in progress, not complete.

## Dependency model

`P0 → P1 → P2`; `P2 → P3` and `P4`; `P4 → P5` and `P10`; `P3 → P6 → P7`; `P10 → P8 → P9`; `P4 + P6 → P11`; `P3 → P12`. P12 may occur before optional intelligence phases when measured tenant growth requires it. P3 can end at a trusted lexical production stop only when migration gates pass; P4 is the first complete text-hybrid stop.

## Phase detail

### P0 — Baseline, contracts and acceptance agreement

- **Objective/components:** incumbent scorecard, catalog/query sample and judgment plan, benchmark harness, glossary, transport-neutral schemas, decision log; no new retrieval.
- **Dependencies/APIs/data:** named owners and read-only incumbent access; draft search, catalog mutation, category, event-envelope, exposure/behavior, config and error/version contracts; representative catalog, revisions, queries, incumbent responses, commercial rules and aggregate baselines.
- **Tests/benchmarks/observability:** malformed/duplicate/out-of-order schemas, annotation and privacy replay checks; shared ≥50-QPS primary-operation and multi-pod/N−1 benchmark definitions; frozen judgments/Persian challenges; metric denominators, exposure joins, lag and trace design.
- **Exit/risks:** accepted contract pack, representative baseline/judgments and owned acceptance definitions. Risks: inaccessible logs, biased samples, unclear offer semantics/revisions, attribution gaps.

### P1 — Search foundation and correct catalog projection

- **Objective/components:** modular API/workers; PostgreSQL canonical inbox/outbox/config; OpenSearch lexical projection; canonical ingestion/snapshot APIs; bulk bootstrap, incremental indexing, replay and reconciliation.
- **Dependencies/APIs/data:** P0 revision/checkpoint agreement and secrets/deployment foundation; basic search/filter/cursor, catalog/category equivalence, status/config/health and exposure contract; full catalog, taxonomy, deletes and replayable updates.
- **Tests/benchmarks/observability:** ordering/idempotency/crash/poison/race/authorization/rebuild tests; ingest visibility, disk, lexical baseline and backpressure; exact title/brand/model, filter and dedup checks; stage lag, DLQ age, coverage, traces and revision watermarks.
- **Exit/risks:** searchable projection, deterministic replay/delete behavior, verified switch/rollback and restricted traffic. Risks: mapping growth, offer identity, snapshot gaps, update fan-out.
- **Completed evidence:** migrations plus `src/search_platform` implement canonical acceptance, projection, OpenSearch indexing, generation catch-up/activation/rollback, snapshot application and observability; tests cover real PostgreSQL RLS, retry/crash boundaries, tenant isolation and generation races. **Durable Serving-Baseline Provenance: COMPLETE. P1.3 Task 6 — Durable Generation Planning: COMPLETE. P1.3 Task 7 — Durable Generation Construction: COMPLETE. P1.3 Task 8 — Compiled OpenSearch Index Construction: COMPLETE. P1.3 Task 9 — Durable Initial Population: COMPLETE. P1.3 Task 10 — Durable Plan-Bound Catch-Up: COMPLETE. P1.3 Task 11 — Durable Plan-Bound Serving-Readiness Validation: COMPLETE. P1.3 Task 12 — Plan-Bound Activation: COMPLETE. P1.3 Task 13 — Durable Retained-Generation Rollback: COMPLETE.**
- **Task 13 repository-wide qualification:** rollback-focused tests **20 passed**; complete generation regressions **197 passed**; projection tests **20 passed**, including parent-failure and partial-startup cleanup regressions; five successive paired multiprocessing runs passed under concurrent generation-test load. Full repository suite: **513 passed, 0 failed, 2 existing deprecation warnings**. Ruff format/lint, strict mypy, and `git diff --check` passed. [Projection multiprocessing qualification](p1/DURABLE_PROJECTION.md#multiprocessing-qualification) records the startup/cleanup investigation. Rollback semantics and migration `0036` were unchanged by this qualification fix.
- **Remaining:** continue the P1.3 lexical-registry lifecycle and prove the full P1 release exit gates; the current smallest next task is stated below.

### P2 — Persian lexical relevance and trustworthy fallback

- **Objective/components:** reviewed Persian normalization/analyzer, protected IDs/units, aliases, conservative correction, phrase/prefix/fuzzy controls, confidence/abstention, explain and bounded suggestions.
- **Dependencies/APIs/data:** P1 data/config and a Persian relevance owner; normalized interpretation/corrections/alternatives/facets, suggest and controlled config lifecycle; judgments, vocabulary and contrast pairs.
- **Tests/benchmarks/observability:** normalization/correction/fallback/config and suggestion isolation tests; bounded preprocessing plus ≥50-QPS search/suggestion qualification; incumbent comparison across Persian, tail, typo and mixed-script cases; redacted transformation/fallback telemetry.
- **Exit/risks:** offline relevance and latency gates pass with severe exact-intent failures resolved. Risks: over-expansion, fuzzy cost, damaged identifiers and dishonest rescue.

### P3 — Production reliability, measurement and safe lexical migration

- **Objective/components:** multi-instance reliability, restore, freshness/admission/degradation, measured caching, A/A-A/B routing, analytics joins and runbooks.
- **Dependencies/APIs/data:** P2 plus source freshness and outcome attribution; signed exposure IDs, idempotent behavior ingestion, rollback/degraded/privacy APIs; production-shaped replay and retention policy.
- **Tests/benchmarks/observability:** outage/node/reconciliation/staleness/abuse/assignment/rollback drills; normal, campaign and N−1 capacity/recovery matrix; offline/shadow/live non-inferiority; SLO, lag, degradation, attribution and privacy dashboards.
- **Exit/risks:** operator drills and staged migration prove a trusted lexical MVP; otherwise incumbent stays primary. Risks: event loss, cache dependency, headroom and weak inference.

### P4 — CPU semantic retrieval and complete text hybrid

- **Objective/components:** benchmark replaceable multilingual embeddings, asynchronous product backfill, bounded CPU query encoding, OpenSearch ANN, parallel lexical/vector candidates and RRF with lexical fallback.
- **Dependencies/APIs/data:** P2; P3 controls for live release; model/debug/config activation fields; stable embedding inputs, Persian queries and judged vector subset.
- **Tests/benchmarks/observability:** encoder compatibility, model mismatch, stale jobs, outages and generation rollback; inference/ANN/backfill/QPS/N−1 qualification; lexical/hybrid ablations and exact-intent protection; coverage, queues, misses and contribution metrics.
- **Exit/risks:** measured benefit and release gates with lexical always available. Risks: domain mismatch, CPU saturation, vector memory and broad false positives.

### P5 — Product and query category intelligence

- **Objective/components:** a replaceable tenant-scoped `CategoryResolver`; lexical/rules, centroid, embeddings, lightweight-model, JEV/NanoJEV, LLM and hybrid approaches are benchmark candidates, not commitments. It yields candidates, paths, confidence, ambiguity/abstention and version; supplied catalog truth remains protected.
- **Dependencies/APIs/data:** P4 and reliable authenticated-tenant taxonomy; final P5 contract, thresholds, review/override controls and resolver metadata; reviewed labels, aliases, time/product-family splits and ambiguous examples.
- **Tests/benchmarks/observability:** taxonomy changes, missing/wrong predictions, no truth overwrite and hard-filter safeguards; macro-F1, top-K recall/accuracy, calibration, abstention precision, wrong-category robustness, Persian/multilingual behavior, NDCG/recall impact, p50/p95/throughput/cost/failure comparison; confidence/drift/boost contribution telemetry.
- **Exit/risks:** calibrated candidate signals improve held-out/live search. Predictions begin as soft boosts, retrieval hints, ranking features or hierarchy expansion—not hard filters without independent high-precision evidence. Risks: sparse tails, taxonomy drift and recall loss.

### P6 — Bias-aware behavioral intelligence

- **Objective/components:** reproducible aggregation with smoothing, decay, support thresholds and fraud/bias controls; versioned behavioral snapshots create bounded, relevance-gated serving-time ranking features, not dashboards alone.
- **Dependencies/APIs/data:** P3 exposure/outcome joins and sufficient mature history; feature snapshots and controlled weights/caps; impressions/exposures, click/detail/cart/purchase/return, source rank/price/stock and bot signals.
- **Tests/benchmarks/observability:** dedup/retraction/late event, point-in-time, expiry, deletion and relevance-cap invariants; event throughput/batch freshness/lookup fallback; ablation, bias/support, long-tail and live non-inferiority/uplift; coverage, feature age/support, caps, propensity and drift.
- **Exit/risks:** evidence of benefit with stable attribution and base-ranking fallback. Risks: position bias, feedback loops, fraud, sparsity and cardinality.

### P7 — Session and optional user personalization

- **Objective/components:** short-lived session intent, then consent-compatible decayed category/brand/price affinities, reranking only within a relevance-qualified set; anonymous search remains first-class.
- **Dependencies/APIs/data:** P6 and approved identity/deletion/retention policy; opaque session/subject, opt-out and deletion/explanation APIs; point-in-time features and anonymous/new-user cohorts.
- **Tests/benchmarks/observability:** tenant/user isolation, opt-out/erasure, stale fallback and exact-item protection; bounded lookup/concurrency/memory; cold-start/session/diversity/live evaluation; coverage, strength, timeout and opt-out metrics.
- **Exit/risks:** privacy-safe measured benefit with neutral fallback. Risks: intent lock-in, shared devices and leakage.

### P8 — Conversational Commerce Foundation

- **Objective/components:** an own conversational consumer over P10: replaceable LLM orchestration, session state, shopping constraints, clarification, structured tool/function calls, bounded product discovery/retrieval/comparison/alternatives/similarity/explanations and safe fallback.
- **Dependencies/APIs/data:** P10 must first prove controlled structured consumption; P10 search contract is the only catalog/search entry point. Session policy and tool semantics must be approved; LLM gets bounded relevant candidates, never a tenant catalog.
- **Tests/benchmarks/observability:** constraint preservation, clarification, tool authorization, tenant safety, unsafe/failed provider fallback and no bypass of Search SaaS; end-to-end latency/tool budgets and conversation quality/satisfaction checks; trace tool calls, constraint transformations and degradation without sensitive content.
- **Exit/risks:** a tenant-safe consumer uses Search SaaS rather than becoming a search engine. Risks: hallucinated constraints, provider failure/cost, state privacy and duplicated logic.

### P9 — Intelligent Seller & MCP Integration

- **Objective/components:** productionize P8: robust orchestration, richer comparison/explanation/refinement, operational controls, evaluation and external-agent capability exposure through an MCP-compatible adapter.
- **Dependencies/APIs/data:** P8 and P10; trusted authentication establishes tenant context before controlled Search SaaS capability calls. MCP is neither chatbot nor search engine, and core Search SaaS has no MCP dependency.
- **Tests/benchmarks/observability:** adapter conformance, authorization/tenant negative tests, quotas, tool failure/degradation and equivalence with first-party tool layer; tool concurrency/latency limits; audit-safe per-capability metrics and evaluation.
- **Exit/risks:** first-party and external consumers share capabilities with no search-logic duplication. Risks: confused authority, tenant escape, operational amplification and protocol drift.

### P10 — Structured agent integration and clarification contract

- **Objective/components:** external-consumer SDK/examples and conformance for natural language plus explicit constraints, rules-based interpretation, clarification and authorized explanations; no in-service LLM runtime.
- **Dependencies/APIs/data:** P4 and existing security; explicit currency/budget/category/availability/attribute semantics, confidence, alternatives, bounded top-K/cursor and clarification; contradictory/unsupported/ambiguous requests.
- **Tests/benchmarks/observability:** constraint/filter preservation, units/currency, permissions, limits and semantic equivalence; bounded parse/serialization under tenant quotas; constraint/clarification correctness; safe consumer/version/outcome metrics.
- **Exit/risks:** an external test consumer succeeds without HTML scraping or hidden assumptions. Risks: guessed facts, ambiguous currency and accidental LLM-platform scope.

### P11 — Learning-to-rank and selective heavier reranking

- **Objective/components:** reproducible point-in-time feature generation, simple tree/rank baseline, versioned manifests and optional bounded top-candidate reranker. Candidate features may include lexical/semantic/fusion/category/behavior/freshness/availability and optional P7 affinities, subject to ablation.
- **Dependencies/APIs/data:** P4+P6, bias-audited labels, feature contracts and experiments; temporal splits, judgments and support-aware features.
- **Tests/benchmarks/observability:** train/serve parity, defaults, compatibility, timeout/rollback and reproducibility; candidate-bounded P95/P99 scoring; NDCG/cold-start/critical/counterfactual/live evaluation; drift/missingness/coverage/latency/score decomposition.
- **Exit/risks:** measured benefit with reproducible rollback; deterministic ranking remains fallback. Risks: leakage, bias amplification, skew, overfit and latency.

### P12 — Measured scaling and additional tenants

- **Objective/components:** load-driven tuning, quotas/config/namespaces, onboarding/reconciliation automation and dedicated placement only when justified. Tenant correctness is a P1 foundation requirement, not deferred.
- **Dependencies/APIs/data:** P3, with qualification rerun for deployed optional features; scoped credentials, onboarding, migration/status and protected lifecycle APIs; measured distributions/SLOs/retention/isolation needs.
- **Tests/benchmarks/observability:** tenant/cache/config/event/cursor adversarial tests, noisy-neighbor, upgrades, restores and shard moves; peak/N−1/onboarding contention/cost curves; tenant-specific relevance suites; bounded-cardinality SLO/quota/throttling/placement views.
- **Exit/risks:** additional tenants meet contracts without isolation or incumbent regression. Risks: noisy neighbors, tiny shards, config mistakes and staffing.

## Future / optional: postponed visual track

### PX1 — Asynchronous image enrichment (POSTPONED, OPTIONAL)

Preserves former P8: image-change jobs; bounded SSRF-safe fetch/decode; resumable CPU/optional GPU workers; hashes; model-versioned attributes/embeddings; independent quotas and batch windows. It requires catalog image/variant mapping and rights review; tests corrupt/oversized/replaced/deleted images and worker loss; benchmarks throughput, memory, clearance and no serving impact; evaluates attribute/color precision/calibration; observes queue age, failures, coverage/cost/drift. Exit is traceable accurate enrichment independent of serving. Risks include wrong variants, misleading visuals, licensing and CPU cost.

### PX2 — Multimodal retrieval and visual attributes (POSTPONED, OPTIONAL)

Preserves former P9: validated visual metadata, compatible separate multimodal vector generation, self-hosted text-to-image encoding and bounded retrieval fused with text. It follows PX1/P4 quality and deadline gates, preserves text-only operation and explicit filters, tests provenance/incompatible vectors/partial coverage/failure, benchmarks vector memory/latency/CPU/backfill/N−1 shedding, and evaluates missing-text visual recall, Precision@10, harmful matches and text non-regression. Exit requires measured value and operational gates; otherwise enrichment remains catalog-review-only. A later tool may expose `find_visually_similar_products`.

## Amendments / decision history

Dates are omitted because the repository and supplied amendment do not provide reliable dates for these decisions.

- Former P8/P9 image work is preserved as postponed optional PX1/PX2, not removed.
- P8 is Conversational Commerce Foundation; P9 is Intelligent Seller & MCP Integration.
- P10 remains a separate structured bridge and precedes P8/P9 consumption.
- P5 requires a replaceable, tenant-specific category resolver; JEV and LLMs are benchmark candidates, not architectural dependencies.
- P6 behavioral feedback must create safe serving-time ranking features; conversational events enter the same exposure/event/P6 architecture with explicit confidence and scope, not a separate AI-feedback database.
- MCP is an adapter over controlled Search SaaS capabilities, never core retrieval or the chatbot.

## Current next task

**P1.3 Task 14 — Retained-generation retirement and cleanup policy.** Task 13 now
implements explicit, plan-bound rollback with canonical catch-up and leaves the replaced
physical generation intact as `retained`. The next boundary may define retirement,
retention count/TTL, and physical deletion without weakening rollback evidence or
conflating cleanup with serving authority. Task 14 has not been started.
