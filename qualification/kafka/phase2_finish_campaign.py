"""Fixed one-process/pool5 Phase 2 source and observability comparisons.

Run only after regression. Stops owned test dependencies, qualifies metadata-only
0082 on the retained local pilot, verifies unchanged canonical/work inventory,
then interleaves immutable images. No writers or Phase3 configuration search.
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone

from qualification.kafka.phase1_campaign import IMAGE
from qualification.kafka.qualify_deferred_after_bootstrap import PILOT, ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-2"


def inventory():
    sql = """SELECT json_build_object(
      'catalog',(SELECT json_agg(x ORDER BY tenant_id) FROM
        (SELECT tenant_id,count(*) AS rows,sum(head_revision) AS head_sum
         FROM platform.canonical_item GROUP BY tenant_id) x),
      'outbox',(SELECT count(*) FROM platform.outbox),
      'fanout',(SELECT count(*) FROM platform.catalog_fanout),
      'index_work',(SELECT count(*) FROM platform.index_work),
      'transport',(SELECT count(*) FROM platform.kafka_event),
      'compilations',(SELECT count(*) FROM platform.lexical_registry_compilation),
      'revisions',(SELECT count(*) FROM platform.lexical_registry_revision))"""
    return json.loads(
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


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--run")
    args = parser.parse_args()
    full = json.loads((EVIDENCE / "full-suite-result.json").read_text())
    assert full.get("exit") == 0, "Full regression must pass first"
    optimized = (EVIDENCE / "optimized-image.txt").read_text().strip()
    if not args.run:
        test = [
            "docker",
            "compose",
            "--project-name",
            "search-phase2-regression",
            "--env-file",
            ".env.example",
            "-f",
            "compose.yaml",
            "-f",
            "qualification/kafka/.runtime/phase2/regression.yaml",
            "--profile",
            "test",
        ]
        with (EVIDENCE / "test-dependencies-stop.log").open("x") as f:
            subprocess.run(
                test + ["down", "--volumes", "--remove-orphans"],
                cwd=ROOT,
                check=True,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
        before = inventory()
        (EVIDENCE / "retained-before-upgrade.json").write_text(json.dumps(before, indent=2) + "\n")
        override = ROOT / "qualification/kafka/.runtime/phase2/upgrade.yaml"
        override.write_text(json.dumps({"services": {"migrate": {"image": optimized}}}))
        cmd = PILOT + ["-f", str(override), "run", "--rm", "--no-deps", "migrate"]
        with (EVIDENCE / "retained-upgrade82.log").open("x") as f:
            subprocess.run(cmd, cwd=ROOT, check=True, stdout=f, stderr=subprocess.STDOUT)
        after = inventory()
        (EVIDENCE / "retained-after-upgrade.json").write_text(json.dumps(after, indent=2) + "\n")
        assert before == after, "Metadata migration changed canonical/work/config inventory"
    runs = [
        ("optimized-u1", optimized, 1, 30, False, True, True),
        ("baseline2-u1", IMAGE, 1, 30, False, True, True),
        ("optimized-u5", optimized, 5, 30, False, True, True),
        ("baseline2-u5", IMAGE, 5, 30, False, True, True),
        ("optimized-u15", optimized, 15, 60, False, True, True),
        ("baseline2-u15", IMAGE, 15, 60, False, True, True),
        ("optimized-u15-r2", optimized, 15, 60, False, True, True),
        ("baseline2-u15-r2", IMAGE, 15, 60, False, True, True),
        ("optimized-capture-off-u15", optimized, 15, 60, False, True, False),
        ("optimized-capture-on-u15", optimized, 15, 60, True, True, False),
        ("optimized-capture-off-u15-r2", optimized, 15, 60, False, True, False),
        ("optimized-capture-on-u15-r2", optimized, 15, 60, True, True, False),
        ("baseline-full-u15", IMAGE, 15, 30, False, False, True),
        ("optimized-full-u15", optimized, 15, 30, False, False, True),
    ]
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "runs": [],
        "config": "one process/pool5; no Phase3 tuning",
        "schema_readiness_note": "Historical image0081 is allowed to pass readiness on additive0082 via qualification shim only; no search code patched",
    }
    path = EVIDENCE / "final-campaign.json"
    if args.run:
        report = json.loads(path.read_text())
        assert args.run in {run[0] for run in runs}, "Unknown planned run"
        assert args.run not in {run["label"] for run in report["runs"]}, "Preserve previous run"
        runs = [run for run in runs if run[0] == args.run]
    elif args.prepare_only:
        report["planned_runs"] = [run[0] for run in runs]
        path.write_text(json.dumps(report, indent=2) + "\n")
        return
    for label, image, users, seconds, slow, light, aggregate in runs:
        manifest = (
            "optimized-source-manifest.json"
            if image == optimized
            else "../T03/image81/source-manifest.json"
        )
        # Resolve the historical manifest without rewriting it.
        source = (
            EVIDENCE / manifest
            if image == optimized
            else EVIDENCE.parent / "T03/image81/source-manifest.json"
        )
        cmd = [
            sys.executable,
            "-m",
            "qualification.kafka.phase2_campaign",
            "--label",
            label,
            "--image",
            image,
            "--source-manifest",
            str(source),
            "--schema",
            "0082",
            "--users",
            str(users),
            "--seconds",
            str(seconds),
        ]
        if slow:
            cmd.append("--slow")
        if light:
            cmd.append("--light")
        if not aggregate:
            cmd.append("--no-aggregate")
        path.write_text(json.dumps(report, indent=2) + "\n")
        with (EVIDENCE / (label + "-console.log")).open("x") as f:
            result = subprocess.run(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT)
        report["runs"].append({"label": label, "exit": result.returncode, "command": cmd})
        path.write_text(json.dumps(report, indent=2) + "\n")
        assert result.returncode == 0, (
            "Campaign execution failed; preserve evidence and inspect " + label
        )
    if not args.run or len(report["runs"]) == len(report.get("planned_runs", [])):
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
