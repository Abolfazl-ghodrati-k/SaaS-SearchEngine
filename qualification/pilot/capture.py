"""Host-side Docker sampling without exposing environment or credentials."""

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def capture(project):
    values = {"at": datetime.now(timezone.utc).isoformat()}
    values["workstation"] = {
        "cpu_counters": Path("/proc/stat").read_text().splitlines()[0],
        "loadavg": Path("/proc/loadavg").read_text().strip(),
        "cpu_mhz": [
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("cpu MHz")
        ],
        "memory_kib": {
            line.split(":", 1)[0]: int(line.split()[1])
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.split(":", 1)[0]
            in (
                "MemTotal",
                "MemAvailable",
                "MemFree",
                "SwapTotal",
                "SwapFree",
                "Shmem",
                "Dirty",
                "Writeback",
            )
        },
        "vm_counters": {
            line.split()[0]: int(line.split()[1])
            for line in Path("/proc/vmstat").read_text().splitlines()
            if line.split()[0] in ("pswpin", "pswpout", "pgmajfault", "pgpgin", "pgpgout")
        },
        "pressure": {
            kind: Path("/proc/pressure", kind).read_text().strip()
            for kind in ("cpu", "memory", "io")
        },
    }
    ids = subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + project],
        text=True,
    ).split()
    if ids:
        stats = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids],
            text=True,
            capture_output=True,
            check=False,
        )
        values["stats"] = [json.loads(line) for line in stats.stdout.splitlines()]
        if stats.returncode:
            # A run --rm container may disappear after the inventory. Retain
            # missing/partial evidence rather than stopping all later samples.
            values.setdefault("collection_errors", []).append(
                {
                    "operation": "docker stats",
                    "exit_code": stats.returncode,
                    "detail": stats.stderr[:300],
                }
            )
        inspection = subprocess.run(
            ["docker", "inspect", *ids], text=True, capture_output=True, check=False
        )
        inspected = json.loads(inspection.stdout) if inspection.stdout.strip() else []
        if inspection.returncode:
            values.setdefault("collection_errors", []).append(
                {
                    "operation": "docker inspect",
                    "exit_code": inspection.returncode,
                    "detail": inspection.stderr[:300],
                }
            )
        values["containers"] = [
            {
                "name": d["Name"],
                "restart_count": d["RestartCount"],
                "state": {
                    key: d["State"].get(key)
                    for key in (
                        "Status",
                        "Paused",
                        "OOMKilled",
                        "ExitCode",
                        "StartedAt",
                        "FinishedAt",
                    )
                },
                "nano_cpus": d["HostConfig"]["NanoCpus"],
                "memory_limit": d["HostConfig"]["Memory"],
                "pids_limit": d["HostConfig"].get("PidsLimit"),
            }
            for d in inspected
        ]
        values["cgroups"] = {}
        for container in inspected:
            if not container["State"]["Running"] or container["State"].get("Paused"):
                values["cgroups"][container["Name"]] = "unavailable: stopped or paused"
                continue
            try:
                raw = subprocess.check_output(
                    [
                        "docker",
                        "exec",
                        container["Id"],
                        "sh",
                        "-c",
                        "cat /sys/fs/cgroup/cpu.stat /sys/fs/cgroup/memory.events",
                    ],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                values["cgroups"][container["Name"]] = {
                    line.split()[0]: int(line.split()[1])
                    for line in raw.splitlines()
                    if len(line.split()) == 2
                }
            except (subprocess.SubprocessError, ValueError):
                values["cgroups"][container["Name"]] = "unavailable"
    values["host"] = json.loads(
        subprocess.check_output(
            [
                "docker",
                "info",
                "--format",
                '{"cpus":{{.NCPU}},"memory":{{.MemTotal}},"server":"{{.ServerVersion}}"}',
            ],
            text=True,
        )
    )
    values["host_swap"] = (
        "unavailable: Docker VM swap is not the workstation swap; node swap collected separately"
    )
    postgres = (
        next(
            (
                d
                for d in inspected
                if d["Name"].endswith("-postgres-1")
                and d["State"]["Running"]
                and not d["State"].get("Paused")
            ),
            None,
        )
        if ids
        else None
    )
    if postgres:
        try:
            values["vm_cpu_counters"] = subprocess.check_output(
                ["docker", "exec", postgres["Id"], "head", "-1", "/proc/stat"],
                text=True,
                timeout=5,
            ).strip()
            values["host_swap"] = subprocess.check_output(
                ["docker", "exec", postgres["Id"], "cat", "/proc/swaps"], text=True, timeout=5
            )
        except subprocess.SubprocessError:
            pass
    return values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=0)
    args = parser.parse_args()
    until = time.monotonic() + args.seconds
    with args.output.open("w") as output:
        while True:
            output.write(json.dumps(capture(args.project)) + "\n")
            output.flush()
            if time.monotonic() >= until:
                break
            time.sleep(3)


if __name__ == "__main__":
    main()
