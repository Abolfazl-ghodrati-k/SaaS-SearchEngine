"""Read-only final preservation, catalog, RLS, schema and ownership audit."""

import gzip
import hashlib
import json
import subprocess
from pathlib import Path

from qualification.kafka.phase2_finish_campaign import inventory
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5"


def main():
    allowed = {
        "docs/architecture/kafka-search-migration/TASKS.md",
        "docs/architecture/kafka-search-migration/PROGRESS.md",
        "docs/architecture/kafka-search-migration/DECISIONS.md",
        "src/search_platform/search/indexed.py",
        "src/search_platform/infrastructure/database.py",
        "tests/test_phase2_migration.py",
        "compose.kafka-qualification.yaml",
    }
    inherited = json.loads((EVIDENCE / "inherited-manifest.json").read_text())
    frozen_start = json.loads(
        (EVIDENCE.parent / "phase-2/optimized-source-manifest.json").read_text()
    )
    assert all(inherited[p] == digest for p, digest in frozen_start.items())
    frozen_final = json.loads((EVIDENCE / "final-facet-snapshot-source-manifest.json").read_text())
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == digest
        for p, digest in frozen_final.items()
    )
    changes = [
        p
        for p, digest in inherited.items()
        if hashlib.sha256((ROOT / p).read_bytes()).hexdigest() != digest
    ]
    assert set(changes) <= allowed, changes
    for name in ("TASKS.md", "PROGRESS.md"):
        assert (
            (ROOT / "docs/architecture/kafka-search-migration" / name)
            .read_bytes()
            .startswith((EVIDENCE / ("starting-" + name)).read_bytes())
        )
    decisions = "docs/architecture/kafka-search-migration/DECISIONS.md"
    assert (
        hashlib.sha256((ROOT / decisions).read_bytes()[:5673]).hexdigest() == inherited[decisions]
    )
    retained = inventory()
    assert retained == json.loads((EVIDENCE / "retained-before-upgrade.json").read_text())
    sql = """SELECT json_build_object(
      'schema',(SELECT version_num FROM alembic_version),
      'sessions',(SELECT count(*) FROM platform.indexed_search_session),
      'leases',(SELECT count(*) FROM platform.search_request_lease),
      'open_transactions',(SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND backend_type='client backend' AND pid<>pg_backend_pid() AND xact_start IS NOT NULL),
      'forced_rls',(SELECT bool_and(relrowsecurity AND relforcerowsecurity) AND count(*)=10 FROM pg_class WHERE relnamespace='platform'::regnamespace AND relname IN ('source_registration','search_generation','generation_plan','source_search_policy','indexed_search_security','indexed_search_session','indexed_search_boundary','indexed_search_group','lexical_registry_revision','lexical_registry_compilation')),
      'cursor_helper_invoker',(SELECT NOT prosecdef AND provolatile='v' FROM pg_proc WHERE oid='platform.persist_indexed_cursor(text,integer,jsonb,jsonb,jsonb,integer)'::regprocedure),
      'app_no_update',NOT has_table_privilege('search_app','platform.indexed_search_session','UPDATE'),
      'worker_no_read',NOT has_table_privilege('search_worker','platform.indexed_search_session','SELECT'),
      'facet_bound',(SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname='indexed_facet_snapshot_bound'))"""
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
    bound = database.pop("facet_bound")
    assert "65536" in bound and "octet_length" in bound and "object" in bound
    assert database == {
        "schema": "0083",
        "sessions": 0,
        "leases": 0,
        "open_transactions": 0,
        "forced_rls": True,
        "cursor_helper_invoker": True,
        "app_no_update": True,
        "worker_no_read": True,
    }, database
    running = subprocess.check_output(
        ["docker", "ps", "--format", "{{.Names}}"], text=True
    ).splitlines()
    assert set(running) == {
        "search-pilot-20261009-pilot-" + s + "-1" for s in ("postgres", "opensearch", "kafka")
    }, running
    health = subprocess.check_output(
        ["docker", "inspect", "--format", "{{.Name}} {{.State.Health.Status}}", *running],
        text=True,
    ).splitlines()
    assert len(health) == 3 and all(row.endswith(" healthy") for row in health), health
    # Report only match locations, never secret values. Include compressed logs.
    private_env = Path.home() / ".cache/search-platform-pilot/20261009-pilot/pilot.env"
    secrets = []
    for line in private_env.read_text().splitlines():
        key, separator, value = line.partition("=")
        value = value.strip().strip("\"'")
        if separator and ("PASSWORD" in key or "SIGNING_KEY" in key) and len(value) >= 12:
            secrets.append((key, value.encode()))
    exposed = []
    for path in EVIDENCE.rglob("*"):
        if not path.is_file():
            continue
        payload = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
        exposed.extend(
            (str(path.relative_to(EVIDENCE)), key) for key, secret in secrets if secret in payload
        )
    assert not exposed, ("Private environment literals in new evidence", exposed)
    (EVIDENCE / "final-verification.json").write_text(
        json.dumps(
            {
                "passed": True,
                "starting_source_matches_optimized_phase2_image_manifest": True,
                "final_source_matches_tested_final_image_manifest": True,
                "private_environment_literals_absent_from_new_evidence": True,
                "permitted_changed_inherited_paths": changes,
                "all_other_inherited_paths_unchanged": True,
                "ledger_prefixes_preserved": True,
                "original_decisions_prefix_preserved_bytes": 5673,
                "retained_inventory_unchanged": True,
                "database": database,
                "facet_constraint": bound,
                "running": running,
                "container_health": health,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
