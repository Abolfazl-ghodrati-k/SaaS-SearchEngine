"""One-shot same S1 workload with payload-free server phase timing enabled."""

import json
import os
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main(label="1", observe=False):
    assert label.isdigit() and 1 <= int(label) <= 9
    output = ROOT / f"docs/architecture/kafka-search-migration/evidence/T14/s1-phases{label}"
    output.mkdir(parents=True, exist_ok=False)
    private = ROOT / "qualification/kafka/.runtime/benchmarks/s1-pair1"
    load_label = "indexed-s1-u1-phases" + (label if label != "1" else "")
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "starting",
        "scope": "Same frozen S1/u1 workload, diagnostics enabled; pipeline stopped",
        "normal_cutover": False,
    }

    def save():
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, env=None):
        with (output / name).open("x") as f:
            r = subprocess.run(
                command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env=env, timeout=300
            )
        if r.returncode not in (0, 2):
            raise RuntimeError(name + " exited " + str(r.returncode))
        return r.returncode

    save()
    observer = None
    observer_output = None
    observer_name = "kafka-phase-" + label + "-db-observer"
    try:
        running = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"], text=True
        ).splitlines()
        forbidden = [
            name
            for name in running
            if name.startswith("search-kafka-migration-test-")
            or "canonical-audit" in name
            or "validity-prepare" in name
            or "-probe-run-" in name
        ]
        if forbidden:
            raise ValueError("Complete correctness work before timing: " + str(forbidden))
        transactions = subprocess.check_output(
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
        if transactions != "0":
            raise ValueError("Another client transaction is still open")
        report["open_client_transactions_before_timing"] = 0
        env = {**os.environ, "SEARCH_INDEXED_ENABLED": "true", "PERFORMANCE_DIAGNOSTICS": "true"}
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
            "api-start.log",
            env,
        )
        report["image_id"] = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        report["status"] = "running"
        save()
        if observe:
            observer_output = (output / "pg-waits.log").open("x")
            command = PILOT + [
                "-f",
                str(ROOT / "qualification/kafka/.runtime/observer.yaml"),
                "--profile",
                "test",
                "run",
                "--rm",
                "--no-deps",
                "--name",
                observer_name,
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "-v",
                str(ROOT) + ":/workspace:ro",
                "-v",
                str(ROOT / "qualification") + ":/qualification:ro",
                "-e",
                "OBS_STATUS=/workspace/" + str((output / "result.json").relative_to(ROOT)),
                "probe",
                "python",
                "/qualification/kafka/observe_waits.py",
            ]
            observer = subprocess.Popen(
                command, cwd=ROOT, stdout=observer_output, stderr=subprocess.STDOUT
            )
            deadline = time.monotonic() + 60
            while '"observer_ready": true' not in (output / "pg-waits.log").read_text():
                if observer.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Observer did not become ready")
                time.sleep(0.2)
            report["additional_diagnostic_observer"] = {
                "cpus": 0.125,
                "memory_mib": 128,
                "purpose": "payload-free wait classification",
            }
            save()
        code = run(
            PILOT
            + [
                "-f",
                str(ROOT / "qualification/kafka/.runtime/load-driver.yaml"),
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
                load_label,
                "--count",
                "500",
                "--users",
                "1",
                "--seconds",
                "60",
                "--serving-path",
                "indexed",
            ],
            "load.log",
        )
        result = json.loads((private / ("kafka-paired-load-" + load_label + ".json")).read_text())
        (output / "load-result.json").write_text(json.dumps(result, indent=2) + "\n")
        report.update(status="measured", exit=code, summary=result["summary"])
        run(
            ["docker", "logs", "--timestamps", "search-pilot-20261009-pilot-api-1"],
            "api-phases.log",
        )
    except Exception as exc:
        report.update(status="failed", reason=str(exc))
        raise
    finally:
        if observer is not None:
            subprocess.run(["docker", "stop", "--time", "2", observer_name], capture_output=True)
            observer.wait(timeout=15)
            if observer_output is not None:
                observer_output.close()
        run(PILOT + ["stop", "api"], "api-stop.log")
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
