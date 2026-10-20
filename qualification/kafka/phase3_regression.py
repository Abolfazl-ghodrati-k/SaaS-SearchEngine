"""Selected-pool security/configuration regressions after isolated timed loads."""

import argparse
import json
import subprocess

from qualification.kafka.phase3_campaign import IMAGE
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pool", type=int, choices=(2, 3, 4, 5, 6), required=True)
    args = parser.parse_args()
    override = ROOT / "qualification/kafka/.runtime/phase3/regression.yaml"
    override.write_text(
        json.dumps(
            {
                "services": {
                    "probe": {
                        "image": IMAGE,
                        "cpus": 1.5,
                        "mem_limit": "768m",
                        "environment": {
                            "DATABASE_POOL_SIZE": str(args.pool),
                            "PYTHONPATH": "/app:/app/src:/app/tests",
                            "SEARCH_INDEXED_ENABLED": "false",
                        },
                        "volumes": [
                            str(ROOT / "tests") + ":/app/tests:ro",
                            str(ROOT / "qualification") + ":/app/qualification:ro",
                        ],
                    }
                }
            }
        )
    )
    command = PILOT + [
        "-f",
        str(override),
        "--profile",
        "test",
        "run",
        "--rm",
        "--no-deps",
        "--name",
        "phase3-regression",
        "probe",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "tests/test_phase2_control.py",
        "tests/test_indexed_budget_transactions.py",
        "tests/test_indexed_expiry.py",
        "tests/test_phase2_verified_content.py",
        "tests/test_indexed_grouping.py",
        "tests/test_search.py",
        "tests/test_profile_search.py::test_same_tenant_other_source_search_and_private_cursor_rls",
        "tests/test_profile_search.py::test_cursor_release_is_owner_fenced_and_preserves_replay_until_closed",
        "tests/test_acceptance.py::test_authentication_failures",
        "tests/test_acceptance.py::test_tenant_and_source_isolation",
        "tests/test_http_telemetry.py",
        "tests/test_phase3_evidence.py",
    ]
    with (EVIDENCE / "focused-regression.log").open("x") as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    (EVIDENCE / "focused-regression-result.json").write_text(
        json.dumps(
            {
                "command": command,
                "pool_per_process": args.pool,
                "exit": result.returncode,
                "scope": "Actual optimized image and retained dependencies; unique ephemeral test tenants/indices with dependency-resource audit. Multiprocess startup/restart covered separately by public HTTP probe. No source/migration changes; inherited full-suite 1317/3 evidence retained, not represented as a fresh full-suite run.",
            },
            indent=2,
        )
        + "\n"
    )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
