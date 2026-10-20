"""Final read-only identity, worktree-preservation and retained inventory audit."""

import hashlib
import json
import subprocess

from qualification.kafka.phase2_finish_campaign import EVIDENCE, inventory
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    inherited = json.loads((EVIDENCE / "inherited-manifest.json").read_text())
    changed = []
    for name, digest in inherited.items():
        path = ROOT / name
        if path.name in ("TASKS.md", "PROGRESS.md"):
            assert path.read_bytes().startswith(
                (EVIDENCE / ("inherited-" + path.name)).read_bytes()
            )
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            changed.append(name)
    assert not changed, changed
    manifest = json.loads((EVIDENCE / "optimized-source-manifest.json").read_text())
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == d for p, d in manifest.items()
    )
    before = json.loads((EVIDENCE / "retained-before-upgrade.json").read_text())
    final = inventory()
    assert before == final, "Retained canonical/work/config inventory changed"
    names = subprocess.check_output(
        ["docker", "ps", "--format", "{{.Names}}"], text=True
    ).splitlines()
    expected = {
        "search-pilot-20261009-pilot-" + s + "-1" for s in ("postgres", "opensearch", "kafka")
    }
    assert set(names) == expected, names
    services = []
    for name in names:
        d = json.loads(subprocess.check_output(["docker", "inspect", name], text=True))[0]
        services.append(
            {
                "name": name,
                "image": d["Image"],
                "status": d["State"]["Status"],
                "health": d["State"]["Health"]["Status"],
                "cpus": d["HostConfig"]["NanoCpus"] / 1e9,
                "memory": d["HostConfig"]["Memory"],
            }
        )
    baseline = json.loads((EVIDENCE / "baseline-u1/result.json").read_text())
    original = {row["service"]: row for row in baseline["before"]}
    for service in services:
        kind = service["name"].removeprefix("search-pilot-20261009-pilot-").removesuffix("-1")
        assert service["health"] == "healthy" and service["status"] == "running"
        assert all(
            service[field] == original[kind][field] for field in ("image", "cpus", "memory")
        ), service
    sql = """SELECT json_build_object(
      'schema',(SELECT version_num FROM alembic_version),
      'server_version',current_setting('server_version'),
      'indexed_sessions',(SELECT count(*) FROM platform.indexed_search_session),
      'request_leases',(SELECT count(*) FROM platform.search_request_lease),
      'other_open_transactions',(SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND xact_start IS NOT NULL),
      'forced_rls',(SELECT bool_and(relrowsecurity AND relforcerowsecurity) AND count(*)=10 FROM pg_class WHERE relnamespace='platform'::regnamespace AND relname IN ('source_registration','search_generation','generation_plan','source_search_policy','indexed_search_security','indexed_search_session','indexed_search_boundary','indexed_search_group','lexical_registry_revision','lexical_registry_compilation')),
      'cursor_helper_invoker',(SELECT NOT prosecdef AND provolatile='v' FROM pg_proc WHERE oid='platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure))"""
    database = json.loads(
        subprocess.check_output(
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
            ],
            cwd=ROOT,
            text=True,
        )
    )
    server_version = database.pop("server_version")
    assert server_version.startswith("17.9"), server_version
    assert database == {
        "schema": "0082",
        "indexed_sessions": 0,
        "request_leases": 0,
        "other_open_transactions": 0,
        "forced_rls": True,
        "cursor_helper_invoker": True,
    }, database
    result = {
        "source_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "optimized_image": (EVIDENCE / "optimized-image.txt").read_text().strip(),
        "manifest_entries": len(manifest),
        "inherited_files_preserved": True,
        "ledger_progress_prefixes_preserved": True,
        "inventory": final,
        "services": services,
        "database": {**database, "server_version": server_version},
    }
    (EVIDENCE / "final-verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
