"""One-shot initial S1 paired diagnostic, with correctness work paused for timing."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import AUDIT, PILOT, ROOT


def main(label="1"):
    assert label.isdigit() and 1 <= int(label) <= 9
    output = ROOT / f"docs/architecture/kafka-search-migration/evidence/T14/s1-pair{label}"
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "status": "waiting_for_runtime_and_data_gates",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "S1 read-path diagnostic; pipeline workers stopped; no ingestion or freshness qualification",
        "diagnostics_enabled": False,
        "normal_cutover": False,
    }

    def save():
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, *, timeout=600, env=None, allow_performance_fail=False):
        with (output / name).open("x") as f:
            result = subprocess.run(
                command, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout
            )
        if result.returncode and not (allow_performance_fail and result.returncode == 2):
            raise RuntimeError(name + " exited " + str(result.returncode))
        return result.returncode

    save()
    paused = False
    api = False
    try:
        deadline = time.monotonic() + 5400
        gates = {
            "runtime": ROOT
            / "docs/architecture/kafka-search-migration/evidence/T04/runtime2/result.json",
            "s1": ROOT / "qualification/kafka/.runtime/audits/s1-oct18/result.json",
            "s2": ROOT / "qualification/kafka/.runtime/audits/s2-oct18/result.json",
        }
        if label != "1":
            gates["runtime"] = (
                ROOT / "docs/architecture/kafka-search-migration/evidence/T06/control3/result.json"
            )
        while time.monotonic() < deadline:
            current = {k: json.loads(p.read_text()) if p.exists() else {} for k, p in gates.items()}
            if current["runtime"].get("finished_utc"):
                if current["runtime"].get("status") != "passed" or current["runtime"].get(
                    "environment_restore_error"
                ):
                    raise ValueError("Runtime gate failed; repair before measurements")
                if current["s2"].get("finished_utc"):
                    if not current["s1"].get("qualified") or not current["s2"].get("qualified"):
                        raise ValueError("Fresh data gate failed")
                    break
            time.sleep(5)
        else:
            raise TimeoutError("Scoped prerequisites did not finish")
        # Read-only tools and isolated tests must not consume the timing budget.
        running = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"], text=True
        ).splitlines()
        forbidden = [
            n
            for n in running
            if n.startswith("search-kafka-migration-test-") or ("-probe-run-" in n and n != AUDIT)
        ]
        if forbidden:
            raise ValueError("Concurrent correctness/test drivers remain active: " + str(forbidden))
        if label == "1":
            run(["docker", "pause", AUDIT], "audit-pause.log")
            paused = True
        else:
            active = subprocess.check_output(
                PILOT
                + [
                    "exec",
                    "-T",
                    "postgres",
                    "psql",
                    "-U",
                    "search_admin",
                    "-d",
                    "search",
                    "-At",
                    "-c",
                    "SELECT count(*) FROM pg_stat_activity WHERE datname='search' AND backend_type='client backend' AND pid<>pg_backend_pid() AND xact_start IS NOT NULL",
                ],
                text=True,
            ).strip()
            if active != "0":
                raise ValueError("Retained audit or other client transaction still open")
            report["open_client_transactions_before_timing"] = 0
            state = subprocess.run(
                ["docker", "inspect", AUDIT, "--format", "{{.State.Running}}"],
                capture_output=True,
                text=True,
            )
            if state.returncode == 0 and state.stdout.strip() == "true":
                raise ValueError("Audit still running")
        private = ROOT / f"qualification/kafka/.runtime/benchmarks/s1-pair{label}"
        private.mkdir(parents=True, exist_ok=False)
        private.chmod(0o700)
        shutil.copyfile(
            ROOT
            / "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation/state.json",
            private / "state.json",
        )
        shutil.copyfile(
            ROOT
            / "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation/targets.json",
            private / "targets.json",
        )
        driver = ROOT / "qualification/kafka/.runtime/load-driver.yaml"
        driver.write_text("services:\n  probe:\n    cpus: 0.5\n    mem_limit: 512m\n")
        run(PILOT + ["run", "--rm", "--no-deps", "catalog-object-init"], "object-init.log")
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        report["harness_sha256"] = hashlib.sha256(
            (ROOT / "qualification/kafka/paired_load.py").read_bytes()
        ).hexdigest()
        report["results"] = {}
        for mode in ("verified", "indexed"):
            env = {**os.environ, "SEARCH_INDEXED_ENABLED": "true" if mode == "indexed" else "false"}
            run(
                PILOT
                + [
                    "up",
                    "-d",
                    "--no-deps",
                    "--force-recreate",
                    "--wait",
                    "--wait-timeout",
                    "120",
                    "api",
                ],
                mode + "-api.log",
                env=env,
            )
            api = True
            report["status"] = mode + "_running"
            save()
            command = PILOT + [
                "-f",
                str(driver),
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
                str(private) + ":/evidence",
                "-e",
                "PILOT_BASE_URL=http://api:8000",
                "-e",
                "PILOT_EVIDENCE_ROOT=/evidence",
                "probe",
                "python",
                "/qualification/kafka/paired_load.py",
                "--label",
                mode + "-s1-u1-pair" + label,
                "--count",
                "500",
                "--users",
                "1",
                "--seconds",
                "60",
                "--serving-path",
                mode,
            ]
            code = run(command, mode + "-load.log", allow_performance_fail=True)
            result = private / ("kafka-paired-load-" + mode + "-s1-u1-pair" + label + ".json")
            parsed = json.loads(result.read_text())
            report["results"][mode] = {"exit": code, "summary": parsed["summary"]}
            shutil.copyfile(result, output / (mode + "-result.json"))
            save()
        report["status"] = "measurement_complete"
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        if api:
            try:
                run(PILOT + ["stop", "api"], "api-stop.log")
            except Exception as exc:
                report["api_stop_error"] = type(exc).__name__
        if paused:
            try:
                run(["docker", "unpause", AUDIT], "audit-resume.log")
            except Exception as exc:
                report["audit_resume_error"] = type(exc).__name__
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
