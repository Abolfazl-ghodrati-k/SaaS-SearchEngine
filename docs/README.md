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
