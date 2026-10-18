"""Topic provisioning fails closed on unavailable brokers and topology drift."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def provision(tmp_path: Path, partitions: int = 6, unavailable: bool = False) -> tuple[int, str]:
    binary = tmp_path / "bin"
    binary.mkdir()
    executable = """#!/bin/bash
set -eu
printf '%s\\n' "$*" >> "$TEST_CALL_LOG"
if [[ "$TEST_UNAVAILABLE" == true ]]; then exit 9; fi
if [[ "$*" == *--describe* ]]; then
  printf 'Topic: test PartitionCount: %s ReplicationFactor: 1\\n' "$TEST_PARTITIONS"
fi
"""
    for command in ("kafka-topics.sh", "kafka-configs.sh"):
        path = binary / command
        path.write_text(executable)
        path.chmod(0o755)
    log = tmp_path / "calls.log"
    result = subprocess.run(
        ["bash", str(ROOT / "infrastructure/kafka/init-topics.sh")],
        env={
            **os.environ,
            "KAFKA_BIN_DIRECTORY": str(binary),
            "TEST_CALL_LOG": str(log),
            "TEST_PARTITIONS": str(partitions),
            "TEST_UNAVAILABLE": str(unavailable).lower(),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, log.read_text()


class KafkaProvisioningTests(unittest.TestCase):
    def provision(self, partitions: int = 6, unavailable: bool = False) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            return provision(Path(directory), partitions, unavailable)

    def test_bounded_retention_and_existing_topology_check(self) -> None:
        status, calls = self.provision()
        self.assertEqual(status, 0)
        self.assertEqual(calls.count("--create --if-not-exists"), 2)
        self.assertEqual(calls.count("--describe"), 2)
        self.assertEqual(calls.count("--alter"), 2)
        self.assertIn("retention.ms=604800000", calls)
        self.assertIn("retention.ms=2592000000", calls)
        self.assertIn("retention.bytes=134217728", calls)
        self.assertIn("segment.bytes=33554432", calls)

    def test_rejects_too_few_existing_partitions(self) -> None:
        status, calls = self.provision(partitions=1)
        self.assertNotEqual(status, 0)
        self.assertEqual(calls.count("--create"), 1)

    def test_rejects_too_many_existing_partitions(self) -> None:
        status, calls = self.provision(partitions=60)
        self.assertNotEqual(status, 0)
        self.assertEqual(calls.count("--create"), 1)

    def test_propagates_broker_failure(self) -> None:
        status, calls = self.provision(unavailable=True)
        self.assertEqual(status, 9)
        self.assertEqual(calls.count("--create"), 1)
        self.assertNotIn("--alter", calls)


if __name__ == "__main__":
    unittest.main()
