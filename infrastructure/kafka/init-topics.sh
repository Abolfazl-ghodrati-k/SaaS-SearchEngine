#!/usr/bin/env bash
# Idempotent topic setup. A partition-count mismatch requires an operator decision.
set -euo pipefail
bootstrap="${KAFKA_BOOTSTRAP_SERVERS:-kafka:9092}"
bin="${KAFKA_BIN_DIRECTORY:-/opt/kafka/bin}"
for topic in search.catalog.changes.v1 search.index.dlq.v1; do
  retention_ms=604800000
  retention_bytes=268435456
  if [[ "$topic" == search.index.dlq.v1 ]]; then
    retention_ms=2592000000
    retention_bytes=134217728
  fi
  "$bin/kafka-topics.sh" --bootstrap-server "$bootstrap" --create --if-not-exists \
    --topic "$topic" --partitions 6 --replication-factor 1 \
    --config cleanup.policy=delete --config min.insync.replicas=1 \
    --config retention.ms="$retention_ms" --config retention.bytes="$retention_bytes" \
    --config segment.bytes=33554432 --config segment.ms=3600000 \
    --config max.message.bytes=1048576
  "$bin/kafka-configs.sh" --bootstrap-server "$bootstrap" --entity-type topics \
    --entity-name "$topic" --alter \
    --add-config "cleanup.policy=delete,min.insync.replicas=1,retention.ms=$retention_ms,retention.bytes=$retention_bytes,segment.bytes=33554432,segment.ms=3600000,max.message.bytes=1048576"
  description=$("$bin/kafka-topics.sh" --bootstrap-server "$bootstrap" --describe --topic "$topic")
  printf '%s\n' "$description"
  if ! [[ "$description" =~ PartitionCount:[[:space:]]*6[[:space:]] ]]; then
    printf 'Unexpected partition count for %s; refusing silent topology drift.\n' "$topic" >&2
    exit 1
  fi
done
