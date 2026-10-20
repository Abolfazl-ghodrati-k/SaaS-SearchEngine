"""Use the repository's existing isolated full-suite roles with immutable source."""

import json
import subprocess

from qualification.kafka.phase2_finish_campaign import inventory
from qualification.kafka.phase35_final import EVIDENCE, run
from qualification.kafka.qualify_deferred_after_bootstrap import PRIVATE, ROOT

PROJECT = "search-phase35-regression"


def main():
    existing = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + PROJECT],
        text=True,
    ).strip()
    assert not existing, "Refuse to reuse existing project resources"
    image = (EVIDENCE / "final-facet-snapshot-image.txt").read_text().strip()
    config = {
        "services": {
            "tests": {
                "image": image,
                "cpus": 2,
                "mem_limit": "1536m",
                "volumes": [
                    str(ROOT / "tests") + ":/app/tests:ro",
                    str(ROOT / "qualification") + ":/app/qualification:ro",
                ],
                "environment": {
                    "DATABASE_POOL_SIZE": "5",
                    "SEARCH_INDEXED_ENABLED": "false",
                    "PYTHONPATH": "/app:/app/src:/app/tests",
                    "PYTEST_ADDOPTS": "-rs",
                },
            },
            "test-migrate": {"image": image, "cpus": 2, "mem_limit": "1536m"},
            "test-postgres": {"cpus": 1.25, "mem_limit": "1g"},
            "test-opensearch": {
                "cpus": 2,
                "mem_limit": "3g",
                "environment": {"OPENSEARCH_JAVA_OPTS": "-Xms1g -Xmx1g"},
            },
        }
    }
    override = ROOT / "qualification/kafka/.runtime/phase35/isolated-regression.json"
    with override.open("x") as output:
        json.dump(config, output, indent=2)
    with (EVIDENCE / "isolated-regression-configuration.json").open("x") as output:
        json.dump(config, output, indent=2)
    command = [
        "docker",
        "compose",
        "--project-name",
        PROJECT,
        "--env-file",
        str(PRIVATE),
        "-f",
        "compose.yaml",
        "-f",
        str(override),
        "--profile",
        "test",
    ]
    before = inventory()
    with (EVIDENCE / "before-isolated-regression-inventory.json").open("x") as output:
        json.dump(before, output, indent=2)
    try:
        run(
            command + ["up", "-d", "--wait", "test-postgres", "test-opensearch"],
            "isolated-dependencies-start",
        )
        run(command + ["run", "--rm", "--no-deps", "test-migrate"], "isolated-schema-migration")
        prepared = "python -m compileall -q /app/src /app/tests /app/.venv/lib/python3.12/site-packages /usr/local/lib/python3.12 && pytest -q -p no:cacheprovider"
        for name, extra in [
            (
                "isolated-snapshot-regression",
                " tests/test_snapshot_apply.py::test_fresh_empty_snapshot_uses_canonical_absence_for_active_item",
            ),
            ("isolated-full-suite", ""),
        ]:
            print("START " + name, flush=True)
            run(
                command
                + [
                    "run",
                    "--rm",
                    "--no-deps",
                    "--name",
                    "phase35-" + name,
                    "tests",
                    "sh",
                    "-c",
                    prepared + extra,
                ],
                name,
            )
            print("FINISHED " + name, flush=True)
    finally:
        run(command + ["down", "--volumes", "--remove-orphans"], "isolated-dependencies-stop")
        after = inventory()
        with (EVIDENCE / "after-isolated-regression-inventory.json").open("x") as output:
            json.dump(after, output, indent=2)
        assert before == after


if __name__ == "__main__":
    main()
