"""Selected-configuration isolated search at three existing retained catalog sizes."""

import argparse
import json
import os
import subprocess
import sys

from qualification.kafka.phase3_campaign import IMAGE
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3"
PRIVATE = ROOT / "qualification/kafka/.runtime/phase3"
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
        for users in (1, 5, 15):
            if count == 5000 and users == 15:
                continue  # selected configuration's two 120s matrix runs qualify this cell
            label = f"scale-n{count}-u{users}" + ("-ineligible" if args.diagnose_ineligible else "")
            base_label = label
            attempt = 1
            while (EVIDENCE / label).exists():
                prior = json.loads((EVIDENCE / label / "result.json").read_text())
                if prior["status"] == "measured":
                    break
                attempt += 1
                label = base_label + f"-r{attempt}"
            if (EVIDENCE / label / "load.json").exists():
                continue
            command = [
                sys.executable,
                "-m",
                "qualification.kafka.phase3_campaign",
                "--label",
                label,
                "--pools",
                args.pools,
                "--count",
                str(count),
                "--users",
                str(users),
                "--seconds",
                "120",
                "--light",
                "--source-manifest",
                str(EVIDENCE.parent / "phase-2/optimized-source-manifest.json"),
            ]
            if args.diagnose_ineligible:
                command.append("--ineligible-diagnostic")
            print("START " + label, flush=True)
            assert subprocess.run(command, cwd=ROOT).returncode == 0, label


if __name__ == "__main__":
    main()
