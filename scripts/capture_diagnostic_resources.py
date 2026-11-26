"""Bounded, read-only resource sampling for explicitly owned local containers.

Input: {"run_id": "...", "containers": {"api": "full64hexid", ...}}.
Every inspected container must carry p2.owner=<run_id>. No broad Docker selection,
container changes, environment dumps, command lines, query text or SQL parameters
are captured. Credentials for optional OpenSearch probes remain in private env.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

IDENTIFIER = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,62}\Z")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}\Z")
POSTGRES_SQL = """SELECT json_build_object(
 'database', current_database(),
 'read_only', current_setting('default_transaction_read_only'),
 'max_connections', current_setting('max_connections')::int,
 'database_stats', (SELECT row_to_json(s) FROM
   (SELECT numbackends,xact_commit,xact_rollback,blks_read,blks_hit,
    temp_files,temp_bytes,deadlocks FROM pg_stat_database
    WHERE datname=current_database()) s),
 'waits', (SELECT coalesce(json_agg(s),'[]'::json) FROM
   (SELECT state,wait_event_type,wait_event,count(*) AS backends
    FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()
    GROUP BY state,wait_event_type,wait_event) s),
 'wal', (SELECT row_to_json(s) FROM
   (SELECT wal_records,wal_fpi,wal_bytes,wal_buffers_full FROM pg_stat_wal) s));"""


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text())
    if not isinstance(manifest.get("run_id"), str) or not IDENTIFIER.fullmatch(manifest["run_id"]):
        raise ValueError("Manifest needs a bounded run_id")
    containers = manifest.get("containers")
    if not isinstance(containers, dict) or not 1 <= len(containers) <= 10:
        raise ValueError("Declare 1..10 explicitly owned containers")
    if any(
        not isinstance(role, str)
        or not IDENTIFIER.fullmatch(role)
        or not isinstance(identifier, str)
        or not CONTAINER_ID.fullmatch(identifier)
        for role, identifier in containers.items()
    ) or len(set(containers.values())) != len(containers):
        raise ValueError("Roles must select distinct immutable full container IDs")
    return {"run_id": manifest["run_id"], "containers": containers}


def command(arguments: list[str], timeout: float) -> dict[str, Any]:
    """Never publish stderr: Docker errors may contain private context details."""
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            return {"error": "command_failed", "exit_code": result.returncode}
        return {"stdout": result.stdout}
    except subprocess.TimeoutExpired:
        return {"error": "probe_timeout", "timeout_seconds": timeout}
    except OSError:
        return {"error": "command_unavailable"}


def local_socket(explicit: str | None, timeout: float) -> str:
    if explicit:
        endpoint = explicit
    elif os.environ.get("DOCKER_HOST"):
        endpoint = os.environ["DOCKER_HOST"]
    else:
        result = command(
            ["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"], timeout
        )
        if "error" in result:
            raise ValueError("Could not resolve the current local Docker Unix endpoint")
        endpoint = json.loads(result["stdout"])
    if endpoint.startswith("unix://"):
        endpoint = endpoint[7:]
    if not endpoint.startswith("/") or "\x00" in endpoint:
        raise ValueError("Only an explicit local Docker Unix socket is supported")
    return endpoint


def owned_inspect(inspect: dict[str, Any], identifier: str, run_id: str) -> dict[str, Any]:
    if (
        inspect.get("Id") != identifier
        or inspect.get("Config", {}).get("Labels", {}).get("p2.owner") != run_id
    ):
        raise ValueError("Container identity/ownership does not match the declared run")
    config, state = inspect.get("HostConfig", {}), inspect.get("State", {})
    quota, period = config.get("CpuQuota", 0), config.get("CpuPeriod", 0)
    cpu_limit = config.get("NanoCpus", 0) / 1e9
    if not cpu_limit and quota > 0 and period > 0:
        cpu_limit = quota / period
    return {
        "container_id": identifier,
        "image_id": inspect.get("Image"),
        "cpu_limit_cores": cpu_limit or None,
        "cpuset_cpus": config.get("CpusetCpus", ""),
        "memory_limit_bytes": config.get("Memory", 0),
        "memory_swap_limit_bytes": config.get("MemorySwap", 0),
        "running": state.get("Running", False),
        "oom_killed": state.get("OOMKilled", False),
        "restart_count": inspect.get("RestartCount", 0),
        "health": state.get("Health", {}).get("Status", "not_configured"),
        "started_at": state.get("StartedAt"),
    }


def container_sample(client: httpx.Client, identifier: str, run_id: str) -> dict[str, Any]:
    try:
        response = client.get(f"/containers/{identifier}/json")
        response.raise_for_status()
        result = owned_inspect(response.json(), identifier, run_id)
        if not result["running"]:
            return {**result, "error": "owned_container_not_running"}
        response = client.get(
            f"/containers/{identifier}/stats", params={"stream": "false", "one-shot": "true"}
        )
        response.raise_for_status()
        stats = response.json()
        memory, cpu = stats.get("memory_stats", {}), stats.get("cpu_stats", {})
        if not isinstance(cpu.get("cpu_usage", {}).get("total_usage"), int) or not isinstance(
            memory.get("usage"), int
        ):
            return {**result, "error": "docker_stats_incomplete"}
        detail = memory.get("stats", {})
        result.update(
            cpu_sample_monotonic=time.monotonic(),
            sampled_at=stats.get("read"),
            cpu_usage_ns=cpu.get("cpu_usage", {}).get("total_usage"),
            throttling=cpu.get("throttling_data", {}),
            memory_usage_bytes=memory.get("usage"),
            memory_stats=detail,
            rss_bytes=detail.get("rss", detail.get("anon")),
            pids_current=stats.get("pids_stats", {}).get("current"),
            block_io=stats.get("blkio_stats", {}).get("io_service_bytes_recursive"),
        )
        return result
    except ValueError:
        return {"error": "ownership_or_payload_invalid"}
    except (httpx.HTTPError, KeyError, TypeError, AttributeError):
        return {"error": "docker_probe_failed"}


def postgres_sample(
    container: str, database: str, user: str, timeout: float, docker_socket: str | None = None
) -> dict[str, Any]:
    prefix = ["docker", "--host", "unix://" + docker_socket] if docker_socket else ["docker"]
    result = command(
        prefix
        + [
            "exec",
            "-e",
            "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=350",
            container,
            "psql",
            "-XqAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            user,
            "-d",
            database,
            "-c",
            POSTGRES_SQL,
        ],
        timeout,
    )
    if "error" in result:
        return result
    try:
        value = json.loads(result["stdout"])
        if value.get("database") != database or value.get("read_only") != "on":
            return {"error": "postgres_identity_or_readonly_mismatch"}
        return value
    except (ValueError, TypeError, AttributeError):
        return {"error": "postgres_payload_invalid"}


def host_sample(proc_root: Path = Path("/proc")) -> dict[str, Any]:
    try:
        memory = {}
        for line in (proc_root / "meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                memory[key + "_bytes"] = int(value.split()[0]) * 1024
        vm = dict(line.split() for line in (proc_root / "vmstat").read_text().splitlines())
        cpu = next(
            line
            for line in (proc_root / "stat").read_text().splitlines()
            if line.startswith("cpu ")
        )
        return {
            **memory,
            "swap_in_pages": int(vm["pswpin"]),
            "swap_out_pages": int(vm["pswpout"]),
            "cpu_ticks": list(map(int, cpu.split()[1:])),
            "observer_process_cpu_seconds": time.process_time(),
            "pressure": {
                name: (proc_root / "pressure" / name).read_text()[:2048]
                for name in ("cpu", "memory", "io")
                if (proc_root / "pressure" / name).exists()
            },
        }
    except (OSError, ValueError, KeyError, StopIteration):
        return {"error": "host_probe_incomplete"}


def process_sample(pid: int, proc_root: Path = Path("/proc")) -> dict[str, Any]:
    try:
        text_value = (proc_root / str(pid) / "stat").read_text()
        fields = text_value[text_value.rfind(")") + 2 :].split()
        # stat fields 14/15/22 after removing pid and parenthesized comm.
        return {
            "pid": pid,
            "user_ticks": int(fields[11]),
            "system_ticks": int(fields[12]),
            "start_ticks": int(fields[19]),
            "clock_ticks_per_second": os.sysconf("SC_CLK_TCK"),
        }
    except (OSError, ValueError, IndexError):
        return {"pid": pid, "error": "process_probe_unavailable"}


def engine_sample(client: httpx.Client) -> dict[str, Any]:
    try:
        response = client.get(
            "/_nodes/stats/thread_pool,jvm",
            params={
                "filter_path": "nodes.*.thread_pool.*.queue,nodes.*.thread_pool.*.active,nodes.*.thread_pool.*.rejected,nodes.*.jvm.mem.heap_used_in_bytes,nodes.*.jvm.mem.heap_max_in_bytes,nodes.*.jvm.gc.collectors"
            },
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload.get("nodes"), dict):
            return {"error": "engine_payload_invalid"}
        return payload
    except (httpx.HTTPError, ValueError, AttributeError):
        return {"error": "engine_probe_failed"}


def capture_window(
    output: Any,
    manifest: dict,
    docker: Any,
    *,
    seconds: float,
    interval: float,
    pg_database: str,
    pg_user: str,
    probe_timeout: float,
    pids: list[int],
    engine: Any = None,
    docker_socket: str | None = None,
) -> dict[str, Any]:
    started, sequence = time.monotonic(), 0
    samples, incomplete, previous_sequence = 0, 0, -1
    previous: dict[str, tuple[float, int]] = {}
    with ThreadPoolExecutor(max_workers=min(12, len(manifest["containers"]) + 3)) as pool:
        while time.monotonic() - started < seconds:
            scheduled = started + sequence * interval
            time.sleep(max(0, scheduled - time.monotonic()))
            begin = time.monotonic()
            if begin - started >= seconds:
                break
            futures = {
                role: pool.submit(container_sample, docker, identifier, manifest["run_id"])
                for role, identifier in manifest["containers"].items()
            }
            pg = None
            if "postgres" in manifest["containers"]:
                pg = pool.submit(
                    postgres_sample,
                    manifest["containers"]["postgres"],
                    pg_database,
                    pg_user,
                    probe_timeout,
                    docker_socket,
                )
            os_future = pool.submit(engine_sample, engine) if engine is not None else None
            containers = {role: future.result() for role, future in futures.items()}
            for role, value in containers.items():
                usage = value.get("cpu_usage_ns")
                sampled_at = value.get("cpu_sample_monotonic", begin)
                if isinstance(usage, int):
                    if role in previous:
                        at, total = previous[role]
                        if usage >= total and sampled_at > at:
                            value["cpu_consumed_cores"] = (usage - total) / (
                                (sampled_at - at) * 1e9
                            )
                    previous[role] = (sampled_at, usage)
            sample = {
                "kind": "resource_sample",
                "run_id": manifest["run_id"],
                "sequence": sequence,
                "at_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds": begin - started,
                "scheduled_elapsed_seconds": sequence * interval,
                "scheduling_lag_seconds": max(0, begin - scheduled),
                "missed_slots_before": max(0, sequence - previous_sequence - 1),
                "containers": containers,
                "host": host_sample(),
                "processes": [process_sample(pid) for pid in pids],
                "postgres": pg.result() if pg else {"not_configured": True},
                "opensearch": os_future.result() if os_future else {"not_configured": True},
            }
            sample["probe_elapsed_seconds"] = time.monotonic() - begin
            sample["complete"] = (
                not any("error" in value for value in containers.values())
                and "error" not in sample["host"]
                and "error" not in sample["postgres"]
                and "error" not in sample["opensearch"]
                and not any("error" in value for value in sample["processes"])
            )
            output.write(json.dumps(sample, separators=(",", ":")) + "\n")
            output.flush()
            samples += 1
            incomplete += int(not sample["complete"])
            previous_sequence = sequence
            sequence += 1
            # Skip missed slots instead of claiming back-to-back catches are 1s samples.
            sequence = max(sequence, int((time.monotonic() - started) // interval) + 1)
    return {
        "kind": "resource_summary",
        "samples": samples,
        "incomplete_samples": incomplete,
        "missed_slots_before_last_sample": max(0, previous_sequence + 1 - samples),
        "elapsed_seconds": time.monotonic() - started,
        "all_configured_probes_complete": samples > 0 and incomplete == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--interval", type=float, default=1)
    parser.add_argument("--probe-timeout", type=float, default=0.8)
    parser.add_argument("--docker-socket")
    parser.add_argument("--pg-database", required=True)
    parser.add_argument("--pg-user", default="search_admin")
    parser.add_argument("--pid", action="append", type=int, default=[])
    parser.add_argument("--opensearch-url")
    parser.add_argument("--opensearch-insecure", action="store_true")
    args = parser.parse_args(argv)
    if (
        not 0 < args.seconds <= 1800
        or not 0.25 <= args.interval <= 10
        or not 0.1 <= args.probe_timeout <= 2
    ):
        raise ValueError("Use bounded duration <=1800s, interval0.25..10s and timeout0.1..2s")
    if not IDENTIFIER.fullmatch(args.pg_database) or not IDENTIFIER.fullmatch(args.pg_user):
        raise ValueError("Explicit PostgreSQL database and user must be simple bounded names")
    if len(args.pid) > 4 or any(pid <= 0 for pid in args.pid):
        raise ValueError("Select at most four explicit positive process IDs")
    manifest = load_manifest(args.manifest)
    socket = local_socket(args.docker_socket, 2)
    engine = None
    if args.opensearch_url:
        url = urlsplit(args.opensearch_url)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
        ):
            raise ValueError("OpenSearch must be a credential-free HTTP(S) origin")
        user, password = (
            os.environ.get("DIAGNOSTIC_OS_USERNAME"),
            os.environ.get("DIAGNOSTIC_OS_PASSWORD"),
        )
        engine = httpx.Client(
            base_url=args.opensearch_url,
            auth=(user, password) if user and password else None,
            verify=not args.opensearch_insecure,
            trust_env=False,
            timeout=args.probe_timeout,
        )
    try:
        with httpx.Client(
            base_url="http://docker",
            transport=httpx.HTTPTransport(uds=socket),
            timeout=args.probe_timeout,
        ) as docker:
            # Check every immutable identity before permitting even a psql probe.
            for identifier in manifest["containers"].values():
                response = docker.get(f"/containers/{identifier}/json")
                response.raise_for_status()
                owned_inspect(response.json(), identifier, manifest["run_id"])
            args.output.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as output:
                output.write(
                    json.dumps(
                        {
                            "kind": "resource_manifest",
                            **manifest,
                            "interval_seconds": args.interval,
                            "requested_seconds": args.seconds,
                            "probe_timeout_seconds": args.probe_timeout,
                            "note": "PG observer uses one short read-only connection per sample; CPU deltas use actual elapsed time",
                        }
                    )
                    + "\n"
                )
                summary = capture_window(
                    output,
                    manifest,
                    docker,
                    seconds=args.seconds,
                    interval=args.interval,
                    pg_database=args.pg_database,
                    pg_user=args.pg_user,
                    probe_timeout=args.probe_timeout,
                    pids=args.pid,
                    engine=engine,
                    docker_socket=socket,
                )
                output.write(json.dumps(summary) + "\n")
    finally:
        if engine is not None:
            engine.close()
    return 0 if summary["all_configured_probes_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
