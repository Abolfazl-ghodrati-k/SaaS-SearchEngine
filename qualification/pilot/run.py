"""Own one disposable Compose project; secrets stay outside the repository."""

import argparse
import json
import os
import secrets
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "up",
            "journey",
            "correctness",
            "concurrency",
            "freshness",
            "load",
            "metrics",
            "recovery",
            "regression",
            "all",
            "down",
            "cleanup",
        ),
    )
    parser.add_argument(
        "--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
    )
    parser.add_argument("--stage", default="all")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--suffix", default="")
    parser.add_argument(
        "--operation", choices=("lexical", "filtered", "facets", "sort", "pagination")
    )
    args = parser.parse_args()
    if not args.run_id.replace("-", "").isalnum() or len(args.run_id) > 40:
        parser.error("run-id must be alphanumeric/hyphens, <=40 characters")
    project = "search-pilot-" + args.run_id
    output = REPO / "docs/p1/pilot-evidence" / args.run_id
    private = Path.home() / ".cache/search-platform-pilot" / args.run_id
    marker = private / "owner.json"
    if args.action in ("up", "all"):
        private.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not marker.exists():
            output.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                json.dumps({"project": project, "repository": str(REPO), "output": str(output)})
            )
            env = private / "pilot.env"
            env.write_text(
                "\n".join(
                    [
                        "POSTGRES_PASSWORD=" + secrets.token_hex(24),
                        "APP_DB_PASSWORD=" + secrets.token_hex(24),
                        "WORKER_DB_PASSWORD=" + secrets.token_hex(24),
                        "AUTH_SIGNING_KEY=" + secrets.token_hex(32),
                        "OPENSEARCH_PASSWORD=Pilot-" + secrets.token_hex(24) + "!9",
                        "API_PORT=18009",
                        "PILOT_RUN_ID=" + args.run_id,
                        "PILOT_OUTPUT=" + str(output),
                        "PILOT_UID=" + str(os.getuid()),
                        "PILOT_GID=" + str(os.getgid()),
                    ]
                )
                + "\n"
            )
            env.chmod(0o600)
    if not marker.exists() or json.loads(marker.read_text()) != {
        "project": project,
        "repository": str(REPO),
        "output": str(output),
    }:
        parser.error("No matching owned pilot. Start with up/all using this run-id.")
    command = [
        "docker",
        "compose",
        "--project-name",
        project,
        "--env-file",
        str(private / "pilot.env"),
        "-f",
        str(REPO / "compose.yaml"),
        "-f",
        str(REPO / "compose.pilot.yaml"),
    ]

    qualification_failed = False

    def execute(arguments, log=None, allowed_exit_codes=(0,)):
        if log and (output / log).exists():
            sequence = 1
            original = log
            while (output / log).exists():
                log = original + "." + str(sequence)
                sequence += 1
        monitoring = None
        if log and arguments[:1] == ["--profile"]:
            monitoring = subprocess.Popen(
                [
                    "python3",
                    str(REPO / "qualification/pilot/capture.py"),
                    project,
                    str(output / (log + "-docker.jsonl")),
                    "--seconds",
                    "3600",
                ],
                cwd=REPO,
            )
        try:
            with (output / log).open("w") if log else open(os.devnull, "w") as file:
                result = subprocess.run(
                    command + arguments,
                    cwd=REPO,
                    stdout=file if log else None,
                    stderr=subprocess.STDOUT if log else None,
                    check=False,
                )
        finally:
            if monitoring:
                monitoring.terminate()
                monitoring.wait(timeout=10)
        if result.returncode not in allowed_exit_codes:
            raise SystemExit(result.returncode)
        return result.returncode

    if args.action in ("up", "all"):
        # Configuration evidence contains resource structure only, never expanded credentials.
        raw = subprocess.check_output(command + ["config", "--format", "json"], cwd=REPO)
        config = json.loads(raw)
        safe = {
            name: {
                key: value
                for key, value in service.items()
                if key
                in (
                    "cpus",
                    "mem_limit",
                    "mem_reservation",
                    "command",
                    "ports",
                    "networks",
                    "restart",
                    "user",
                    "security_opt",
                    "cap_drop",
                    "logging",
                    "deploy",
                )
            }
            | {
                "runtime_settings": {
                    key: value
                    for key, value in service.get("environment", {}).items()
                    if key
                    in (
                        "DATABASE_POOL_SIZE",
                        "WORKER_POLL_SECONDS",
                        "WORKER_PROJECTION_BATCH_SIZE",
                        "OPENSEARCH_JAVA_OPTS",
                    )
                }
            }
            for name, service in config["services"].items()
        }
        resource_file = output / "compose-resources.json"
        if not resource_file.exists():
            resource_file.write_text(json.dumps(safe, indent=2))
        (output / "compose-resources-current.json").write_text(json.dumps(safe, indent=2))
        targets = (REPO / "qualification/pilot/targets.json").read_bytes()
        target_file = output / "targets.json"
        if target_file.exists() and target_file.read_bytes() != targets:
            raise SystemExit(
                "Acceptance targets are frozen; use a new run ID for different targets."
            )
        if not target_file.exists():
            target_file.write_bytes(targets)
        if not (output / "inherited-status.txt").exists():
            (output / "inherited-status.txt").write_bytes(
                subprocess.check_output(["git", "status", "--short"], cwd=REPO)
            )
        execute(["up", "--build", "-d", "--wait", "--wait-timeout", "240"], "startup.log")
    script = {
        "journey": "journey.py",
        "correctness": "correctness.py",
        "concurrency": "concurrency.py",
        "freshness": "freshen_catalog.py",
        "load": "load.py",
        "metrics": "metrics.py",
    }
    driver = ["--profile", "pilot", "run", "--rm", "--no-deps", "pilot-driver"]

    def wait_healthy(service):
        until = time.monotonic() + 180
        while time.monotonic() < until:
            ids = subprocess.check_output(
                command + ["ps", "-q", service], cwd=REPO, text=True
            ).split()
            if ids:
                health = subprocess.check_output(
                    ["docker", "inspect", "--format", "{{.State.Health.Status}}", *ids], text=True
                ).split()
                if health and all(value == "healthy" for value in health):
                    return
            time.sleep(1)
        raise TimeoutError(service + " did not recover")

    if args.action not in ("up", "down", "cleanup"):
        wait_healthy("api")
    for action in (
        ["journey", "correctness", "concurrency", "freshness", "load", "recovery", "regression"]
        if args.action == "all"
        else [args.action]
    ):
        if action in script:
            arguments = [
                "--profile",
                "pilot",
                "run",
                "--rm",
                "--no-deps",
                "pilot-driver",
                "python",
                "/pilot/" + script[action],
            ]
            if action == "load":
                arguments += [
                    "--stage",
                    args.stage,
                    "--seconds",
                    str(args.seconds),
                    "--suffix",
                    args.suffix,
                ]
            if action == "load" and args.operation:
                arguments += ["--operation", args.operation]
            watcher = None
            watcher_log = None
            state_file = output / "state.json"
            if action == "journey" and (
                not state_file.exists()
                or not json.loads(state_file.read_text()).get("journey_complete")
            ):
                sequence = 0
                while (output / f"transition-searches-auto-{sequence}.json").exists() or (
                    output / f"transition-watch-auto-{sequence}.log"
                ).exists():
                    sequence += 1
                watcher_name = project + "-transition-watch-" + str(sequence)
                watcher_log = (output / f"transition-watch-auto-{sequence}.log").open("w")
                watcher = subprocess.Popen(
                    command
                    + [
                        "--profile",
                        "pilot",
                        "run",
                        "--rm",
                        "--no-deps",
                        "--name",
                        watcher_name,
                        "-e",
                        f"PILOT_WATCH_OUTPUT=transition-searches-auto-{sequence}.json",
                        "pilot-driver",
                        "python",
                        "/pilot/transition_watch.py",
                    ],
                    cwd=REPO,
                    stdout=watcher_log,
                    stderr=subprocess.STDOUT,
                )
            try:
                result_code = execute(
                    arguments,
                    action + ".log",
                    allowed_exit_codes=(0, 2) if action == "load" else (0,),
                )
                qualification_failed |= result_code == 2
                if watcher and watcher.wait(timeout=60):
                    raise SystemExit("Generation transition watcher failed; see retained log.")
            finally:
                if watcher:
                    if watcher.poll() is None:
                        subprocess.run(
                            ["docker", "stop", watcher_name],
                            check=False,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        watcher.wait(timeout=30)
                    watcher_log.close()
        if action == "regression":
            execute(
                driver + ["pytest", "-q", "-p", "no:cacheprovider", "/pilot/test_live.py"],
                "live-regression.log",
            )
        if action == "recovery":

            def probe(name):
                execute(
                    driver + ["python", "/pilot/recovery.py", name], "recovery-" + name + ".log"
                )

            probe("inventory")
            execute(["restart", "api"])
            wait_healthy("api")
            execute(["stop", "opensearch"])
            try:
                probe("engine-down")
            finally:
                execute(["start", "opensearch"])
                wait_healthy("opensearch")
            execute(["pause", "postgres"])
            try:
                probe("database-down")
            finally:
                execute(["unpause", "postgres"])
                wait_healthy("postgres")
            probe("verify")
            # Durable accepted indexing backlog survives worker loss/restart.
            execute(["stop", "indexer"])
            try:
                probe("prepare")
                execute(["restart", "worker"])
            finally:
                execute(["start", "indexer"])
                wait_healthy("indexer")
                wait_healthy("worker")
            probe("converge")
    if args.action in ("down", "cleanup"):
        # Compose project label bounds all affected containers/networks/volumes.
        execute(["down"] + (["--volumes"] if args.action == "cleanup" else []))
    print(f"Pilot {args.run_id}: {args.action} finished; evidence: {output}", flush=True)
    if qualification_failed:
        print(
            "Performance qualification failed; retained measurements and recovery checks remain available.",
            flush=True,
        )
        raise SystemExit(2)


if __name__ == "__main__":
    main()
