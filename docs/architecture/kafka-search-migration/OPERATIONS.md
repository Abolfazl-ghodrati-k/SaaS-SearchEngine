# Pipeline operations and current qualification limits

Use the [Kafka runbook](KAFKA-RUNBOOK.md) for pinned images, listeners, topics,
startup and opt-in workers. `events.operations health --tenant TENANT` reports
actual committed consumer-group offsets and broker low/high watermarks without
joining/rebalancing the group. Unknown/uninitialized/out-of-range offsets cannot
be called healthy. Kafka lag is deployment/group-wide; SQL backlog/age and
operational totals are tenant-scoped. Do not mislabel shared-partition lag as an
exact per-tenant value.

Health covers outbox delivery, handling, visibility, retained dead letters and
oldest unfinished intent. Latency percentiles are p50/p95/p99 over a declared
trailing24-hour intent window; historical completed visibility samples are
counted separately. Migration0079 labels all earlier imports and unlinked lifecycle work as `historical_or_unlinked`; only causally linked new mutation samples enter the live latency window. This scope propagates from retained fanout/projection parents. Old unfinished mutations never age out of backlog detection.
Mutation timing starts at durable intent creation before commit, a conservative
upper bound rather than invented commit-timestamp precision. Actual healthy
workload qualification remains separate from process liveness.

The publisher probes broker retention watermarks periodically. An unfinished
SQL event whose Kafka offset precedes the broker low watermark is rescheduled
under the same event identity. Producer acknowledgement must precede SQL delivery
acknowledgement. SQL lease fencing makes uncertain acknowledgements/restarts
at-least-once. Consumers disable automatic commit/storage, and commit progress
after durable handling; retry exhaustion requires acknowledged DLQ evidence and
retained SQL failure before committing source progress.

`events.operations replay --tenant TENANT --event UUID` locks original work
before transport evidence, refuses completed/active/missing work, and reschedules
a retained dead letter. Recovery is not qualified merely by scheduling replay:
wait for completion and search visibility. Persistent counters in migration0076
retain delivery/processing failure, visibility, replay and recovery history.

`events.operations retain --tenant TENANT --before ISO_DATE --limit 100` is
conservative. It requires broker-retention AND committed-group offsets beyond
the event, at least seven-day age, completed handling/search visibility, no
failure/lease, and absence of original source index work. Projection/fanout lineage
and all unresolved evidence are retained. Since current lifecycle retains most
source history, eligible deletion may be zero. **Fully bounded SQL event-history
retention is not qualified**; monitor table/disk growth. Never purge unfinished
or dead-letter evidence to obtain a low backlog count.

Expired indexed ownership is cleaned in batches of100 per tenant by a
worker-only scope-checked function (0077), followed by PIT closure after returning
the SQL connection. Engine keep_alive<=120s bounds contexts after crashes or lost
closure responses. Live sessions and another tenant's sessions are preserved.
Bounded engine expiry does not by itself prove SQL metadata cleanup; both are
tested separately.

Remaining operational gates include noisy-tenant fairness under declared load,
full failure/rebalance/DLQ recovery, automated managed replacement convergence,
resource-cost measurements and complete SQL retention policy. Normal cutover is
still disabled.

Migration0078 preserves completed historical transport evidence while excluding it
from live delivery claims. `completed_without_transport` explicitly counts this
state; no broker offset is invented. Retained visibility is imported only with
the same physical generation, item incarnation and sufficient canonical/projection
revision proof. Superseded/cancelled work and replaced incarnations do not create
a permanent visibility backlog; `resolved_without_visibility` exposes those
terminal outcomes. Historical samples never establish healthy-workload SLOs.
