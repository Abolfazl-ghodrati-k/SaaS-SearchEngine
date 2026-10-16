# Project status

Updated: 2026-10-16.

## Active work

The next step is to review and change the architecture. Testing is paused at the project owner's request. The replacement design and its implementation scope have not yet been decided.

Local cleanup removed 46 obsolete development and qualification containers, 202 unused images, build cache and unused networks. All 44 Docker data volumes were retained. Docker Desktop passed a daemon response check and a basic container start-and-exit check. These are point-in-time environment checks, not application qualification. The separate system Docker engine could not be inspected because it requires administrator access.

Old pilot container names and running-environment descriptions in reports are historical. Recreating an environment requires rebuilding images and explicitly starting services.

## Existing implementation

The repository contains authenticated catalog ingestion, durable receipts and background processing, rich catalog references, snapshot and bulk ingestion, lexical search, immutable configuration, and managed index generation lifecycles. See the [implementation guide index](p1/README.md).

The current database adapter expects schema revision **0071**, matching the latest migration in the working tree. Earlier reports mentioning 0061 or 0063 describe older revisions. This is a source inspection; no database migration or application test was run for this documentation cleanup.

## Readiness and evidence

The foundation has substantial historical software qualification, but P1 release is still blocked. The recorded synthetic pilot did not meet its performance acceptance criteria. Real-customer qualification and regional deployment evidence remain outstanding. See the [pilot report](p1/PILOT_QUALIFICATION.md) and [release report](p1/P1_RELEASE_QUALIFICATION.md) for exact scope and results.

Later performance experiments and implementation changes are retained in the working tree. Historical pass counts must not be treated as verification of all those changes or of a future architecture.

## How to interpret older documents

- **P0** means the baseline and design phase. Its frozen contracts are inputs to the upcoming architecture review.
- **P1** means the implemented search foundation and its qualification work. A completed task does not imply production approval.
- **Research** contains intermediate drafting notes.
- **Evidence** contains results for particular revisions, datasets and environments.

Use this page for current project direction, the [roadmap](ROADMAP.md) for next steps, and dated reports for historical outcomes.
