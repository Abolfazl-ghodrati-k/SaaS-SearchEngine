"""Read exact-owned PostgreSQL and container counters between load windows."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

from scripts.capture_diagnostic_resources import POSTGRES_SQL


def container_cpu(container: str, owner: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", container) or not re.fullmatch(
        r"[A-Za-z0-9_-]{4,64}", owner
    ):
        raise ValueError("invalid exact Docker ownership fence")
    selector = '{{.Id}} {{index .Config.Labels "codex.phase2"}} {{.State.Running}}'
    try:
        identified = subprocess.check_output(
            ["docker", "inspect", "--format", selector, container],
            timeout=5,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if identified != f"{container} {owner} true":
            raise ValueError("PostgreSQL Docker ownership fence failed")
        raw = subprocess.check_output(
            ["docker", "exec", container, "cat", "/sys/fs/cgroup/cpu.stat"],
            timeout=5,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.SubprocessError:
        raise ValueError("owned PostgreSQL CPU counters unavailable") from None
    cpu = {key: int(raw_value) for key, raw_value in (line.split() for line in raw.splitlines())}
    return {"timestamp_monotonic": time.perf_counter(), "cpu": cpu}


def process_fields(pid: int) -> list[str]:
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()


def process_tree_cpu(pid: int) -> dict:
    parent = Path(f"/proc/{pid}")
    descendants = parent / "task" / str(pid) / "children"
    hz = os.sysconf("SC_CLK_TCK")
    for _ in range(5):
        before = process_fields(pid)
        child_ids = descendants.read_text().split()
        try:
            children = [process_fields(int(child)) for child in child_ids]
        except FileNotFoundError:
            continue
        after = process_fields(pid)
        if (
            before[19] == after[19]
            and before[13:15] == after[13:15]
            and descendants.read_text().split() == child_ids
            and all(int(child[1]) == pid for child in children)
        ):
            # PostgreSQL forks direct children and reaps exited workers. Include
            # lifetime totals for reaped children and contemporary live backends.
            total = sum(int(after[i]) for i in (11, 12, 13, 14))
            total += sum(int(child[i]) for child in children for i in (11, 12, 13, 14))
            return {
                "timestamp_monotonic": time.perf_counter(),
                "process": {
                    "pid": pid,
                    "start_ticks": int(after[19]),
                    "total_cpu_seconds": total / hz,
                    "live_children": len(children),
                },
            }
    raise ValueError("native PostgreSQL process tree changed during the sample")


def database_sample(pid: int | None = None) -> dict:
    url = make_url(os.environ["TEST_ADMIN_URL"])
    database = os.environ["P2_OWNED_DB"]
    if url.host != "127.0.0.1" or not url.port or url.database != database:
        raise ValueError("SQL observer must use exact-owned PostgreSQL loopback database")
    native = {}
    try:
        with psycopg.connect(
            host=url.host,
            port=url.port,
            dbname=database,
            user=url.username,
            password=url.password,
            connect_timeout=3,
            options="-c default_transaction_read_only=on -c statement_timeout=1000",
        ) as conn:
            if pid is not None:
                if Path(f"/proc/{pid}/comm").read_text().strip() != "postgres":
                    raise ValueError("native PostgreSQL parent PID is not postgres")
                if int(process_fields(conn.info.backend_pid)[1]) != pid:
                    raise ValueError(
                        "owned PostgreSQL connection does not belong to the native PID"
                    )
                native = process_tree_cpu(pid)
            fetched = conn.execute(POSTGRES_SQL).fetchone()
    except psycopg.Error:
        raise ValueError("owned PostgreSQL database counters unavailable") from None
    row = fetched[0]
    if isinstance(row, str):
        row = json.loads(row)
    if row["database"] != database or row["read_only"] != "on":
        raise ValueError("SQL observation was not read-only and in the selected database")
    return native | {"database": row["database_stats"]}


def sample(container: str, owner: str) -> dict:
    return container_cpu(container, owner) | database_sample()


def native_sample(pid: int) -> dict:
    return database_sample(pid)


def container_delta(before: dict, after: dict) -> dict:
    seconds = after["timestamp_monotonic"] - before["timestamp_monotonic"]
    cpu = {
        key: after["cpu"][key] - before["cpu"][key]
        for key in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec")
    }
    if seconds <= 0 or min(cpu.values()) < 0:
        raise ValueError("owned container CPU counters reset")
    return {
        "cpu_mean_cores": cpu["usage_usec"] / (seconds * 1e6),
        "elapsed_seconds": seconds,
        "cpu": cpu,
    }


def delta(before: dict, after: dict) -> dict:
    if "process" in before:
        first, last = before["process"], after["process"]
        identity = ("pid", "start_ticks")
        consumed = last["total_cpu_seconds"] - first["total_cpu_seconds"]
        seconds = after["timestamp_monotonic"] - before["timestamp_monotonic"]
        if any(first[key] != last[key] for key in identity) or consumed < 0 or seconds <= 0:
            raise ValueError("native PostgreSQL process identity or CPU counters changed")
        resources = {
            "cpu_mean_cores": consumed / seconds,
            "elapsed_seconds": seconds,
            "cpu_seconds": consumed,
            "process_tree": True,
            "children_before": first["live_children"],
            "children_after": last["live_children"],
        }
    else:
        resources = container_delta(before, after)
    counters = {
        key: after["database"][key] - before["database"][key]
        for key in (
            "xact_commit",
            "xact_rollback",
            "blks_read",
            "blks_hit",
            "temp_files",
            "temp_bytes",
            "deadlocks",
        )
    }
    if min(counters.values()) < 0:
        raise ValueError("PostgreSQL resource counters reset during the window")
    return resources | {
        "database": counters,
        "numbackends_before": before["database"]["numbackends"],
        "numbackends_after": after["database"]["numbackends"],
        "statement_counts_included": False,
    }
