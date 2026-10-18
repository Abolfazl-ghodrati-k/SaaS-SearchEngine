# Kafka development and qualification operations

The optional `compose.kafka.yaml` overlay adds the official JVM image
`apache/kafka:4.1.2`, a combined KRaft broker/controller and topic initialization.
There is one broker with replication factor/minimum ISR 1; this configuration
provides restart persistence, not high availability. PostgreSQL remains canonical.

## Start, inspect and stop

From the repository root:

```bash
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml config --quiet
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml up -d --wait kafka
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml run --rm kafka-init
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml ps kafka
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml logs --tail 100 kafka
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml stop kafka
```

Application containers use `kafka:9092`. Host tools use `localhost:19092`; the
published host listener binds only `127.0.0.1`. Controller port 9093 is private to
the Compose network. Plaintext listeners are for the trusted local development
network. A production deployment needs authenticated encrypted listeners, ACLs,
replication and separate resource sizing.

Broker data and KRaft metadata live in the named `kafka-data` volume mounted at
`/var/lib/kafka/data`. Keep the configured cluster ID when reusing this volume.
`stop` and `down` preserve volumes; do not use `down --volumes` to recover a broker.

## Topics and consumer ownership

| Topic | Partitions | Retention | Maximum bytes per partition |
|---|---:|---:|---:|
| `search.catalog.changes.v1` | 6 | 7 days | 256 MiB |
| `search.index.dlq.v1` | 6 | 30 days | 128 MiB |

Retention uses delete policy, 32 MiB segments, hourly segment rolling and a
60-second retention check. The configured application-topic retained-log budget
is approximately 2.25 GiB, plus active/deletion-delayed segments and internal
topic/KRaft storage. Retention is not a filesystem quota. Monitor host volume
space and alert before exhaustion. Automatic topic creation is disabled.
Provisioning is repeatable, reapplies retention and rejects existing partition
counts other than six. Changing partition counts changes key routing and requires
an explicit replay/ordering plan.

Tenant/entity keys belong in shared topics; no topic-per-tenant scheme is used.
The bounded consumer group is `search-projection-v1`; it handles validated fanout,
projection and generation-specific index events with independently leased SQL
work. Multiple independent consumer processes scale over six partitions. Existing
lifecycle and visibility processes retain their own SQL scheduling. Retries use
SQL leases/source-partition replay, so no separate retry topic/service is provisioned.
Dead-letter records retain failed processing evidence requiring visible recovery.

## Resource allocation

The broker has a 1 CPU ceiling, 1536 MiB container memory limit, 512 MiB fixed Java
heap, 256 PID limit and two network/two I/O threads. Transient initialization has
a 0.5 CPU ceiling, 512 MiB limit and at most 256 MiB heap. PostgreSQL/OpenSearch
resource settings remain in their existing Compose files. Kafka Connect is not
included: the migration selects the existing durable-intent bounded publisher.
These are declared limits; actual CPU, memory and latency need runtime evidence.

## Isolated durability smoke test

```bash
bash scripts/kafka-smoke.sh
```

This uses the separate `search-kafka-smoke` project, initializes topics twice,
creates a uniquely named test topic, produces an acknowledged idempotent
message, reads it, stops the broker, checks that its readiness command fails,
starts it again and proves the message survived. It deletes only its unique test
topic after success. Containers and named volumes remain for inspection. The
same host port must be free; stop any other local Kafka broker before running.
Use `KAFKA_SMOKE_PROJECT` to choose another isolated project. No application
database or OpenSearch volume is touched by this script.

```bash
docker compose --project-name search-kafka-smoke -f compose.kafka.yaml stop
```

## Failure response

If Kafka is unavailable, canonical writes must continue to retain transactional
outbox evidence; delivery resumes after recovery. Do not delete outbox rows,
reset consumer offsets or discard volumes to hide backlog. Inspect broker logs,
disk space, container health and retained delivery retries, then rerun topic
initialization after the broker is healthy. Replay only through the supported
revision-fenced consumer path. DLQ resolution must preserve original event IDs.

A running broker does not prove index freshness. Required transport/consumer
metrics include oldest undelivered commit age, delivery failure counts, consumer
lag, DLQ count and refresh-confirmed mutation-to-searchable latency. Ordinary
catalog freshness objectives are p95 <=120 s and p99 <=180 s under the declared
healthy workload; signal unhealthy delays beyond 180 s.

## Documentation consulted

- [Official Kafka 4.1 Docker documentation](https://kafka.apache.org/41/getting-started/docker/)
  explicitly pins the JVM example to `apache/kafka:4.1.2`.
- Context7 `/apache/kafka`: official combined-node Docker example, image volume
  path and required cluster ID; official per-topic configuration CLI semantics.
  Context7 examples reference the upstream default branch, so repository config
  validation and a real pinned-image smoke remain required.

## Opt-in transport workers

Use all three files for application transport mode:

```bash
docker compose --env-file .env.example -f compose.yaml -f compose.kafka.yaml -f compose.kafka-workers.yaml up -d --wait
```

The `worker` service becomes the bounded publisher; `kafka-consumer` runs group
`search-projection-v1` with automatic commits and automatic offset storage disabled.
The `indexer` continues lifecycle and visibility work but stops ordinary index
claims. All projection, fanout and generation-specific index intent inserts are
captured atomically by migration 0072. Reconciliation reopen operations reset the
same transport event for replay. The existing durable SQL leases and projection
revision fences remain authoritative. Single-document engine writes are retained
in this first implementation; a Kafka record is not a synchronous API RPC.

Current retries use existing SQL leases and source-partition seek/replay.
An unused reserved retry topic from the initial qualification draft is no longer
provisioned; the final minimal scheme has changes and DLQ only. DLQ exhaustion retains
SQL failed_at evidence and emits an acknowledged diagnostic record before the
source offset commits. Malformed envelope DLQ diagnostics identify broker location
without copying untrusted payloads. Unexpected corruption fails closed and may
require operator intervention rather than silently skipping data.

Inspect pipeline progress using the worker database role:

```bash
python -m search_platform.events.operations health --tenant TENANT
python -m search_platform.events.operations replay --tenant TENANT --event EVENT_UUID
```

Replay preserves event identity and resets only unfinished delivery/quarantine.
Completed projection/index work should be repaired through the existing scoped
reconciliation/rebuild lifecycle. Historical event and transition evidence is
retained. No automatic SQL event-retention purge is qualified yet: monitor table
size and keep transport mode gated until retention/visibility/recovery gates pass.

Health distinguishes delivery, processing and visibility backlog, reports dead
letters and oldest unfinished intent, and reports p50/p95/p99 timing samples.
The timestamp origin is durable intent creation before transaction commit; this
conservatively includes transaction time, rather than inventing commit timestamp
precision. `freshness_qualified=false` remains explicit until declared healthy
workload qualification proves the end-to-end objectives. Process heartbeats alone
are never proof of index freshness.

## Serving rollback

`SEARCH_INDEXED_ENABLED=false` remains the default. To experiment, set it only in
a qualification deployment after indexed-snapshot tests pass. Existing v3 cursors
remain bound to their original indexed consistency contract until expiry; new
requests follow the configured flag. Switching the flag off restores canonical
verification for new searches. Never relabel an indexed cursor as canonically
verified. Kafka transport rollback stops publisher/consumer and starts the original
SQL projection/index loops against the same retained work records; do not delete
broker offsets or canonical evidence. Coordinate the switch so ordinary index work
has one active execution mode. Generation activation/rollback APIs remain unchanged.
