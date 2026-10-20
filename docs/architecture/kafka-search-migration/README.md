# Kafka-driven search migration

Approved direction: PostgreSQL canonical truth, atomic durable outbox, Kafka transport, asynchronous versioned OpenSearch projection, directly served indexed snapshots.

- [Tasks](TASKS.md) — ordered scope, status and acceptance evidence.
- [Progress](PROGRESS.md) — cumulative execution ledger.
- [Architecture](ARCHITECTURE.md) — source-grounded paths and lifecycle.
- [Decisions](DECISIONS.md) — implementation choices and documentation findings.
- [Performance](PERFORMANCE.md) — frozen workload goals and actual measurements.
- [Phase 1 latency diagnosis](performance/PHASE-1-DIAGNOSIS.md) — request timelines, pool/process controls, outliers and Phase 2 plan; diagnosis complete, optimization not started.
- [Qualification](QUALIFICATION.md) — test/failure/security/release gates.

Historical evidence remains in `docs/p1/`. No historical result certifies this migration.
