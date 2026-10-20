"""Explicit fixed-resource, interleaved Phase3.5 control/candidate campaign."""

import argparse
import hashlib
import json
import subprocess
import sys

from qualification.kafka.qualify_deferred_after_bootstrap import ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5"


def freeze(image, label):
    paths = sorted(
        {
            *json.loads((EVIDENCE.parent / "phase-2/optimized-source-manifest.json").read_text()),
            "migrations/versions/0083_indexed_facet_snapshot.py",
            "tests/test_phase35_facets.py",
            "tests/test_phase35_migration.py",
        }
    )
    script = (
        "import hashlib,json,pathlib;print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in "
        + repr(paths)
        + "}))"
    )
    digest = subprocess.check_output(
        ["docker", "image", "inspect", image, "--format", "{{.Id}}"], text=True
    ).strip()
    manifest = json.loads(
        subprocess.check_output(
            ["docker", "run", "--rm", "--network=none", digest, "python", "-c", script], text=True
        )
    )
    path = EVIDENCE / (label + "-source-manifest.json")
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    (EVIDENCE / (label + "-image.txt")).write_text(digest + "\n")
    return digest, path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("detail", "primary", "scale", "restart"), required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--no-tail-followups", action="store_true")
    parser.add_argument("--candidate-image", default="search-platform-phase35:bounded-facets")
    args = parser.parse_args()
    assert not args.prefix or args.prefix.replace("-", "").isalnum()
    images = {}
    for label in ("baseline83", "facet-snapshot"):
        images[label] = freeze(
            args.candidate_image
            if label == "facet-snapshot"
            else "search-platform-phase35:" + label,
            args.prefix + label,
        )
    manifests = {name: json.loads(path.read_text()) for name, (_, path) in images.items()}
    production_differences = [
        p
        for p in manifests["baseline83"]
        if p.startswith(("src/", "migrations/"))
        and manifests["baseline83"][p] != manifests["facet-snapshot"][p]
    ]
    assert production_differences == ["src/search_platform/search/indexed.py"], (
        production_differences
    )
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == digest
        for p, digest in manifests["facet-snapshot"].items()
    )
    if args.mode == "detail":
        plan = [("candidate-detail", "facet-snapshot", 5000, 15, 30, [])]
    elif args.mode == "primary":
        plan = [
            ("control-r1", "baseline83", 5000, 15, 120, ["--light"]),
            ("candidate-r1", "facet-snapshot", 5000, 15, 120, ["--light"]),
            ("candidate-r2", "facet-snapshot", 5000, 15, 120, ["--light"]),
            ("control-r2", "baseline83", 5000, 15, 120, ["--light"]),
        ]
    elif args.mode == "scale":
        plan = [
            (f"candidate-n{n}-u{u}", "facet-snapshot", n, u, 120, ["--light"])
            for n in (5000, 500)
            for u in (1, 5, 15)
            if (n, u) != (5000, 15)
        ]
    else:
        plan = [
            ("control-n5000-u1", "baseline83", 5000, 1, 120, ["--light"]),
            ("candidate-n5000-u1-r2", "facet-snapshot", 5000, 1, 120, ["--light"]),
            ("candidate-n500-u1-r2", "facet-snapshot", 500, 1, 120, ["--light"]),
            (
                "candidate-native-restart",
                "facet-snapshot",
                5000,
                15,
                30,
                ["--production", "--light", "--no-aggregate", "--cursor-restart-probe"],
            ),
        ]
    if args.no_tail_followups and args.mode == "restart":
        plan = [item for item in plan if item[0] == "candidate-native-restart"]
        # Matched native/default-off source comparison, separate from Phase3's
        # aggregate-light diagnostics. Same workload/resources and frozen gates.
        native_flags = ["--production", "--light", "--no-aggregate"]
        native = [
            ("native-control-r1", "baseline83", 5000, 15, 120, native_flags),
            ("native-candidate-r1", "facet-snapshot", 5000, 15, 120, native_flags),
            ("native-candidate-r2", "facet-snapshot", 5000, 15, 120, native_flags),
            ("native-control-r2", "baseline83", 5000, 15, 120, native_flags),
        ]
        plan = native + plan
        # One bounded repeat for inconsistent small-catalog one/five-user gates.
        # Keep the failed original; never retry repeatedly until a PASS.
        for users in (1, 5):
            result_path = EVIDENCE / f"{args.prefix}candidate-n500-u{users}" / "result.json"
            if result_path.exists():
                result = json.loads(result_path.read_text())
                if result.get("status") == "measured" and not result["summary"]["passed"]:
                    plan.insert(
                        0,
                        (
                            f"candidate-n500-u{users}-r2",
                            "facet-snapshot",
                            500,
                            users,
                            120,
                            ["--light"],
                        ),
                    )
    plan = [(args.prefix + label, *rest) for label, *rest in plan]
    (EVIDENCE / (args.prefix + args.mode + "-plan.json")).write_text(
        json.dumps(plan, indent=2) + "\n"
    )
    for label, image, count, users, seconds, flags in plan:
        digest, manifest = images[image]
        cmd = [
            sys.executable,
            "-m",
            "qualification.kafka.phase35_campaign",
            "--label",
            label,
            "--image",
            digest,
            "--schema",
            "0083",
            "--pools",
            "3,3",
            "--count",
            str(count),
            "--users",
            str(users),
            "--seconds",
            str(seconds),
            "--source-manifest",
            str(manifest),
            *flags,
        ]
        print("START " + label, flush=True)
        with (EVIDENCE / (label + "-controller.log")).open("x") as log:
            result = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        assert result.returncode == 0, label
        print("FINISHED " + label, flush=True)


if __name__ == "__main__":
    main()
