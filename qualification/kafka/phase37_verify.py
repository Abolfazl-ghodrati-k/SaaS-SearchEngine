"""Final preservation, privacy and configuration audit; no retained-data writes."""

import gzip
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"
START = "7e67e9665092c2a74fa2f1b23cb7a82df23a2bbb"


def capture(command):
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def main():
    before = json.loads((OUT / "before-postgres.json").read_text())
    after = json.loads((OUT / "final-postgres.json").read_text())
    keys = [
        "catalog",
        "outbox",
        "fanout",
        "index_work",
        "transport",
        "compilations",
        "revisions",
        "generations",
    ]
    assert all(before[k] == after[k] for k in keys)
    settings = [
        "fsync",
        "synchronous_commit",
        "full_page_writes",
        "wal_sync_method",
        "max_connections",
        "track_wal_io_timing",
        "track_io_timing",
    ]
    assert all(before["settings"][k] == after["settings"][k] for k in settings)
    assert after["schema"] == "0083" and after["sessions"] == after["leases"] == 0
    assert len(after["forced_rls"]) == 10 and all(
        r["rls"] and r["forced"] for r in after["forced_rls"]
    )
    assert not [
        r
        for r in after["activity"] or []
        if r["backend_type"] == "client backend" and r["xact_start"]
    ]
    allowed = {"docs/architecture/kafka-search-migration/" + n for n in ("TASKS.md", "PROGRESS.md")}
    changed = capture(["git", "diff", "--diff-filter=MDR", "--name-only", START]).splitlines()
    assert set(changed) <= allowed, changed
    for name in allowed:
        original = subprocess.check_output(["git", "show", START + ":" + name], cwd=ROOT)
        assert (ROOT / name).read_bytes().startswith(original)
    manifest = json.loads((OUT / "source-manifest.json").read_text())
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == h for p, h in manifest.items()
    )
    inputs = [
        "Dockerfile",
        ".dockerignore",
        "pyproject.toml",
        "uv.lock",
        "alembic.ini",
        "compose.yaml",
        "compose.kafka.yaml",
        "compose.kafka-workers.yaml",
        "compose.kafka-qualification.yaml",
    ]
    inputs += [
        str(p.relative_to(ROOT))
        for p in sorted((ROOT / "infrastructure").rglob("*"))
        if p.is_file()
    ]
    runtime_manifest = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in inputs}
    assert all(
        hashlib.sha256(
            subprocess.check_output(["git", "show", START + ":" + p], cwd=ROOT)
        ).hexdigest()
        == h
        for p, h in runtime_manifest.items()
    )
    (OUT / "build-runtime-inputs.json").write_text(json.dumps(runtime_manifest, indent=2) + "\n")
    services = []
    running = capture(["docker", "ps", "--format", "{{.Names}}"]).splitlines()
    assert set(running) == {
        "search-pilot-20261009-pilot-" + s + "-1" for s in ("postgres", "opensearch", "kafka")
    }
    prior = {
        c["name"]: c for c in json.loads((OUT / "storage-topology.json").read_text())["containers"]
    }
    for name in running:
        d = json.loads(capture(["docker", "inspect", name]))[0]
        p = prior[d["Name"]]
        assert d["State"]["Health"]["Status"] == "healthy"
        assert (
            d["Image"] == p["image"]
            and d["HostConfig"]["NanoCpus"] == p["cpus"]
            and d["HostConfig"]["Memory"] == p["memory"]
        )
        env = dict(v.split("=", 1) for v in d["Config"]["Env"])
        keep = {
            "OPENSEARCH_JAVA_OPTS",
            "KAFKA_HEAP_OPTS",
            "KAFKA_PROCESS_ROLES",
            "KAFKA_NODE_ID",
            "KAFKA_NUM_PARTITIONS",
            "KAFKA_MIN_INSYNC_REPLICAS",
            "KAFKA_DEFAULT_REPLICATION_FACTOR",
            "KAFKA_LOG_RETENTION_HOURS",
            "KAFKA_LOG_RETENTION_BYTES",
            "KAFKA_AUTO_CREATE_TOPICS_ENABLE",
        }
        services.append(
            {
                "name": name,
                "image": d["Image"],
                "cpus": p["cpus"] / 1e9,
                "memory": p["memory"],
                "command": d["Config"]["Cmd"],
                "safe_environment": {k: v for k, v in env.items() if k in keep},
                "healthy": True,
            }
        )
    workloads = []
    for path in sorted(OUT.glob("*/result.json")):
        run = json.loads(path.read_text())
        assert run["status"] == "measured" and run["summary"]["success_fraction"] == 1
        assert (
            run["image"]
            == "sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e"
        )
        assert run["frozen_source_manifest_verified"] and run["host_matches_image_manifest"]
        assert run["pools"] == [3, 3] and run["api_limits"] == {"cpus": 1.5, "memory": 805306368}
        assert (
            run["driver_cpus"] == 0.5
            and run["api_health"] == "healthy"
            and run["container_restart_count"] == 0
        )
        assert run["api_stop_exit"] == 0 and run["database"].startswith("0083\n64\n")
        if path.parent.name.startswith("native-"):
            assert run["production_entrypoint"] and not run["aggregate_diagnostics"]
            assert len(run["production_server_pids"]) == 2
        workloads.append(path.parent.name)
    assert len(workloads) == 5
    private = Path.home() / ".cache/search-platform-pilot/20261009-pilot/pilot.env"
    secrets = []
    for line in private.read_text().splitlines():
        key, sep, value = line.partition("=")
        value = value.strip().strip("\"'")
        if (
            sep
            and any(k in key for k in ("PASSWORD", "SIGNING_KEY", "TOKEN", "SECRET"))
            and len(value) >= 12
        ):
            secrets.append(value.encode())
    findings = []
    paths = (
        list(OUT.rglob("*"))
        + list((ROOT / "qualification/kafka").glob("phase37_*.py"))
        + [
            ROOT
            / "docs/architecture/kafka-search-migration/performance/PHASE-3.7-FINAL-QUALIFICATION.md",
            ROOT / "docs/architecture/kafka-search-migration/DATABASE-PER-TENANT-HANDOFF.md",
        ]
    )
    for path in paths:
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if path.suffix == ".gz":
            raw = gzip.decompress(raw)
        if (
            any(s in raw for s in secrets)
            or re.search(rb"eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}", raw)
            or b"-----BEGIN " + b"PRIVATE KEY-----" in raw
        ):
            findings.append(str(path.relative_to(ROOT)))
    assert not findings, findings
    report = {
        "passed": True,
        "verified_workloads": workloads,
        "qualification_helper_hashes": {
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "qualification/kafka").glob("phase37_*.py"))
        },
        "starting_commit": START,
        "source_manifest_paths": len(manifest),
        "unchanged_build_runtime_inputs": runtime_manifest,
        "preserved_inventory_keys": keys,
        "protected_settings_unchanged": settings,
        "schema": after["schema"],
        "sessions": 0,
        "leases": 0,
        "forced_rls_tables": 10,
        "other_open_client_transactions": 0,
        "services": services,
        "private_literals_checked": len(secrets),
        "private_value_scan_findings": findings,
        "historical_full_suite_reused": {
            "passed": 1337,
            "skipped": 3,
            "warnings": 16,
            "exit": 0,
            "fresh": False,
        },
        "no_production_or_shared_test_change": True,
        "ledger_prefixes_preserved": True,
        "scope": "Scans known private literals/JWT/private-key patterns, not a proof against all unknown secrets.",
    }
    (OUT / "final-verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print("PASS final preservation/privacy/configuration audit")


if __name__ == "__main__":
    main()
