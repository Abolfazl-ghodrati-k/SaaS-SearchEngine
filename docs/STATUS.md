# Project status

Updated: 2026-11-12.

## Active work

The project owner approved Kafka-driven indexing and OpenSearch snapshot serving, and authorized implementation and qualification. Work is tracked in the [migration ledger](architecture/kafka-search-migration/README.md). The repository audit and pinned Kafka infrastructure are qualified; transactional transport and experimental indexed serving are under active regression testing. Normal serving has not been cut over.

Local cleanup removed 46 obsolete development and qualification containers, 202 unused images, build cache and unused networks. All 44 Docker data volumes were retained. Docker Desktop passed a daemon response check and a basic container start-and-exit check. These are point-in-time environment checks, not application qualification. The separate system Docker engine could not be inspected because it requires administrator access.

Old pilot container names and running-environment descriptions in reports are historical. Recreating an environment requires rebuilding images and explicitly starting services.

## Existing implementation

Self-service account signup, email verification, login and recovery, versioned agreement acceptance, prepaid Iranian-rial wallets, mock payments and receipts, and billed search are implemented at schema 0088. The [API flow guide](p1/ACCOUNT_BILLING.md) includes the executable endpoint-only walkthrough and verification scope. Mock payments transfer no real money.

The repository contains authenticated catalog ingestion, durable receipts and background processing, rich catalog references, snapshot and bulk ingestion, lexical search, immutable configuration, and managed index generation lifecycles. See the [implementation guide index](p1/README.md).

The current database adapter expects schema revision **0088**, matching the latest migration in the working tree. Isolated fresh schema construction and focused regression evidence are recorded in the migration ledger. Earlier reports describe older revisions.

## Readiness and evidence

The foundation has substantial historical software qualification, but P1 release is still blocked. The recorded synthetic pilot did not meet its performance acceptance criteria. Real-customer qualification and regional deployment evidence remain outstanding. See the [pilot report](p1/PILOT_QUALIFICATION.md) and [release report](p1/P1_RELEASE_QUALIFICATION.md) for exact scope and results.

Later performance experiments and implementation changes are retained in the working tree. Historical pass counts must not be treated as verification of all those changes or of a future architecture.

## How to interpret older documents

- **P0** means the baseline and design phase. Its frozen contracts are inputs to the upcoming architecture review.
- **P1** means the implemented search foundation and its qualification work. A completed task does not imply production approval.
- **Research** contains intermediate drafting notes.
- **Evidence** contains results for particular revisions, datasets and environments.

Use this page for current project direction, the [roadmap](ROADMAP.md) for next steps, and dated reports for historical outcomes.
