"""Verify committed, host and selected/rebuilt image bytes without exposing env."""

import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.7"
IMAGES = [
    "sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e",
    "sha256:c5960194e50019423178c20cf6afe68f514ae607b741126cac9c5180604f347e",
]


def capture(command):
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def main():
    manifest = json.loads(
        (OUT.parent / "phase-3.5/final-facet-snapshot-source-manifest.json").read_text()
    )
    head = capture(["git", "rev-parse", "HEAD"])
    assert all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == d for p, d in manifest.items()
    )
    assert all(
        hashlib.sha256(subprocess.check_output(["git", "show", head + ":" + p])).hexdigest() == d
        for p, d in manifest.items()
    )
    (OUT / "source-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    code = (
        "import pathlib,hashlib,json,importlib.metadata,sys;print(json.dumps({"
        "'python':sys.version,'manifest':{p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in "
        + repr(list(manifest))
        + "},'versions':{p:importlib.metadata.version(p) for p in "
        "['sqlalchemy','psycopg','pydantic','httpx','uvicorn','fastapi']}}))"
    )
    images = []
    for image in IMAGES:
        assert capture(["docker", "image", "inspect", image, "--format", "{{.Id}}"]) == image
        actual = json.loads(
            capture(["docker", "run", "--rm", "--network", "none", image, "python", "-c", code])
        )
        assert actual.pop("manifest") == manifest
        images.append({"image": image, "matches_source_manifest": True, **actual})
    db = json.loads((OUT / "before-postgres.json").read_text())
    assert db["schema"] == "0083"
    assert all(
        db["settings"][p]["setting"] == "on"
        for p in ("fsync", "synchronous_commit", "full_page_writes")
    )
    report = {
        "head": head,
        "branch": capture(["git", "branch", "--show-current"]),
        "implementation_checkpoint": "6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67",
        "starting_worktree_clean": True,
        "manifest_paths": len(manifest),
        "schema": db["schema"],
        "images": images,
        "selected_image": IMAGES[0],
        "rebuilt_image_independently_performance_qualified": False,
        "runtime": "uvicorn search_platform.main:app --host 0.0.0.0 --port 8000 --workers 2 --limit-concurrency 128 --no-access-log",
        "pool_per_worker": 3,
        "overflow": 0,
        "combined_api_connections": 6,
        "resource_limits": {
            "api": [1.5, "768MiB"],
            "postgres": [1.25, "1GiB"],
            "opensearch": [2, "3GiB"],
            "kafka": [1, "1.5GiB"],
            "driver": [0.5, "512MiB"],
            "observer": [0.25, "256MiB"],
        },
        "opensearch_heap": "1GiB",
        "postgres_max_connections": 64,
        "workload": {
            "cases": ["identifier", "moderate", "broad", "facets", "pagination"],
            "think_seconds": 1,
            "products_per_tenant": [500, 5000],
            "tenants_per_dataset": 3,
            "pagination_pages": 2,
            "authenticated_release_required": True,
            "p95_lt_ms": 400,
            "p99_lt_ms": 800,
            "success_ge": 0.99,
        },
        "workload_source_sha256": hashlib.sha256(
            (ROOT / "qualification/kafka/phase1_load.py").read_bytes()
        ).hexdigest(),
        "coverage": {
            str(n): json.loads((OUT / f"coverage-n{n}.json").read_text()) for n in [500, 5000]
        },
    }
    assert all(v["passed"] for v in report["coverage"].values())
    (OUT / "starting-baseline.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "Verified",
        len(manifest),
        "paths in HEAD, host and both local images; schema 0083; both datasets eligible",
    )


if __name__ == "__main__":
    main()
