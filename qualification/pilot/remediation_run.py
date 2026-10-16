"""Run measured stages against an owned pilot without overwriting historical evidence."""

import argparse
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", default="20261009-pilot")
    parser.add_argument("--stage", default="target")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--label", required=True)
    parser.add_argument("--postgres-cpus", type=float)
    parser.add_argument("--experimental-scalable", action="store_true")
    parser.add_argument("--diagnostic", choices=("scalability_queries", "selectivity_benchmark"))
    parser.add_argument("--catalog-count", type=int, choices=(500, 5000, 50000))
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--cohort")
    parser.add_argument("--ranking-reference")
    parser.add_argument("--capture-seconds", type=int, default=3600)
    args = parser.parse_args()
    assert args.label.replace("-", "").replace("_", "").isalnum()
    assert args.capture_seconds > 0 and args.repeats > 0
    if args.diagnostic:
        assert args.catalog_count is not None and args.stage == "target"
    assert args.cohort is None or args.diagnostic == "selectivity_benchmark"
    assert args.ranking_reference is None or args.diagnostic == "selectivity_benchmark"
    repo = Path(__file__).resolve().parents[2]
    private = Path.home() / ".cache/search-platform-pilot" / args.run_id
    owner = json.loads((private / "owner.json").read_text())
    assert owner["repository"] == str(repo)
    project = owner["project"]
    api_container = project + ("-scalable-api" if args.experimental_scalable else "-api-1")
    output = repo / "docs/p1/performance-evidence/20261009-remediation"
    output.mkdir(parents=True, exist_ok=True)
    log = output / (args.label + ".log")
    assert not log.exists(), "Evidence is append-only; choose a new label"
    provenance = {
        "api_image": subprocess.check_output(
            ["docker", "inspect", api_container, "--format", "{{.Image}}"], text=True
        ).strip(),
        "api_container": api_container,
        "experimental_scalable": args.experimental_scalable,
        "harness_sha256": {
            name: hashlib.sha256((repo / "qualification/pilot" / name).read_bytes()).hexdigest()
            for name in (
                "load.py",
                "common.py",
                "metrics.py",
                "catalogs.py",
                "capture.py",
                "remediation_run.py",
            )
        },
        "targets_sha256": hashlib.sha256(
            (
                repo / "docs/p1/pilot-evidence" / args.run_id / "remediation/targets.json"
            ).read_bytes()
        ).hexdigest(),
    }
    if args.diagnostic:
        for name in (args.diagnostic + ".py", "scalability_queries.py"):
            provenance["harness_sha256"][name] = hashlib.sha256(
                (repo / "qualification/pilot" / name).read_bytes()
            ).hexdigest()
    if args.ranking_reference:
        assert Path(args.ranking_reference).name == args.ranking_reference
        reference = (
            repo / "docs/p1/pilot-evidence" / args.run_id / "remediation" / args.ranking_reference
        )
        provenance["ranking_reference"] = args.ranking_reference
        provenance["ranking_reference_sha256"] = hashlib.sha256(reference.read_bytes()).hexdigest()
    public_settings = (
        "search_scalable_enabled",
        "search_cursor_seconds",
        "database_pool_size",
        "search_cursor_fetch_batch_max",
        "search_verification_batch_size",
        "search_memory_bytes",
        "search_batch_bytes",
        "search_spool_bytes",
        "search_snapshot_bytes",
        "search_aggregate_bytes",
        "search_execution_seconds",
    )
    provenance["api_settings"] = json.loads(
        subprocess.check_output(
            [
                "docker",
                "exec",
                api_container,
                "python",
                "-c",
                "import json; from search_platform.configuration.settings import Settings; "
                "s=Settings(); print(json.dumps({n:getattr(s,n) for n in "
                + repr(public_settings)
                + "}))",
            ],
            text=True,
        )
    )
    assert provenance["api_settings"]["search_scalable_enabled"] is args.experimental_scalable
    (output / (args.label + "-input-provenance.json")).write_text(json.dumps(provenance, indent=2))
    if args.postgres_cpus is not None:
        assert 1.5 <= args.postgres_cpus <= 4
        subprocess.run(
            ["docker", "update", "--cpus", str(args.postgres_cpus), project + "-postgres-1"],
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def postgres_snapshot(phase):
        query = """SELECT json_build_object(
          'at',clock_timestamp(),
          'database',(SELECT row_to_json(d) FROM pg_stat_database d WHERE datname=current_database()),
          'wal',(SELECT row_to_json(w) FROM pg_stat_wal w),
          'io',(SELECT json_agg(i) FROM pg_stat_io i),
          'activity',(SELECT json_agg(a) FROM (
            SELECT usename,state,wait_event_type,wait_event,count(*) FROM pg_stat_activity
            WHERE datname=current_database() GROUP BY 1,2,3,4) a))"""
        snapshot = subprocess.run(
            [
                "docker",
                "exec",
                "-u",
                "postgres",
                project + "-postgres-1",
                "psql",
                "-U",
                "search_admin",
                "-d",
                "search",
                "-At",
                "-c",
                query,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        (output / (args.label + "-pg-" + phase + ".json")).write_text(snapshot.stdout)

    began_utc = datetime.now(timezone.utc).isoformat()
    postgres_snapshot("before")
    command = [
        "docker",
        "compose",
        "--project-name",
        project,
        "--env-file",
        str(private / "pilot.env"),
        "-f",
        str(repo / "compose.yaml"),
        "-f",
        str(repo / "compose.pilot.yaml"),
        "--profile",
        "pilot",
        "run",
        "--rm",
        "--no-deps",
        "-e",
        "PILOT_EVIDENCE_ROOT=/evidence/remediation",
        "pilot-driver",
        "python",
        "/pilot/load.py",
        "--stage",
        args.stage,
        "--seconds",
        str(args.seconds),
        "--suffix",
        args.label,
    ]
    if args.experimental_scalable:
        # The normal API retains its false-by-default rejection contract. This
        # owned, separately named process is only a qualification target.
        position = command.index("pilot-driver")
        command[position:position] = ["-e", "PILOT_BASE_URL=http://" + api_container + ":8000"]
    if args.diagnostic:
        position = command.index("/pilot/load.py")
        command[position:] = [
            "/pilot/" + args.diagnostic + ".py",
            "--count",
            str(args.catalog_count),
            "--label",
            args.label,
        ]
        if args.diagnostic == "selectivity_benchmark":
            command.extend(["--repeats", str(args.repeats)])
            if args.cohort:
                command.extend(["--cohort", args.cohort])
            if args.ranking_reference:
                command.extend(["--ranking-reference", args.ranking_reference])
    capture_output = (output / (args.label + "-capture.log")).open("w")
    capture = subprocess.Popen(
        [
            "python3",
            str(repo / "qualification/pilot/capture.py"),
            project,
            str(output / (args.label + "-resources.jsonl")),
            "--seconds",
            str(args.capture_seconds),
        ],
        stdout=capture_output,
        stderr=subprocess.STDOUT,
    )
    start = time.perf_counter()
    try:
        with log.open("w") as file:
            result = subprocess.run(command, stdout=file, stderr=subprocess.STDOUT, check=False)
    finally:
        capture_exited_early = capture.poll() is not None
        capture_forced_kill = False
        if not capture_exited_early:
            capture.terminate()
        try:
            capture.wait(timeout=15)
        except subprocess.TimeoutExpired:
            capture_forced_kill = True
            capture.kill()
            capture.wait(timeout=5)
        finally:
            capture_output.close()
        postgres_snapshot("after")
    execution = {
        "label": args.label,
        "stage": args.stage,
        "diagnostic": args.diagnostic,
        "catalog_count": args.catalog_count,
        "repeats": args.repeats if args.diagnostic == "selectivity_benchmark" else None,
        "cohort": args.cohort,
        "scheduled_seconds": args.seconds,
        "exit_code": result.returncode,
        "wall_seconds": time.perf_counter() - start,
        "postgres_cpu_override": args.postgres_cpus,
        "began_utc": began_utc,
        "experimental_scalable": args.experimental_scalable,
        "resource_capture_exit_code": capture.returncode,
        "resource_capture_exited_early": capture_exited_early,
        "resource_capture_forced_kill": capture_forced_kill,
    }
    logs = subprocess.run(
        ["docker", "logs", "--since", began_utc, api_container],
        capture_output=True,
        text=True,
        check=True,
    )
    phases = []
    for line in (logs.stdout + logs.stderr).splitlines():
        if "search_phases " in line:
            phases.append(json.loads(line.split("search_phases ", 1)[1]))
    (output / (args.label + "-phases.jsonl")).write_text(
        "".join(json.dumps(phase) + "\n" for phase in phases)
    )
    (output / (args.label + "-execution.json")).write_text(json.dumps(execution, indent=2))
    print(json.dumps(execution), flush=True)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
