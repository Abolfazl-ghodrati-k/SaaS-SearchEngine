"""Append-only latest-image read-path matrix, separate from diagnostic sampling."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--diagnostic", action="store_true")
    parser.add_argument("--single", action="store_true")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), default=500)
    parser.add_argument("--users", type=int, choices=(1, 5, 15), default=1)
    parser.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    label = "latest81-diagnostic" if args.diagnostic else "latest81-matrix"
    if args.single:
        assert not args.diagnostic
        label = f"latest81-trial-w{args.workers}-n{args.count}-u{args.users}"
    if args.diagnostic and (args.count, args.users) != (500, 1):
        label += f"-n{args.count}-u{args.users}"
    if not (args.diagnostic or args.single) and (args.count, args.users, args.workers) != (
        500,
        1,
        1,
    ):
        raise ValueError("Custom selection requires a separate diagnostic or single trial")
    output = ROOT / "docs/architecture/kafka-search-migration/evidence/T14" / label
    output.mkdir(parents=True, exist_ok=False)
    gate = ROOT / "docs/architecture/kafka-search-migration/evidence/T03/image81"
    image = json.loads((gate / "result.json").read_text())["image_id"]
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "checking",
        "image_id": image,
        "diagnostics": args.diagnostic,
        "api_workers": args.workers,
        "api_database_pool_total_limit": args.workers * 5,
        "seconds_per_run": args.seconds,
        "pipeline_workers": "stopped",
        "normal_cutover": False,
        "scope": "indexed metadata read workload; no writes, price/stock or freshness qualification",
        "runs": [],
    }

    def save():
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, env=None, timeout=1200, allowed=(0,)):
        with (output / name).open("x") as log:
            result = subprocess.run(
                command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout
            )
        if result.returncode not in allowed:
            raise RuntimeError(name + " exited " + str(result.returncode))
        return result.returncode

    def capture(command):
        return subprocess.check_output(command, cwd=ROOT, text=True).strip()

    observer = observer_file = None
    resource_sampler = resource_file = None
    observer_name = "latest81-pg-observer"
    api_started = False
    save()
    try:
        manifest = json.loads((gate / "source-manifest.json").read_text())
        changed = [
            name
            for name, digest in manifest.items()
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest
        ]
        if changed:
            raise ValueError("Source differs from qualified image: " + str(changed))
        assert capture(["docker", "image", "inspect", image, "--format", "{{.Id}}"]) == image
        names = capture(["docker", "ps", "--format", "{{.Names}}"]).splitlines()
        allowed_names = {
            "search-pilot-20261009-pilot-" + n + "-1" for n in ("postgres", "opensearch", "kafka")
        }
        if set(names) != allowed_names:
            raise ValueError("Other containers would confound timing: " + str(names))
        sql = "SELECT version_num FROM alembic_version; SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND backend_type='client backend' AND pid<>pg_backend_pid() AND xact_start IS NOT NULL"
        assert (
            capture(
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
                    sql,
                ]
            )
            == "0081\n0"
        )
        private = ROOT / "qualification/kafka/.runtime/benchmarks" / label
        private.mkdir(parents=True, exist_ok=False)
        override = private / "image.yaml"
        api_command = [
            "uvicorn",
            "search_platform.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--workers",
            str(args.workers),
            "--limit-concurrency",
            "128",
            "--no-access-log",
        ]
        override.write_text(
            f"services:\n  api:\n    image: {image}\n    command: {json.dumps(api_command)}\n"
            f"  probe:\n    image: {image}\n    cpus: 0.5\n    mem_limit: 512m\n"
        )
        compose = PILOT + ["-f", str(override)]
        env = {
            **os.environ,
            "SEARCH_INDEXED_ENABLED": "true",
            "PERFORMANCE_DIAGNOSTICS": "true" if args.diagnostic else "false",
        }
        run(
            compose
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
        api_started = True
        assert (
            capture(
                ["docker", "inspect", "search-pilot-20261009-pilot-api-1", "--format", "{{.Image}}"]
            )
            == image
        )
        run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], "resources-before.jsonl")
        if args.diagnostic:
            resource_file = (output / "resource-series.jsonl").open("x")
            resource_sampler = subprocess.Popen(
                [
                    "docker",
                    "stats",
                    "--format",
                    "{{json .}}",
                ],
                stdout=resource_file,
                stderr=subprocess.STDOUT,
            )
            observer_file = (output / "pg-waits.log").open("x")
            observer = subprocess.Popen(
                compose
                + [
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
                    "-e",
                    "OBS_SECONDS=900",
                    "probe",
                    "python",
                    "/qualification/kafka/observe_waits.py",
                ],
                cwd=ROOT,
                stdout=observer_file,
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 60
            while '"observer_ready": true' not in (output / "pg-waits.log").read_text():
                if observer.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Observer not ready")
                time.sleep(0.2)
            report["observer_resources"] = {"cpus": 0.125, "memory_mib": 128}
        roots = {
            500: "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation",
            5000: "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation",
            50000: "docs/p1/pilot-evidence/20261009-pilot/remediation",
        }
        matrix = (
            [(args.count, args.users)]
            if args.diagnostic or args.single
            else [(n, u) for n in roots for u in (1, 5, 15)]
        )
        target = ROOT / roots[5000] / "targets.json"
        report["harness_sha256"] = hashlib.sha256(
            (ROOT / "qualification/kafka/paired_load.py").read_bytes()
        ).hexdigest()
        report["targets_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        for count, users in matrix:
            trial = f"{label}-n{count}-u{users}"
            working = private / trial
            working.mkdir()
            shutil.copyfile(ROOT / roots[count] / "state.json", working / "state.json")
            shutil.copyfile(target, working / "targets.json")
            report.update(status="running", current_run=trial)
            save()
            print(json.dumps({"starting": trial}), flush=True)
            code = run(
                compose
                + [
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
                    str(working) + ":/evidence",
                    "-e",
                    "PILOT_BASE_URL=http://api:8000",
                    "-e",
                    "PILOT_EVIDENCE_ROOT=/evidence",
                    "probe",
                    "python",
                    "/qualification/kafka/paired_load.py",
                    "--label",
                    trial,
                    "--count",
                    str(count),
                    "--users",
                    str(users),
                    "--seconds",
                    str(args.seconds),
                    "--serving-path",
                    "indexed",
                ],
                trial + ".log",
                allowed=(0, 2),
            )
            result = json.loads((working / ("kafka-paired-load-" + trial + ".json")).read_text())
            (output / (trial + ".json")).write_text(json.dumps(result, indent=2) + "\n")
            report["runs"].append({"label": trial, "exit": code, "summary": result["summary"]})
            save()
            print(json.dumps({"finished": trial, "summary": result["summary"]}), flush=True)
            run(
                ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
                trial + "-resources.jsonl",
            )
        report["status"] = "measured"
    except Exception as exc:
        report.update(status="failed", reason=str(exc), error_type=type(exc).__name__)
        raise
    finally:
        if resource_sampler is not None:
            resource_sampler.terminate()
            resource_sampler.wait(timeout=15)
            resource_file.close()
        if observer is not None:
            subprocess.run(["docker", "stop", "--time", "2", observer_name], capture_output=True)
            observer.wait(timeout=15)
            observer_file.close()
        if api_started:
            run(["docker", "logs", "--timestamps", "search-pilot-20261009-pilot-api-1"], "api.log")
            run(PILOT + ["stop", "api"], "api-stop.log")
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
