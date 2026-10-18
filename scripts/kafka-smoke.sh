#!/usr/bin/env bash
# Isolated, repeatable durability qualification; leaves named data volumes intact.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
project="${KAFKA_SMOKE_PROJECT:-search-kafka-smoke}"
compose=(docker compose --project-name "$project" -f "$root/compose.kafka.yaml")
bin=/opt/kafka/bin
topic="qualification-smoke-$(date +%s)-$$"
message="durable-$topic"
printf 'project=%s topic=%s\n' "$project" "$topic"
"${compose[@]}" config --quiet
"${compose[@]}" up -d --wait --wait-timeout 180 kafka
"${compose[@]}" run --rm kafka-init
# Run initialization twice to prove reproducibility.
"${compose[@]}" run --rm kafka-init
"${compose[@]}" exec -T kafka "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 \
  --create --topic "$topic" --partitions 1 --replication-factor 1 \
  --config retention.ms=3600000 --config retention.bytes=1048576 --config segment.bytes=1048576
printf '%s\n' "$message" | "${compose[@]}" exec -T kafka "$bin/kafka-console-producer.sh" \
  --bootstrap-server kafka:9092 --topic "$topic" --sync \
  --producer-property acks=all --producer-property enable.idempotence=true
consume() {
  "${compose[@]}" exec -T kafka "$bin/kafka-console-consumer.sh" \
    --bootstrap-server kafka:9092 --topic "$topic" --partition 0 --offset earliest \
    --max-messages 1 --timeout-ms 15000
}
before=$(consume)
[[ "$before" == "$message" ]]
"${compose[@]}" stop kafka
if "${compose[@]}" exec -T kafka "$bin/kafka-broker-api-versions.sh" \
  --bootstrap-server kafka:9092; then
  printf 'FAIL: stopped broker accepted readiness probe\n' >&2
  exit 1
fi
"${compose[@]}" up -d --wait --wait-timeout 180 kafka
after=$(consume)
[[ "$after" == "$message" ]]
"${compose[@]}" exec -T kafka "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 \
  --delete --topic "$topic"
"${compose[@]}" ps
printf 'PASS: topic initialization, acknowledged publish/consume, unavailable broker detection, restart persistence\n'
