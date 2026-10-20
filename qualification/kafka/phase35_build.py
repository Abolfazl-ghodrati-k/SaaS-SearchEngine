"""Offline rebuild of candidate/control from the qualified Phase2 image.

Historical tags are untouched. The control differs in production only by using
Phase3's indexed search module; both variants share0083 readiness/migrations.
"""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from qualification.kafka.phase3_campaign import IMAGE
from qualification.kafka.qualify_deferred_after_bootstrap import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-tag", default="search-platform-phase35:bounded-facets")
    parser.add_argument("--control-tag", default="search-platform-phase35:baseline83")
    args = parser.parse_args()
    actual = subprocess.check_output(
        ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True
    ).strip()
    assert actual == IMAGE
    base = "search-platform-phase35-base:verified"
    subprocess.run(["docker", "tag", IMAGE, base], check=True)
    with tempfile.TemporaryDirectory(prefix="phase35-build-") as directory:
        context = Path(directory)
        for name in ("src", "migrations", "tests"):
            shutil.copytree(
                ROOT / name, context / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
            )
        old = subprocess.check_output(
            [
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--entrypoint",
                "cat",
                IMAGE,
                "/app/src/search_platform/search/indexed.py",
            ]
        )
        (context / "baseline-indexed.py").write_bytes(old)
        common = f"FROM {base}\nCOPY src /app/src\nCOPY migrations /app/migrations\nCOPY tests /app/tests\n"
        for tag, suffix in (
            (args.candidate_tag, ""),
            (
                args.control_tag,
                "COPY baseline-indexed.py /app/src/search_platform/search/indexed.py\n",
            ),
        ):
            (context / "Dockerfile").write_text(common + suffix)
            subprocess.run(
                ["docker", "build", "--network=none", "--pull=false", "-t", tag, str(context)],
                check=True,
            )


if __name__ == "__main__":
    main()
