"""Selected-configuration isolated search at three existing retained catalog sizes."""

import argparse
import json
import os
import subprocess

from qualification.kafka.phase3_campaign import IMAGE
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5"
PRIVATE = ROOT / "qualification/kafka/.runtime/phase35"
STATES = {
    500: "focused-paired-v49/remediation",
    5000: "focused-paired-v49r1/remediation",
    50000: "remediation",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pools", choices=("2,2", "3,3", "4", "6", "5"), required=True)
    parser.add_argument("--diagnose-ineligible", action="store_true")
    args = parser.parse_args()
    PRIVATE.mkdir(parents=True, exist_ok=True)
    override = PRIVATE / "coverage-override.yaml"
    override.write_text(
        json.dumps({"services": {"probe": {"image": IMAGE, "cpus": 0.5, "mem_limit": "512m"}}})
    )
    for count, suffix in STATES.items():
        if count == 50000:
            continue
        if args.diagnose_ineligible and count != 50000:
            continue
        coverage_label = f"coverage-n{count}" + ("-diagnostic" if args.diagnose_ineligible else "")
        private = PRIVATE / coverage_label
        private.mkdir(exist_ok=True)
        state = ROOT / "docs/p1/pilot-evidence/20261009-pilot" / suffix / "state.json"
        command = PILOT + [
            "-f",
            str(override),
            "--profile",
            "test",
            "run",
            "--rm",
            "--no-deps",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "-v",
            str(ROOT / "qualification") + ":/qualification:ro",
            "-v",
            str(state) + ":/input/state.json:ro",
            "-v",
            str(private) + ":/evidence",
            "probe",
            "python",
            "/qualification/kafka/phase3_coverage.py",
            "--state",
            "/input/state.json",
            "--count",
            str(count),
            "--output",
            "/evidence/result.json",
        ]
        if args.diagnose_ineligible:
            command.append("--diagnose-ineligible")
        if not (EVIDENCE / (coverage_label + ".json")).exists():
            print(f"COVERAGE n{count}", flush=True)
            with (EVIDENCE / (coverage_label + ".log")).open("x") as log:
                code = subprocess.run(
                    command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT
                ).returncode
            if (private / "result.json").exists():
                (EVIDENCE / (coverage_label + ".json")).write_bytes(
                    (private / "result.json").read_bytes()
                )
            assert code == 0, (count, "coverage failed; do not claim qualification")
        coverage = json.loads((EVIDENCE / (coverage_label + ".json")).read_text())
        assert (
            coverage.get("identity_coverage_passed" if args.diagnose_ineligible else "passed")
            is True
        )


if __name__ == "__main__":
    main()
