"""Read-only final identity, preservation, no-leak and catalog inventory checks."""

import hashlib
import json
import subprocess

from qualification.kafka.phase2_finish_campaign import inventory
from qualification.kafka.phase3_analyze import EVIDENCE
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    inherited = json.loads((EVIDENCE / "inherited-manifest.json").read_text())
    allowed = {
        "docs/architecture/kafka-search-migration/TASKS.md",
        "docs/architecture/kafka-search-migration/PROGRESS.md",
        "compose.kafka-qualification.yaml",
    }
    changed = [
        p
        for p, digest in inherited.items()
        if p not in allowed and hashlib.sha256((ROOT / p).read_bytes()).hexdigest() != digest
    ]
    assert not changed, changed
    for name in ("TASKS.md", "PROGRESS.md"):
        assert (
            (ROOT / "docs/architecture/kafka-search-migration" / name)
            .read_bytes()
            .startswith((EVIDENCE / ("inherited-" + name)).read_bytes())
        )
    manifest = json.loads((EVIDENCE.parent / "phase-2/optimized-source-manifest.json").read_text())
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == digest
        for p, digest in manifest.items()
    )
    retained = inventory()
    assert retained == json.loads(
        (EVIDENCE.parent / "phase-2/retained-after-upgrade.json").read_text()
    )
    sql = """SELECT json_build_object(
        'schema',(SELECT version_num FROM alembic_version),
        'server_version',current_setting('server_version'),
        'sessions',(SELECT count(*) FROM platform.indexed_search_session),
        'leases',(SELECT count(*) FROM platform.search_request_lease),
        'open_transactions',(SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND xact_start IS NOT NULL),
        'forced_rls',(SELECT bool_and(relrowsecurity AND relforcerowsecurity) AND count(*)=10 FROM pg_class WHERE relnamespace='platform'::regnamespace AND relname IN ('source_registration','search_generation','generation_plan','source_search_policy','indexed_search_security','indexed_search_session','indexed_search_boundary','indexed_search_group','lexical_registry_revision','lexical_registry_compilation')),
        'cursor_helper_invoker',(SELECT NOT prosecdef AND provolatile='v' FROM pg_proc WHERE oid='platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure))"""
    db = json.loads(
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
    version = db.pop("server_version")
    assert version.startswith("17.9"), version
    assert db == {
        "schema": "0082",
        "sessions": 0,
        "leases": 0,
        "open_transactions": 0,
        "forced_rls": True,
        "cursor_helper_invoker": True,
    }, db
    coverage = {}
    for count, prior_name in (
        (500, "convergence-s1-oct18.json"),
        (5000, "convergence-s2-oct18.json"),
        (50000, "convergence-s3-oct18-restart1.json"),
    ):
        filename = f"coverage-n{count}" + ("-diagnostic" if count == 50000 else "") + ".json"
        current = json.loads((EVIDENCE / filename).read_text())
        prior = json.loads((EVIDENCE.parent / "T13" / prior_name).read_text())
        old_tenants = {t["tenant"]: t for t in prior["tenants"]}
        assert len(current["tenants"]) == 3
        assert current.get("identity_coverage_passed", current["passed"])
        if count != 50000:
            assert current["passed"]
        for tenant in current["tenants"]:
            assert tenant["boundary_before"] == old_tenants[tenant["tenant"]]["boundary_after"]
            assert tenant["boundary_before"] == tenant["boundary_after"]
            assert tenant["canonical_active"] == count
            if count != 50000:
                assert tenant["eligible"] == count
            else:
                assert tenant["eligible"] == 0 and not tenant["eligible_coverage_passed"]
        coverage[str(count)] = {
            "fresh_complete_engine_scan": True,
            "eligible_offer_per_tenant": 0 if count == 50000 else count,
            "catalog_qualification_eligible": current["passed"],
            "all_prior_independent_assembly_boundaries_unchanged": True,
            "prior_evidence": prior_name,
        }
    names = subprocess.check_output(
        ["docker", "ps", "--format", "{{.Names}}"], text=True
    ).splitlines()
    assert set(names) == {
        "search-pilot-20261009-pilot-" + s + "-1" for s in ("postgres", "opensearch", "kafka")
    }, names
    services = []
    original = {
        r["service"]: r
        for r in json.loads((EVIDENCE / "reference-u15/result.json").read_text())["before"]
    }
    workload_checks = []
    for path in sorted(EVIDENCE.glob("*/result.json")):
        run = json.loads(path.read_text())
        if "pools" not in run:
            continue
        if run["status"] == "measured":
            assert run["frozen_source_manifest_verified"]
            assert {r["service"]: r for r in run["before"]} == original
            assert run["database"].startswith("0082\n64\n128MB\n8MB\n")
            assert run["api_limits"]["memory"] == 805306368
            assert run["api_limits"]["cpus"] in (1.5, 2.0)
            assert run["driver_cpus"] == 0.5
            assert run["api_health"] == "healthy" and run["container_restart_count"] == 0
            workload_checks.append(path.parent.name)
    for name in names:
        d = json.loads(subprocess.check_output(["docker", "inspect", name], text=True))[0]
        service = name.removeprefix("search-pilot-20261009-pilot-").removesuffix("-1")
        row = {
            "service": service,
            "image": d["Image"],
            "cpus": d["HostConfig"]["NanoCpus"] / 1e9,
            "memory": d["HostConfig"]["Memory"],
        }
        assert row == original[service] and d["State"]["Health"]["Status"] == "healthy"
        services.append(row)
    result = {
        "passed": True,
        "verified_workloads": workload_checks,
        "inherited_files_preserved": True,
        "ledger_prefixes_preserved": True,
        "frozen_source_paths": len(manifest),
        "source_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "inventory": retained,
        "catalog_coverage": coverage,
        "database": {**db, "server_version": version},
        "services": services,
    }
    (EVIDENCE / "final-verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
