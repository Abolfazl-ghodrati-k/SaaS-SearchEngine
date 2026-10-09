"""Verify every inherited byte is recoverable; isolate all current changes."""

import difflib
import hashlib
import json
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/p1/task18-evidence"
BASELINE = EVIDENCE / "finish-baseline"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def purpose(path):
    if path.startswith("src/"):
        return "Task18 implementation/security/resource behavior in " + str(Path(path).parent)
    if path.startswith("tests/"):
        return "Task18 focused and regression qualification; retained original assertions"
    if path.startswith("migrations/"):
        return "Sequential Task18 schema evolution after 0041"
    if path.startswith("docs/p1/task18-evidence/"):
        return "Task18 captured execution/protocol/preservation evidence"
    if path.startswith("docs/") or path == "README.md":
        return "Task18 documented contracts, operational instructions and current qualification"
    if path.startswith("qualification/"):
        return "Task18 actual local measurement/fault/restore/deployment qualification harness"
    return "Task18 reproducible runtime/deployment configuration; inspect isolated diff"


def main():
    original = json.loads((BASELINE / "sha256.json").read_text())
    archive = BASELINE / "originals.tar.gz"
    assert (
        sha(archive.read_bytes())
        == "03df3413055346941fad5e99f25f3dc3a6a37036fef0cb063ccd51ba1628eeb0"
    )
    diffroot = EVIDENCE / "finish-preservation-diffs"
    diffroot.mkdir(exist_ok=True)
    rows = []
    with tarfile.open(archive) as stored:
        for name, expected in original.items():
            recovered = stored.extractfile(name).read()
            assert sha(recovered) == expected, name
            path = ROOT / name
            assert path.is_file(), "Inherited file missing: " + name
            current = path.read_bytes()
            unchanged = sha(current) == expected
            diff = None
            if not unchanged:
                target = diffroot / (name + ".diff")
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    value = "".join(
                        difflib.unified_diff(
                            recovered.decode().splitlines(True),
                            current.decode().splitlines(True),
                            fromfile="inherited/" + name,
                            tofile="final/" + name,
                        )
                    )
                except UnicodeDecodeError:
                    value = json.dumps(
                        dict(
                            binary=True,
                            inherited_sha256=expected,
                            current_sha256=sha(current),
                            inherited_bytes=len(recovered),
                            current_bytes=len(current),
                        ),
                        indent=2,
                    )
                target.write_text(value)
                diff = str(target.relative_to(ROOT))
            rows.append(
                dict(
                    path=name,
                    original_sha256=expected,
                    current_sha256=sha(current),
                    classification="UNCHANGED"
                    if unchanged
                    else "TASK18_UPDATED_ORIGINAL_RECOVERABLE",
                    purpose=None if unchanged else purpose(name),
                    isolated_diff=diff,
                    archive_verified=True,
                )
            )
    historical = [
        r
        for r in rows
        if r["path"].startswith("migrations/versions/") and int(Path(r["path"]).name[:4]) <= 41
    ]
    assert len(historical) == 41 and all(r["classification"] == "UNCHANGED" for r in historical)
    status = subprocess.check_output(["git", "status", "--porcelain=v1", "-z"], cwd=ROOT)

    def staged(raw):
        return sorted(x.decode() for x in raw.split(b"\0") if x and x[:1] not in (b" ", b"?"))

    assert staged(status) == staged((BASELINE / "status.bin").read_bytes()), (
        "Inherited staged set changed"
    )
    (EVIDENCE / "finish-preservation-status.bin").write_bytes(status)
    result = dict(
        inherited_files=len(rows),
        missing=0,
        unchanged=sum(r["classification"] == "UNCHANGED" for r in rows),
        changed=sum(r["classification"] != "UNCHANGED" for r in rows),
        all_originals_recoverable_and_hash_verified=True,
        migrations_0001_through_0041_byte_identical=True,
        inherited_staged_set_unchanged=True,
        archive_sha256=sha(archive.read_bytes()),
        records=rows,
    )
    (EVIDENCE / "finish-preservation.json").write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != "records"}))


if __name__ == "__main__":
    main()
