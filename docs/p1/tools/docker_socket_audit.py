"""Read-only Linux VM Docker socket inventory; emits JSON snapshots, never a pass gate.

Run in Docker Desktop's VM PID namespace with permission to inspect process FDs.
No Docker SDK/API request, payload, credential, cleanup, or service mutation is used.
"""

import argparse
import collections
import json
import os
import socket
import struct
import time
from pathlib import Path


def memory_fields(path, prefixes):
    return {
        line.split(":", 1)[0]: line.split(":", 1)[1].strip()
        for line in path.read_text().splitlines()
        if line.startswith(prefixes)
    }


def process_inventory():
    processes = {}
    owners = {}
    unreadable = 0
    for path in Path("/proc").glob("[0-9]*"):
        try:
            name = (path / "comm").read_text().strip()
            if name not in {"dockerd", "lifecycle-serve", "lifecycle-server"}:
                continue
            fds = list(os.scandir(path / "fd"))
            types = collections.Counter()
            for fd in fds:
                try:
                    target = os.readlink(fd.path)
                except FileNotFoundError:
                    continue
                except PermissionError:
                    unreadable += 1
                    continue
                if target.startswith("socket:["):
                    types["socket"] += 1
                    owners[int(target[8:-1])] = (int(path.name), name)
                elif target.startswith("pipe:["):
                    types["pipe"] += 1
                elif target.startswith("anon_inode:"):
                    types["anon_inode"] += 1
                else:
                    types["file"] += 1
            processes[path.name] = {
                "name": name,
                "fds": len(fds),
                "types": dict(types),
                "memory": memory_fields(path / "status", ("VmRSS:", "VmSwap:")),
            }
        except (FileNotFoundError, ProcessLookupError):
            continue
    if not processes:
        raise RuntimeError("No Docker VM processes found; use the VM host PID namespace")
    if unreadable:
        raise PermissionError(f"Cannot classify {unreadable} FDs; inspect with SYS_PTRACE")
    return processes, owners


def unix_socket_inventory():
    # Linux unix_diag_req: all states, NAME | PEER | RQLEN; SOCK_DIAG_BY_FAMILY.
    request = struct.pack(
        "=BBHIIIII", socket.AF_UNIX, 0, 0, 0xFFFFFFFF, 0, 1 | 4 | 16, 0xFFFFFFFF, 0xFFFFFFFF
    )
    rows = {}
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 4) as channel:
        channel.bind((0, 0))
        channel.settimeout(10)
        channel.send(struct.pack("=IHHII", 16 + len(request), 20, 0x301, 1, 0) + request)
        while True:
            data = channel.recv(1024 * 1024)
            offset = 0
            while offset + 16 <= len(data):
                size, kind, _, _, _ = struct.unpack_from("=IHHII", data, offset)
                if size < 16 or offset + size > len(data):
                    raise RuntimeError("Malformed netlink response")
                if kind == 3:
                    return rows
                if kind == 2:
                    raise RuntimeError("Kernel rejected UNIX socket diagnostic request")
                _, socktype, state, _, inode, _, _ = struct.unpack_from(
                    "=BBBBIII", data, offset + 16
                )
                row = {"type": socktype, "state": state}
                attr = offset + 32
                while attr + 4 <= offset + size:
                    length, attrtype = struct.unpack_from("=HH", data, attr)
                    if length < 4 or attr + length > offset + size:
                        raise RuntimeError("Malformed UNIX socket diagnostic attribute")
                    value = data[attr + 4 : attr + length]
                    if attrtype == 0:
                        row["name"] = value.rstrip(b"\0").decode(errors="replace")
                    elif attrtype == 2 and len(value) >= 4:
                        row["peer"] = struct.unpack_from("=I", value)[0]
                    elif attrtype == 4 and len(value) >= 8:
                        row["queue"] = struct.unpack_from("=II", value)
                    attr += (length + 3) & ~3
                rows[inode] = row
                offset += (size + 3) & ~3


def snapshot(phase):
    started = time.time()
    processes, owners = process_inventory()
    sockets = unix_socket_inventory()
    if not any(inode in sockets for inode in owners):
        raise RuntimeError("No VM socket matches; use the VM host network namespace")
    classes = collections.Counter()
    for inode, owner in owners.items():
        row = sockets.get(inode)
        if row is None:
            continue  # TCP and descriptors closed between the two non-atomic inventories.
        peer = sockets.get(row.get("peer"), {})
        peer_owner = owners.get(row.get("peer"))
        classes[
            (
                owner,
                row["type"],
                row["state"],
                row.get("name", ""),
                peer_owner,
                peer.get("name", ""),
                tuple(row.get("queue", ())),
            )
        ] += 1
    return {
        "time": started,
        "phase": phase,
        "sampling_seconds": time.time() - started,
        "processes": processes,
        "vm_memory": memory_fields(
            Path("/proc/meminfo"), ("MemAvailable:", "SwapFree:", "SwapTotal:")
        ),
        "unix_classes": [
            {
                "count": count,
                "owner": key[0],
                "socket_type": key[1],
                "state": key[2],
                "name": key[3],
                "peer_owner": key[4],
                "peer_name": key[5],
                "queues": key[6],
            }
            for key, count in classes.most_common()
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--interval", type=float, default=15)
    parser.add_argument("--phase", default="idle")
    args = parser.parse_args()
    if args.samples < 1 or args.interval < 5:
        parser.error("samples must be positive; interval must be at least five seconds")
    for number in range(args.samples):
        if number:
            time.sleep(args.interval)
        print(json.dumps(snapshot(args.phase)), flush=True)


if __name__ == "__main__":
    main()
