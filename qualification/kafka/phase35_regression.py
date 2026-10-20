"""Run unchanged regressions with explicit, temporary bytecode preparation."""

import argparse
import json

from qualification.kafka.phase2_finish_campaign import inventory
from qualification.kafka.phase35_final import EVIDENCE, run
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--label", required=True, help="New evidence prefix; existing logs are never replaced"
    )
    args = parser.parse_args()
    if not args.label.replace("-", "").isalnum():
        parser.error("label must contain only letters, numbers and hyphens")
    config = json.loads((EVIDENCE / "final-full-suite-configuration.json").read_text())
    config["services"]["probe"].update(cpus=2, mem_limit="1536m")
    config["services"]["probe"]["environment"]["PYTHONPYCACHEPREFIX"] = "/tmp/phase35-pycache"
    path = ROOT / f"qualification/kafka/.runtime/phase35/{args.label}.json"
    with path.open("x") as output:
        json.dump(config, output, indent=2)
    with (EVIDENCE / f"{args.label}-configuration.json").open("x") as output:
        json.dump(config, output, indent=2)
    before = inventory()
    preparation = (
        "python -m compileall -q /app/src /app/tests "
        "/app/.venv/lib/python3.12/site-packages /usr/local/lib/python3.12 && "
    )
    try:
        for suffix, selection in [
            ("worker", " tests/test_projection.py::test_multiple_worker_processes"),
            ("full", ""),
        ]:
            name = args.label + "-" + suffix
            run(
                PILOT
                + [
                    "-f",
                    str(path),
                    "--profile",
                    "test",
                    "run",
                    "--rm",
                    "--no-deps",
                    "--name",
                    name,
                    "probe",
                    "sh",
                    "-c",
                    preparation + "pytest -q -p no:cacheprovider" + selection,
                ],
                name,
            )
    finally:
        after = inventory()
        with (EVIDENCE / f"{args.label}-inventory.json").open("x") as output:
            json.dump(
                {"before": before, "after": after, "unchanged": before == after}, output, indent=2
            )
    assert before == after


if __name__ == "__main__":
    main()
