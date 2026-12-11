"""P4 Step 1: opt-in embedding capture and file-only exact-cosine benchmark."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from search_platform.configuration.hybrid import HybridSettings
from search_platform.evaluation.cli import read, write
from search_platform.evaluation.contracts import Dataset
from search_platform.hybrid.contracts import EmbeddingCapture, EmbeddingManifest
from search_platform.hybrid.encoder import HTTPEncoder
from search_platform.hybrid.workflow import benchmark, capture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    encode = commands.add_parser("capture", help="call a trusted self-hosted CPU encoder")
    encode.add_argument("dataset")
    encode.add_argument("--manifest", required=True)
    encode.add_argument("--output", required=True)
    rank = commands.add_parser("benchmark", help="produce a Run for the existing relevance scorer")
    rank.add_argument("dataset")
    rank.add_argument("capture")
    rank.add_argument("--run-id", required=True)
    rank.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        # Refuse before any inference if the destination already exists.
        if Path(args.output).exists():
            raise ValueError("output already exists; choose a new path")
        dataset = read(args.dataset, Dataset)
        if args.command == "capture":
            with HTTPEncoder(HybridSettings(), read(args.manifest, EmbeddingManifest)) as encoder:
                output = capture(dataset, encoder).model_dump(mode="json")
        else:
            output = benchmark(
                dataset, read(args.capture, EmbeddingCapture), run_id=args.run_id
            ).model_dump(mode="json")
        write(args.output, output)
    except ValidationError as exc:
        print(json.dumps(exc.errors(include_input=False, include_context=False)), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
