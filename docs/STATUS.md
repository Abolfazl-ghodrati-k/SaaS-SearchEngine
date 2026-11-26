# Project status

Updated: 2026-11-24.

## Active work

The project owner approved Kafka-driven indexing and OpenSearch snapshot serving, and authorized implementation and qualification. Work is tracked in the [migration ledger](architecture/kafka-search-migration/README.md). The repository audit and pinned Kafka infrastructure are qualified; transactional transport and experimental indexed serving are under active regression testing. Normal serving has not been cut over.

Local cleanup removed 46 obsolete development and qualification containers, 202 unused images, build cache and unused networks. All 44 Docker data volumes were retained. Docker Desktop passed a daemon response check and a basic container start-and-exit check. These are point-in-time environment checks, not application qualification. The separate system Docker engine could not be inspected because it requires administrator access.

Old pilot container names and running-environment descriptions in reports are historical. Recreating an environment requires rebuilding images and explicitly starting services.

## Existing implementation

Self-service account signup, email verification, login and recovery, versioned agreement acceptance, prepaid Iranian-rial wallets, mock payments and receipts, and billed search are implemented at schema 0088. The [API flow guide](p1/ACCOUNT_BILLING.md) includes the executable endpoint-only walkthrough and verification scope. Mock payments transfer no real money.

The repository contains authenticated catalog ingestion, durable receipts and background processing, rich catalog references, snapshot and bulk ingestion, lexical search, immutable configuration, and managed index generation lifecycles. See the [implementation guide index](p1/README.md).

The current source expects schema revision **0097**, including the optional [protected identifier request contract](p2/EXACT_IDENTIFIERS.md), reviewed query aliases, tenant-wide preview quota, durable review history, explicit catalog brand aliases, opt-in spelling alternatives and explicit V2 text matching. Migrations through 0097 were verified on an isolated test database; the earlier local admin QA database remains on 0091. Environments need a planned migration before running the new source. Earlier migration and feature reports describe their own revisions.

The [protected customer billing follow-up](p2/CUSTOMER_BILLING_VERIFICATION.md)
passes its focused correctness gate and fixes malformed-Unicode billing input.
This continues Phase 2 Step 3; Step 5 spelling alternatives are described below.

**Phase 2 Step 4 development is complete.** It includes reviewed phrase aliases,
catalog-supported suggestions, persistent dismiss/reopen/reset, positive and
negative previews with exact constraints, revision history and aliases-only
restore, and reviewed JSON import/export. The customer playground uses V2 search;
the V1 API remains available for existing integrations. Verification passed all
157 selected backend cases across verified runs, plus 87 customer tests and the
complete customer build/static/browser gate. Resource audits and task-owned
cleanup passed. See the [completion report](p2/REVIEWED_ALIASES.md) for evidence
and the separate real-catalog relevance and release validation scope.

**Phase 2 Step 5 development is complete.** Optional, conservative spelling
alternatives use eligible titles from the same filtered snapshot and preserve
original results and exact constraints. Persian/English customer controls require
explicit selection and a separate search; ordinary prices are unchanged. All 142
selected backend cases passed across verified runs, plus 97 customer tests and
build/static/browser checks. No new service or second engine search is required.
See [the feature and completion guide](p2/CONSERVATIVE_CORRECTION.md). Real-catalog
relevance, representative load and deployment remain separate qualification work.

**Phase 2 Step 6 development is complete.** V2 searches now offer any-word,
all-word, analyzed phrase, final-word prefix and bounded fuzzy matching, with
Persian/English customer controls and accepted-mode feedback. Defaults, V1,
exact constraints and prices remain unchanged. All 180 selected backend cases
passed across the main run and a corrected runner-mode continuation, including
64 new Step 6 cases. The customer panel passed 108 tests and static/build/browser
checks. See [the feature and completion guide](p2/TEXT_MATCHING.md). Real-catalog
relevance, engine CPU/capacity and deployment remain separate qualification work.

The [database diagnostics follow-up](p2/DATABASE_DIAGNOSTICS_FIXES.md) adds complete
billed V2 query capture and repairs the fixture, credential renewal and load
measurement tools. Focused engineering checks pass; full-size performance
qualification remains outstanding.

## Readiness and evidence

The foundation has substantial historical software qualification, but P1 release is still blocked. The recorded synthetic pilot did not meet its performance acceptance criteria. Real-customer qualification and regional deployment evidence remain outstanding. See the [pilot report](p1/PILOT_QUALIFICATION.md) and [release report](p1/P1_RELEASE_QUALIFICATION.md) for exact scope and results.

Later performance experiments and implementation changes are retained in the working tree. Historical pass counts must not be treated as verification of all those changes or of a future architecture.

## How to interpret older documents

- **P0** means the baseline and design phase. Its frozen contracts are inputs to the upcoming architecture review.
- **P1** means the implemented search foundation and its qualification work. A completed task does not imply production approval.
- **Research** contains intermediate drafting notes.
- **Evidence** contains results for particular revisions, datasets and environments.

Use this page for current project direction, the [roadmap](ROADMAP.md) for next steps, and dated reports for historical outcomes.
