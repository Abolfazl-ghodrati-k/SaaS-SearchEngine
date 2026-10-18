"""Bounded acknowledged Kafka I/O; no database connection held while publishing."""

from typing import Any

from confluent_kafka import Consumer, Producer  # type: ignore[import-untyped]

from search_platform.configuration.settings import Settings


def producer(settings: Settings) -> Producer:
    return Producer(
        {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "enable.idempotence": True,
            "acks": "all",
            "delivery.timeout.ms": 10000,
            "request.timeout.ms": 5000,
            "queue.buffering.max.messages": 100,
            "queue.buffering.max.kbytes": 1024,
            "message.max.bytes": 1048576,
        }
    )


def consumer(settings: Settings) -> Consumer:
    return Consumer(
        {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "group.id": settings.kafka_consumer_group,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            "isolation.level": "read_committed",
            "max.poll.interval.ms": 300000,
            "session.timeout.ms": 45000,
            "queued.max.messages.kbytes": 8192,
            "fetch.message.max.bytes": 1048576,
        }
    )


def publish(client: Producer, topic: str, key: bytes, value: bytes) -> tuple[int, int]:
    outcome: list[tuple[int, int] | Exception] = []

    def delivered(error: Any, message: Any) -> None:
        outcome.append(
            RuntimeError("KAFKA_DELIVERY_FAILED")
            if error is not None
            else (message.partition(), message.offset())
        )

    client.produce(topic, key=key, value=value, on_delivery=delivered)
    remaining = client.flush(12)
    if remaining or not outcome or isinstance(outcome[0], Exception):
        raise RuntimeError("KAFKA_DELIVERY_UNCONFIRMED")
    return outcome[0]
