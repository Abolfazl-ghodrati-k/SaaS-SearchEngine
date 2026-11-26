"""Local file-only relevance workflow. No API access, billing or infrastructure."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from search_platform.evaluation.contracts import Dataset, RankedQuery, Run, context_digest, digest
from search_platform.evaluation.metrics import compare, evaluate
from search_platform.evaluation.review import ReviewSubmission, apply_review, review_pack

Model = TypeVar("Model", bound=BaseModel)


def reject_constant(value: str) -> Any:
    raise ValueError("non-finite JSON numbers are not accepted")


def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object keys are not accepted")
        result[key] = value
    return result


def read(path: str, model: type[Model]) -> Model:
    value = json.loads(
        Path(path).read_text(encoding="utf-8"),
        parse_constant=reject_constant,
        object_pairs_hook=object_pairs,
    )
    return model.model_validate(value)


def write(path: str, value: dict[str, Any]) -> None:
    # Exclusive creation protects source datasets, old runs and retained evidence.
    with Path(path).open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="validate a catalog/query/judgment dataset")
    validate.add_argument("dataset")
    template = commands.add_parser("template", help="create an unexecuted ranked-result template")
    template.add_argument("dataset")
    template.add_argument("--output", required=True)
    score = commands.add_parser("evaluate", help="score complete captured results")
    score.add_argument("dataset")
    score.add_argument("run")
    score.add_argument("--output", required=True)
    score.add_argument("--baseline")
    review = commands.add_parser("review-pack", help="export seed-blind assessor candidates")
    review.add_argument("dataset")
    review.add_argument("--output", required=True)
    imported = commands.add_parser("apply-review", help="import reviewed labels into a new version")
    imported.add_argument("dataset")
    imported.add_argument("submission")
    imported.add_argument("--version", required=True)
    imported.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        dataset = read(args.dataset, Dataset)
        if args.command == "validate":
            print(
                json.dumps(
                    {
                        "dataset_id": dataset.dataset_id,
                        "dataset_sha256": digest(dataset),
                        "context_sha256": context_digest(dataset),
                        "origin": dataset.origin,
                        "products": len(dataset.products),
                        "queries": len(dataset.queries),
                        "draft_judgments": sum(
                            j.review_status == "draft" for q in dataset.queries for j in q.judgments
                        ),
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "template":
            output = Run(
                schema_version="1.0",
                run_id="replace-with-capture-id",
                context_sha256=context_digest(dataset),
                tenant_id=dataset.tenant_id,
                source_id=dataset.source_id,
                engine="replace-with-engine-name",
                engine_revision="replace-with-source-revision",
                configuration_revision="replace-with-config-revision",
                index_generation="replace-with-index-generation",
                queries=[
                    RankedQuery(query_id=q.query_id, status="not_run") for q in dataset.queries
                ],
            ).model_dump(mode="json")
        elif args.command == "evaluate":
            run = read(args.run, Run)
            output = (
                compare(dataset, read(args.baseline, Run), run)
                if args.baseline
                else evaluate(dataset, run)
            )
        elif args.command == "review-pack":
            output = review_pack(dataset)
        else:
            output = apply_review(
                dataset, read(args.submission, ReviewSubmission), args.version
            ).model_dump(mode="json")
        write(args.output, output)
    except ValidationError as exc:
        print(json.dumps(exc.errors(include_input=False, include_context=False)), file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0
