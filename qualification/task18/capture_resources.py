"""Read-only Docker/PostgreSQL resource sampling during a local campaign."""

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return {
            "error": "Resource command exceeded its 15-second deadline",
            "timeout_seconds": 15,
        }
    if result.returncode:
        return {"error": result.stderr[:500], "exit": result.returncode}
    return result.stdout


def cgroup_sample(name):
    result = command(
        [
            "docker",
            "exec",
            name,
            "sh",
            "-c",
            "for f in cpu.stat memory.current memory.max memory.events; do "
            'printf \'\\nFILE:%s\\n\' "$f"; cat "/sys/fs/cgroup/$f" || exit; done',
        ]
    )
    if not isinstance(result, str):
        return result
    values = {}
    for part in result.split("\nFILE:")[1:]:
        field, _, value = part.partition("\n")
        values[field] = value
    if set(values) != {"cpu.stat", "memory.current", "memory.max", "memory.events"}:
        return {"error": "Incomplete cgroup sample", "fields": sorted(values)}
    return values


def sample(extra_names=()):
    listing = command(["docker", "ps", "--format", "{{.Names}}"])
    if not isinstance(listing, str):
        return {"containers": listing}
    names = [
        name
        for name in listing.splitlines()
        if name.startswith("search-platform-qualification-")
        or name.startswith("task18-")
        or name in ("search-platform-test-postgres-1", "search-platform-test-opensearch-1")
        or name in extra_names
    ]
    if not names:
        # Docker stats with no names selects every running container. A missing
        # campaign must not silently capture unrelated workloads instead.
        return {
            "at": datetime.now(timezone.utc).isoformat(),
            "containers": [],
            "fixed_limits": "",
            "api_cgroups": {},
            "resource_cgroups": {},
            "postgres": {"error": "No selected local campaign containers are running"},
        }
    rows = command(["docker", "stats", "--no-stream", "--format", "{{json .}}", *names])
    limits = command(
        [
            "docker",
            "inspect",
            "--format",
            "{{json .Name}} {{json .HostConfig.NanoCpus}} {{json .HostConfig.Memory}} {{json .State.OOMKilled}}",
            *names,
        ]
    )
    sql = """SELECT json_build_object(
      'database', (SELECT row_to_json(d) FROM (SELECT numbackends,xact_commit,xact_rollback,
      blks_read,blks_hit,tup_returned,tup_fetched,tup_inserted,tup_updated,tup_deleted,
      conflicts,temp_files,temp_bytes,deadlocks FROM pg_stat_database WHERE datname='search_test') d),
      'connections', (SELECT json_agg(d) FROM (SELECT usename,state,wait_event_type,wait_event,
      count(*) FROM pg_stat_activity WHERE datname='search_test' GROUP BY 1,2,3,4) d),
      'wal', (SELECT row_to_json(d) FROM (SELECT wal_records,wal_fpi,wal_bytes,wal_buffers_full
      FROM pg_stat_wal) d), 'current_wal_lsn',pg_current_wal_lsn());"""
    database = command(
        [
            "docker",
            "exec",
            "search-platform-test-postgres-1",
            "psql",
            "-U",
            "search_admin",
            "-d",
            "search_test",
            "-At",
            "-c",
            sql,
        ]
    )
    cgroups = {}
    resource_cgroups = {}
    for name in names:
        resource_cgroups[name] = cgroup_sample(name)
        if "qualification-api" in name or name in extra_names:
            # Preserve the existing API-only field for historical assessments.
            cgroups[name] = resource_cgroups[name]
    return {
        "at": datetime.now(timezone.utc).isoformat(),
        "containers": [json.loads(row) for row in rows.splitlines()]
        if isinstance(rows, str)
        else rows,
        "fixed_limits": limits,
        "api_cgroups": cgroups,
        "resource_cgroups": resource_cgroups,
        "postgres": json.loads(database) if isinstance(database, str) else database,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--duration", type=int, default=600)
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--include", action="append", default=[])
    args = parser.parse_args()
    started = time.monotonic()
    with args.output.open("w") as output:
        while time.monotonic() - started < args.duration:
            output.write(json.dumps(sample(args.include)) + "\n")
            output.flush()
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
