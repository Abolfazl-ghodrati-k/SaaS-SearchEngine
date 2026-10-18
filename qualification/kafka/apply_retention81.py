"""Apply the explicitly authorized qualified metadata upgrade with inventory fences."""

import json
import subprocess
from datetime import datetime, timezone

from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT


def main():
    gate_dir = ROOT / "docs/architecture/kafka-search-migration/evidence/T03/image81"
    gate = json.loads((gate_dir / "result.json").read_text())
    assert gate["status"] == "image_0081_qualified_retained_approval_required"
    out = ROOT / "docs/architecture/kafka-search-migration/evidence/T03/retained81"
    out.mkdir(parents=True, exist_ok=False)
    report = {
        "status": "checking",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "image_id": gate["image_id"],
        "authorization": "User explicitly answered Approve the pilot schema upgrade to the retained schema0080-to-0081 migration question",
        "normal_cutover": False,
        "run_retention_collection": False,
    }

    def save():
        (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")

    def run(command, name, timeout=1200):
        with (out / name).open("x") as log:
            subprocess.run(
                command, cwd=ROOT, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=timeout
            )

    save()
    try:
        image = subprocess.check_output(
            ["docker", "image", "inspect", "search-platform-dev:local", "--format", "{{.Id}}"],
            text=True,
        ).strip()
        if image != gate["image_id"]:
            raise ValueError("Qualified image changed")
        running = subprocess.check_output(
            ["docker", "ps", "--format", "{{.Names}}"], text=True
        ).splitlines()
        allowed = {
            "search-pilot-20261009-pilot-" + n + "-1" for n in ("postgres", "opensearch", "kafka")
        }
        if any(n.startswith("search-pilot-20261009-pilot-") and n not in allowed for n in running):
            raise ValueError("Retained writers or another driver are active")
        query = """SELECT jsonb_build_object('schema',(SELECT version_num FROM alembic_version),
          'canonical',(SELECT jsonb_agg(row_to_json(x) ORDER BY tenant_id) FROM
          (SELECT tenant_id,count(*) FILTER(WHERE lifecycle='active') AS active,
          count(*) FILTER(WHERE lifecycle='tombstoned') AS tombstoned,sum(head_revision) AS head_sum
          FROM platform.canonical_item WHERE tenant_id LIKE 'pilot-20261009-pilot-%' GROUP BY tenant_id) x),
          'outbox_rows',(SELECT count(*) FROM platform.outbox),
          'fanout_rows',(SELECT count(*) FROM platform.catalog_fanout),
          'index_work_rows',(SELECT count(*) FROM platform.index_work),
          'transport_rows',(SELECT count(*) FROM platform.kafka_event))"""
        inspect = PILOT + [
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
            query,
        ]
        run(inspect, "before.json")
        before = json.loads((out / "before.json").read_text())
        expected = json.loads((gate_dir / "retained-before.json").read_text())
        if before != expected:
            raise ValueError("Retained inventory changed since qualification")
        override = ROOT / "qualification/kafka/.runtime/qualified-migration81.yaml"
        override.write_text("services:\n  migrate:\n    image: " + image + "\n")
        report["status"] = "migrating_metadata"
        save()
        run(PILOT + ["-f", str(override), "run", "--rm", "--no-deps", "migrate"], "migration.log")
        run(inspect, "after.json")
        after = json.loads((out / "after.json").read_text())
        if after["schema"] != "0081" or {k: v for k, v in after.items() if k != "schema"} != {
            k: v for k, v in before.items() if k != "schema"
        }:
            raise ValueError("Post-migration inventory fence failed")
        report.update(
            status="passed",
            retained_schema="0081",
            canonical_counts_revisions_and_work_counts_unchanged=True,
        )
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__, reason=str(exc))
        raise
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save()


if __name__ == "__main__":
    main()
