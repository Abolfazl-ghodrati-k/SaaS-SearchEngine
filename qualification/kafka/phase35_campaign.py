"""Bounded Phase 3 source comparisons; reuses owned synthetic read fixtures, no migrations.

One invocation runs a single configuration, always stopping its API and observer.
An append-only output directory prevents rewriting previous evidence.
"""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

BASE = "search-pilot-20261009-pilot-"
IMAGE = "sha256:b1debec4545fac76e37d36a5aa56b7b903a50098f0896ec386d405a79f60ffd7"


def capture(command):
    return subprocess.check_output(
        command, cwd=ROOT, text=True, stderr=subprocess.STDOUT, timeout=45
    ).strip()


def sample(stop, output):
    with output.open("x") as file:
        while not stop.is_set():
            row = {"utc_ns": time.time_ns(), "host": {}}
            for name in (
                "stat",
                "meminfo",
                "vmstat",
                "diskstats",
                "pressure/cpu",
                "pressure/memory",
                "pressure/io",
                "loadavg",
            ):
                try:
                    row["host"][name] = Path("/proc", name).read_text()
                except OSError:
                    pass
            row["containers"] = {}
            for service in ("api", "postgres", "opensearch", "kafka", "phase1-driver"):
                container = BASE + service + "-1" if service != "phase1-driver" else "phase1-driver"
                cmd = [
                    "docker",
                    "exec",
                    container,
                    "sh",
                    "-c",
                    "for f in cpu.stat cpu.pressure memory.current memory.events memory.pressure io.stat io.pressure; do echo FILE:$f; cat /sys/fs/cgroup/$f; done",
                ]
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                if result.returncode == 0:
                    row["containers"][service] = result.stdout
            file.write(json.dumps(row) + "\n")
            file.flush()
            stop.wait(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--schema", default="0082")
    parser.add_argument("--slow", action="store_true")
    parser.add_argument("--no-aggregate", action="store_true")
    parser.add_argument("--pools", default="5")
    parser.add_argument("--light", action="store_true")
    parser.add_argument("--cpu-profile", action="store_true")
    parser.add_argument("--profile-every", type=int, default=20)
    parser.add_argument("--users", type=int, choices=(1, 5, 15), default=15)
    parser.add_argument("--seconds", type=int, default=45)
    parser.add_argument("--driver-cpus", type=float, default=0.5)
    parser.add_argument("--count", type=int, choices=(500, 5000, 50000), default=5000)
    parser.add_argument("--api-cpus", type=float, choices=(1.5, 2.0), default=1.5)
    parser.add_argument("--restart-probe", action="store_true")
    parser.add_argument("--production", action="store_true")
    parser.add_argument("--ineligible-diagnostic", action="store_true")
    parser.add_argument("--cursor-restart-probe", action="store_true")
    args = parser.parse_args()
    assert not args.cursor_restart_probe or args.production
    image = args.image
    assert args.label.replace("-", "").isalnum()
    pools = [int(v) for v in args.pools.split(",")]
    assert pools in ([5], [4], [2, 2], [6], [3, 3])
    assert 15 <= args.seconds <= 120 and args.driver_cpus in (0.5, 1.0)
    output = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5" / args.label
    output.mkdir(parents=True, exist_ok=False)
    private = ROOT / "qualification/kafka/.runtime/phase35" / args.label
    private.mkdir(parents=True, exist_ok=False)
    report = {
        "utc": datetime.now(timezone.utc).isoformat(),
        "status": "checking",
        "source_revision": capture(["git", "rev-parse", "HEAD"]),
        "image": image,
        "pools": pools,
        "catalog_count": args.count,
        "api_cpus": args.api_cpus,
        "users": args.users,
        "seconds": args.seconds,
        "driver_cpus": args.driver_cpus,
        "light": args.light,
        "cpu_profile": args.cpu_profile,
        "profile_every": args.profile_every,
        "normal_cutover": False,
        "aggregate_diagnostics": not args.no_aggregate,
        "production_entrypoint": args.production,
        "catalog_qualification_eligible": not args.ineligible_diagnostic,
    }

    def save():
        (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, **kwargs):
        with (output / name).open("x") as log:
            result = subprocess.run(
                command,
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=args.seconds + 240,
                **kwargs,
            )
        return result.returncode

    save()
    observer = None
    observer_log = None
    stop = threading.Event()
    sampler = None
    compose = None
    try:
        manifest = json.loads(Path(args.source_manifest).read_text())
        report["host_matches_image_manifest"] = all(
            hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == d for p, d in manifest.items()
        )
        (output / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        report["frozen_source_manifest_verified"] = True
        running = capture(["docker", "ps", "--format", "{{.Names}}"]).splitlines()
        assert set(running) == {BASE + s + "-1" for s in ("postgres", "opensearch", "kafka")}, (
            running
        )
        report["before"] = []
        for service in ("postgres", "opensearch", "kafka"):
            body = json.loads(capture(["docker", "inspect", BASE + service + "-1"]))[0]
            report["before"].append(
                {
                    "service": service,
                    "image": body["Image"],
                    "cpus": body["HostConfig"]["NanoCpus"] / 1e9,
                    "memory": body["HostConfig"]["Memory"],
                }
            )
        sql = "SELECT version_num FROM alembic_version; SHOW max_connections; SHOW shared_buffers; SHOW work_mem; SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND xact_start IS NOT NULL"
        report["database"] = capture(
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
        assert report["database"].startswith(args.schema + "\n") and report["database"].endswith(
            "\n0"
        )
        override = private / "override.yaml"
        services = {
            "api": {
                "image": image,
                "cpus": args.api_cpus,
                "volumes": [str(ROOT / "qualification") + ":/qualification:ro"],
                "environment": {
                    "PYTHONPATH": "/qualification/kafka:/app/src",
                    "PHASE1_POOLS": args.pools,
                    "PHASE2_SCHEMA": args.schema,
                    "PHASE1_LIGHT": "true" if args.light else "false",
                    "PHASE1_CPU_PROFILE": "true" if args.cpu_profile else "false",
                    "PHASE1_PROFILE_EVERY": str(args.profile_every),
                    "SEARCH_INDEXED_ENABLED": "true",
                    "PERFORMANCE_DIAGNOSTICS": "false" if args.no_aggregate else "true",
                    "SEARCH_SLOW_REQUEST_MS": "400" if args.slow else "0",
                },
                "command": [
                    "uvicorn",
                    "phase3_runtime:create_app",
                    "--factory",
                    "--host",
                    "0.0.0.0",
                    "--port",
                    "8000",
                    "--workers",
                    str(len(pools)),
                    "--limit-concurrency",
                    "128",
                    "--no-access-log",
                ],
            },
            "probe": {"image": image, "cpus": args.driver_cpus, "mem_limit": "512m"},
        }
        if args.production:
            assert len(set(pools)) == 1 and not args.restart_probe
            services["api"]["environment"]["DATABASE_POOL_SIZE"] = str(pools[0])
            command = services["api"]["command"]
            command[1] = "search_platform.main:app"
            command.remove("--factory")
        override.write_text(json.dumps({"services": services}))
        compose = PILOT + ["-f", str(override)]
        assert (
            run(
                compose
                + [
                    "up",
                    "-d",
                    "--no-deps",
                    "--force-recreate",
                    "--wait",
                    "--wait-timeout",
                    "90",
                    "api",
                ],
                "api-start.log",
            )
            == 0
        )
        body = json.loads(capture(["docker", "inspect", BASE + "api-1"]))[0]
        assert body["Image"] == image
        report["api_command"] = body["Config"]["Cmd"]
        image_manifest = json.loads(
            capture(
                [
                    "docker",
                    "exec",
                    BASE + "api-1",
                    "python",
                    "-c",
                    "import hashlib,json,pathlib; print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in "
                    + repr(list(manifest))
                    + "}))",
                ]
            )
        )
        assert image_manifest == manifest, "Actual image bytes differ from manifest"
        report["api_limits"] = {
            "cpus": body["HostConfig"]["NanoCpus"] / 1e9,
            "memory": body["HostConfig"]["Memory"],
        }
        assert report["api_limits"] == {"cpus": args.api_cpus, "memory": 805306368}
        state_root = (
            ROOT
            / {
                500: "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation",
                5000: "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation",
                50000: "docs/p1/pilot-evidence/20261009-pilot/remediation",
            }[args.count]
        )
        for name in ("state.json", "targets.json"):
            source = (
                state_root / name
                if name == "state.json"
                else ROOT
                / "docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation/targets.json"
            )
            shutil.copyfile(source, private / name)
        report["native_schema_required"] = args.schema
        report["slow_capture"] = args.slow
        report["diagnostic_hashes"] = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "qualification/kafka").glob("phase[123]_*.py"))
        }
        observer_override = private / "observer.yaml"
        observer_override.write_text(
            json.dumps({"services": {"probe": {"cpus": 0.25, "mem_limit": "256m"}}})
        )
        report["observer_limits"] = {"cpus": 0.25, "memory_mib": 256}
        observer_log = (output / "observer.jsonl").open("x")
        observer = subprocess.Popen(
            compose
            + [
                "-f",
                str(observer_override),
                "--profile",
                "test",
                "run",
                "--rm",
                "--no-deps",
                "--name",
                "phase1-observer",
                "-v",
                str(ROOT / "qualification") + ":/qualification:ro",
                "-e",
                "OBS_SECONDS=" + str(args.seconds + 90),
                "probe",
                "python",
                "/qualification/kafka/phase1_observer.py",
            ],
            cwd=ROOT,
            stdout=observer_log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.perf_counter() + 120
        while '"observer_ready": true' not in (output / "observer.jsonl").read_text():
            assert observer.poll() is None and time.perf_counter() < deadline, (
                "observer startup failed"
            )
            time.sleep(0.2)
        sampler = threading.Thread(target=sample, args=(stop, output / "resources.jsonl"))
        sampler.start()
        report["status"] = "running"
        save()
        load_command = compose + [
            "--profile",
            "test",
            "run",
            "--rm",
            "--no-deps",
            "--name",
            "phase1-driver",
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
            "/qualification/kafka/phase1_load.py",
            "--label",
            args.label,
            "--count",
            str(args.count),
            "--users",
            str(args.users),
            "--seconds",
            str(args.seconds),
            "--serving-path",
            "indexed",
        ]
        report["load_exit"] = run(load_command, "load.log")
        assert report["load_exit"] in (0, 2)
        result = json.loads((private / ("kafka-paired-load-" + args.label + ".json")).read_text())
        if args.ineligible_diagnostic:
            assert args.count == 50000
            result["summary"]["workload_contract_passed"] = result["summary"]["passed"]
            result["summary"]["catalog_coverage_passed"] = False
            result["summary"]["qualification_note"] = (
                "UNQUALIFIED: retained eligible offer coverage is incomplete; metadata-only historical workload is a diagnostic, not valid 50K catalog qualification. No catalog writes or gate relaxation."
            )
            result["summary"]["passed"] = False
        (output / "load.json").write_text(json.dumps(result, indent=2) + "\n")
        report.update(status="measured", summary=result["summary"])
        final_body = json.loads(capture(["docker", "inspect", BASE + "api-1"]))[0]
        report["api_health"] = final_body["State"].get("Health", {}).get("Status")
        report["container_restart_count"] = final_body["RestartCount"]
        if args.production:
            import re

            production_logs = capture(["docker", "logs", BASE + "api-1"])
            report["production_server_pids"] = [
                int(pid) for pid in re.findall(r"Started server process \[(\d+)\]", production_logs)
            ]
            assert len(report["production_server_pids"]) == len(pools)
            if args.cursor_restart_probe:
                probe_command = list(load_command[: load_command.index("probe")])
                probe_command[probe_command.index("--name") + 1] = "phase3-cursor-probe"
                probe_command += [
                    "probe",
                    "python",
                    "/qualification/kafka/phase3_cursor_restart.py",
                ]
                with (output / "cursor-restart.log").open("x") as probe_log:
                    probe = subprocess.Popen(
                        probe_command, cwd=ROOT, stdout=probe_log, stderr=subprocess.STDOUT
                    )
                    try:
                        deadline = time.monotonic() + 90
                        while not (private / "cursor-probe-ready.json").exists():
                            assert probe.poll() is None and time.monotonic() < deadline, (
                                "Cursor probe did not open its first page"
                            )
                            time.sleep(0.2)
                        victims = report["production_server_pids"]
                        capture(
                            [
                                "docker",
                                "exec",
                                BASE + "api-1",
                                "python",
                                "-c",
                                "import os,signal;"
                                + ";".join(f"os.kill({pid},signal.SIGKILL)" for pid in victims),
                            ]
                        )
                        deadline = time.monotonic() + 45
                        while True:
                            replacement_logs = capture(["docker", "logs", BASE + "api-1"])
                            replacements = [
                                int(pid)
                                for pid in re.findall(
                                    r"Started server process \[(\d+)\]", replacement_logs
                                )
                            ]
                            if len(replacements) == 2 * len(pools) and replacement_logs.count(
                                "Application startup complete."
                            ) >= 2 * len(pools):
                                break
                            assert time.monotonic() < deadline, "Production workers did not replace"
                            time.sleep(0.5)
                        (private / "cursor-probe-resume").touch()
                        assert probe.wait(timeout=45) == 0, "Durable cursor restart probe failed"
                        cursor_result = json.loads(
                            (private / "cursor-restart-result.json").read_text()
                        )
                        assert cursor_result["passed"]
                        report["production_cursor_restart"] = {
                            "victims": victims,
                            "server_pids_after": replacements,
                            **cursor_result,
                        }
                        (output / "cursor-restart-result.json").write_text(
                            json.dumps(report["production_cursor_restart"], indent=2) + "\n"
                        )
                    finally:
                        if probe.poll() is None:
                            subprocess.run(
                                ["docker", "stop", "--time", "2", "phase3-cursor-probe"],
                                capture_output=True,
                                timeout=30,
                            )
                            probe.wait(timeout=30)

        if args.restart_probe:
            assert len(pools) == 2
            logs = capture(["docker", "logs", BASE + "api-1"])
            identities = [
                json.loads(line.split("phase1_identity ", 1)[1])
                for line in logs.splitlines()
                if "phase1_identity " in line
            ]
            victim = identities[0]["pid"]
            report["restart_probe"] = {
                "victim_pid": victim,
                "before": identities,
                "scope": "idle worker kill after timed load; no in-flight recovery claim",
            }
            capture(
                [
                    "docker",
                    "exec",
                    BASE + "api-1",
                    "python",
                    "-c",
                    f"import os,signal;os.kill({victim},signal.SIGKILL)",
                ]
            )
            deadline = time.monotonic() + 60
            while True:
                logs = capture(["docker", "logs", BASE + "api-1"])
                current = [
                    json.loads(line.split("phase1_identity ", 1)[1])
                    for line in logs.splitlines()
                    if "phase1_identity " in line
                ]
                if len(current) == len(identities) + 1:
                    break
                assert time.monotonic() < deadline, "Worker replacement failed"
                time.sleep(1)
            assert current[-1]["pid"] != victim and current[-1]["pool"] == pools[0]
            replacement_command = list(load_command)
            replacement_command[replacement_command.index("--label") + 1] = (
                args.label + "-restarted"
            )
            replacement_command[replacement_command.index("--seconds") + 1] = "15"
            report["restart_probe"]["load_exit"] = run(replacement_command, "restarted-load.log")
            restarted = json.loads(
                (private / ("kafka-paired-load-" + args.label + "-restarted.json")).read_text()
            )
            (output / "restarted-load.json").write_text(json.dumps(restarted, indent=2) + "\n")
            report["restart_probe"].update(after=current, summary=restarted["summary"])
            assert restarted["summary"]["success_fraction"] == 1

    except Exception as exc:
        report.update(status="failed", error=str(exc))
        raise
    finally:
        stop.set()
        if sampler is not None:
            sampler.join(timeout=60)
        if observer is not None:
            subprocess.run(
                ["docker", "stop", "--time", "2", "phase1-observer"],
                capture_output=True,
                timeout=30,
            )
            observer.wait(timeout=30)
            observer_log.close()
        if compose is not None:
            logs = capture(["docker", "logs", "--timestamps", BASE + "api-1"])
            with gzip.open(output / "api.log.gz", "wt") as log:
                log.write(logs + "\n")
            report["api_stop_exit"] = run(compose + ["stop", "api"], "api-stop.log")
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()
    print(
        json.dumps(
            {"label": args.label, "summary": report.get("summary"), "status": report["status"]}
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
