"""Scoped inspection/replay and conservative retention of durable Kafka intents."""

import argparse
import json
import time
from datetime import datetime
from typing import Any
from uuid import UUID

from confluent_kafka import Consumer, TopicPartition  # type: ignore[import-untyped]

from search_platform.configuration.settings import Settings
from search_platform.events.store import health, prune_completed, replay
from search_platform.infrastructure.database import build_engine


def kafka_lag(settings: Settings) -> dict[str, Any]:
    """Probe broker watermarks and committed group offsets without joining the group."""
    client = Consumer(
        {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": settings.kafka_consumer_group,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "socket.timeout.ms": 3000,
            "allow.auto.create.topics": False,
        }
    )
    try:
        deadline = time.monotonic() + 10
        metadata = client.list_topics(settings.kafka_catalog_topic, timeout=3)
        topic = metadata.topics.get(settings.kafka_catalog_topic)
        if topic is None or topic.error is not None:
            raise RuntimeError("KAFKA_TOPIC_METADATA_UNAVAILABLE")
        if not 1 <= len(topic.partitions) <= 64:
            raise RuntimeError("KAFKA_PARTITION_PROBE_BOUND_EXCEEDED")
        partitions = [
            TopicPartition(settings.kafka_catalog_topic, p) for p in sorted(topic.partitions)
        ]
        committed = client.committed(partitions, timeout=3)
        if {p.partition for p in committed} != set(topic.partitions) or len(committed) != len(
            partitions
        ):
            raise RuntimeError("KAFKA_COMMITTED_PARTITIONS_INCOMPLETE")
        positions = []
        for partition in committed:
            if partition.error is not None:
                raise RuntimeError("KAFKA_COMMITTED_OFFSET_UNAVAILABLE")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("KAFKA_LAG_PROBE_DEADLINE")
            low, high = client.get_watermark_offsets(
                partition, timeout=min(3, remaining), cached=False
            )
            if low < 0 or high < low:
                raise RuntimeError("KAFKA_WATERMARK_INVALID")
            offset = partition.offset
            state = (
                "empty"
                if offset < 0 and low == high == 0
                else "uninitialized"
                if offset < 0
                else "out_of_range"
                if not low <= offset <= high
                else "known"
            )
            positions.append(
                {
                    "partition_id": partition.partition,
                    "low_offset": low,
                    "high_offset": high,
                    "committed_offset": offset if offset >= 0 else None,
                    "lag": max(0, high - max(low, offset)),
                    "offset_state": state,
                }
            )
        return {
            "status": "known"
            if all(p["offset_state"] in ("known", "empty") for p in positions)
            else "degraded",
            "topic": settings.kafka_catalog_topic,
            "group": settings.kafka_consumer_group,
            "scope": "deployment_consumer_group_all_tenants",
            "partitions": positions,
            "lag": sum(p["lag"] for p in positions),
        }
    except Exception:
        # Broker exceptions can contain hosts or authentication diagnostics.
        return {
            "status": "unknown",
            "reason": "KAFKA_LAG_PROBE_FAILED",
            "lag": None,
            "scope": "deployment_consumer_group_all_tenants",
        }
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["health", "replay", "retain"])
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--event", type=UUID)
    parser.add_argument("--before", type=datetime.fromisoformat)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    settings = Settings()
    engine = build_engine(settings)
    try:
        if args.operation == "health":
            report = health(engine, args.tenant)
            report["kafka"] = kafka_lag(settings)
            if report["kafka"]["status"] != "known":
                report["status"] = "degraded"
            print(json.dumps(report, sort_keys=True))
        elif args.operation == "replay":
            if args.event is None:
                parser.error("replay requires --event")
            print(json.dumps(replay(engine, args.tenant, args.event), sort_keys=True))
        else:
            if args.before is None:
                parser.error("retain requires --before with timezone, at least seven days old")
            broker = kafka_lag(settings)
            if broker["status"] != "known":
                raise ValueError("Retention requires known committed offsets and broker watermarks")
            bounds = [
                {k: p[k] for k in ("partition_id", "low_offset", "committed_offset")}
                for p in broker["partitions"]
                if p["offset_state"] == "known"
            ]
            removed = prune_completed(engine, args.tenant, args.before, args.limit, bounds)
            print(
                json.dumps(
                    {
                        "tenant_id": args.tenant,
                        "deleted": removed,
                        "limit": args.limit,
                        "scope": "completed_transport_evidence_with_source_replay_identity",
                    }
                )
            )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
