# Documentation

Start with the [project status](STATUS.md) and [architecture overview](ARCHITECTURE.md). The approved Kafka/OpenSearch migration and qualification are tracked in the [migration ledger](architecture/kafka-search-migration/README.md).

## Reading paths

| Goal | Read in this order |
|---|---|
| Get oriented | [Project README](../README.md) → [Status](STATUS.md) → [Architecture overview](ARCHITECTURE.md) |
| Review the architecture | [Overview](ARCHITECTURE.md) → [Original design](TAPSI_SEARCH_ARCHITECTURE.md) → [P0 contracts](p0/README.md) |
| Work on the existing implementation | [Local development](p1/LOCAL_DEVELOPMENT.md) → [Implementation index](p1/README.md) → [Operations](p1/OPERATIONS.md) |
| Understand readiness limits | [Release report](p1/P1_RELEASE_QUALIFICATION.md) → [Synthetic pilot report](p1/PILOT_QUALIFICATION.md) |
| Plan the next work | [Roadmap](ROADMAP.md) |

## Current guidance and reference material

- [Category baseline](p5/CATEGORY_BASELINE.md) starts P5 with source-backed category/attribute preservation, full-layer coverage auditing and frozen paired lexical captures. Query prediction and optional tenant models follow this foundation.
- [Category resolver contract](p5/CATEGORY_RESOLVER.md) adds the private shared interface for baseline/model/combined adapters, immutable tenant/artifact pins, explicit confidence, guarded candidate paths and bounded baseline fallback. The first private predictor now uses this contract.
- [Tenant category profiles](p5/CATEGORY_PROFILES.md) builds and verifies immutable category-name, reviewed-alias and product-evidence artifacts, including names-only cold starts and a real 50,000-product fixture.
- [Persian query-category prediction](p5/QUERY_CATEGORY_PREDICTION.md) uses shared language rules and tenant-local title evidence. See [revision 13](p5/CATEGORY_REV13.md) for the latest results and deployment constraints and [Step 9](p5/CATEGORY_STEP9.md) for the original benchmark.
- [Category priority ranking](p5/CATEGORY_RANKING.md) supports related branches, separate meanings, tenant-specific title spellings and [selectable suggestions](p5/CATEGORY_RANKING.md#selectable-category-suggestions). Schema 0114 adds [context-aware ranking and corrected retrieval](p5/CATEGORY_CONTEXT.md).
- [Hybrid search foundation](p4/HYBRID_FOUNDATION.md) starts P4 with default-off, model-versioned embedding capture and an offline exact-cosine benchmark compatible with the relevance scorer. Live hybrid retrieval and model qualification remain pending.
- [Asynchronous product embeddings](p4/ASYNCHRONOUS_EMBEDDINGS.md) adds generation-bound, opt-in backfill and updates, durable cache/leases, pause/resume controls and schema 0105.
- [Vector indexing and filtered ANN](p4/VECTOR_RETRIEVAL.md) adds private generation-paired indexes and bounded provisional candidates on schema 0106, with a default-off vector switch. [Independent QA and fixes](p4/QA_FOLLOWUP.md) records the deployment-version pass and Step 2 test credential correction; public serving remains pending.
- [Private query runtime](p4/QUERY_RUNTIME.md) adds query encoding, concurrent branches, canonical proofs, RRF and lexical fallback under a separate default-off SDK flag. Independent QA passed with the real encoder and OpenSearch.
- [Public hybrid search](p4/PUBLIC_HYBRID_SEARCH.md) adds an opt-in bounded page with prepaid billing and distributed admission on schema 0107.
- [Release decision assembly](p3/RELEASE_READINESS.md) provides the provisional P3-06 evidence and decision template. Step 5 acceptance, qualification and all live-release approvals remain pending.
- [Controlled product-search routing](p3/CONTROLLED_ROUTING.md) documents the default-off P3-05 SDK, audited operator switch, A/A analysis and pinned paid/cursor behavior. Gemini qualification is pending.
- [Exposure and outcome measurement](p3/EXPOSURE_MEASUREMENT.md) documents the opt-in P3-03 synthetic-pilot event APIs, signed result references, attribution report, and privacy controls. Synthetic engineering checks passed; real-data rollout remains separate.
- [Paired comparison and shadow preparation](p3/INCUMBENT_SHADOW.md) describes the P3-04 synthetic replay tools and disabled shadow adapter. Synthetic engineering preparation is accepted; real incumbent comparison and human-reviewed relevance remain open. Combined schema-0104 checks await Gemini.
- [Phase 2 relevance evaluation](p2/RELEVANCE_EVALUATION.md): offline scoring, synthetic Persian starter collection and human review workflow; [investigations](p2/INVESTIGATIONS.md) records the outstanding real-data and product questions.
- [Phase 2 Persian normalization](p2/PERSIAN_NORMALIZATION.md): shared versioned text-analysis rules, exact-value boundaries and compatibility/engine verification.
- [Phase 2 exact identifiers](p2/EXACT_IDENTIFIERS.md): caller-declared SKU/model protection, typed size/unit constraints and schema 0091 compatibility.
- [Protected customer billing verification](p2/CUSTOMER_BILLING_VERIFICATION.md): real customer wallet/search journeys and malformed-input correction for Phase 2 Step 3.
- [Database diagnostics engineering fixes](p2/DATABASE_DIAGNOSTICS_FIXES.md): billed-route query accounting, real HTTP load tooling and verification limits for Phase 2 Step 3.
- [Reviewed phrase aliases](p2/REVIEWED_ALIASES.md): Phase 2 Step 4 customer tuning, V2 migration, preview limits and remaining investigation.
- [Conservative spelling alternatives](p2/CONSERVATIVE_CORRECTION.md): Phase 2 Step 5 opt-in empty-result assistance, safety limits, costs and explicit customer selection.
- [Explicit text matching](p2/TEXT_MATCHING.md): Phase 2 Step 6 any/all-word, phrase, final-prefix and bounded fuzzy controls, pinned V2 requests, customer UX and unchanged ordinary pricing.
- [Search explanations and diagnostics](p2/SEARCH_EXPLANATIONS.md) covers Phase 2 Step 7 first-search feedback and redacted operator traces.
- [Public-catalog pilot](p2/PUBLIC_CATALOG_PILOT.md) records the Persian relevance comparison, paid-search load results and reproducible inputs.

- [Account and prepaid IRR API flow](p1/ACCOUNT_BILLING.md): signup, agreements, mock payments, wallets and paid search.

- [Status](STATUS.md): current direction, implementation baseline and readiness limits.
- [Architecture overview](ARCHITECTURE.md): a short explanation of the existing system.
- [Roadmap](ROADMAP.md): architecture review and subsequent delivery steps.
- [P1 implementation index](p1/README.md): feature contracts, operating guides and verification reports grouped by topic.
- [P0 design pack](p0/README.md): original baseline, compatibility decisions and frozen design contracts.
- [Original architecture](TAPSI_SEARCH_ARCHITECTURE.md): detailed rationale and the previous design direction.
- [CTO briefing](cto-briefing.html): retained presentation of the earlier architecture.

## Historical material

The [project history](PROJECT_HISTORY.md), [roadmap history](ROADMAP_HISTORY.md) and [research notes](research/README.md) preserve earlier thinking and checkpoints. Evidence folders under `p0/` and `p1/` retain the original measurements and logs.

A report's date, code revision, dataset and environment define its scope. Earlier passing tests do not certify the current working tree. Historical instructions to continue a task do not override the current roadmap.

## Keeping the documentation readable

Update status and roadmap when direction changes. Put feature behavior in its topic guide and link to it from the implementation index. Keep exact test counts and experiment details in dated reports rather than the project introduction. Record new architecture decisions explicitly, including which previous decisions they supersede.

Preserve stable document paths and evidence links. Label older guidance when its assumptions change instead of silently rewriting historical results.
