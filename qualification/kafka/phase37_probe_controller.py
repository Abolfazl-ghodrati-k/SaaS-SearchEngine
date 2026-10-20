"""Run the bounded fusion diagnostic with the retained source and fixture."""

import json
import os
import subprocess

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

IMAGE = "sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e"
EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"


def main():
    private = ROOT / "qualification/kafka/.runtime/phase37"
    override = private / "fusion.json"
    override.write_text(
        json.dumps(
            {
                "services": {
                    "probe": {
                        "image": IMAGE,
                        "cpus": 0.5,
                        "mem_limit": "512m",
                        "environment": {
                            "DATABASE_POOL_SIZE": "3",
                            "SEARCH_INDEXED_ENABLED": "true",
                        },
                    }
                }
            }
        )
    )
    state = (
        ROOT / "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation/state.json"
    )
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
        "/qualification/kafka/phase37_fusion_probe.py",
    ]
    with (EVIDENCE / "fusion-probe.log").open("x") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    (EVIDENCE / "fusion-probe-command.json").write_text(
        json.dumps({"command": command, "exit": result.returncode}, indent=2) + "\n"
    )
    if (private / "fusion-probe.json").exists():
        (EVIDENCE / "fusion-probe.json").write_bytes((private / "fusion-probe.json").read_bytes())
    assert result.returncode == 0


if __name__ == "__main__":
    main()
