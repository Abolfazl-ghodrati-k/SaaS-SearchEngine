"""Local file-only relevance workflow. No API access, billing or infrastructure."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from search_platform.evaluation.contracts import Dataset, RankedQuery, Run, context_digest, digest
from search_platform.evaluation.metrics import compare, evaluate
from search_platform.evaluation.review import (
    DEFAULT_POOL_DEPTH,
    CandidateNominations,
    ReviewSubmission,
    apply_review,
    review_pack,
)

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
    template.add_argument(
        "--result-scope",
        choices=("retrieval_depth", "bounded_candidates"),
        default="retrieval_depth",
    )
    template.add_argument(
        "--depth", type=int, help="Defaults to 200 ranks or 100 bounded candidates."
    )
    score = commands.add_parser("evaluate", help="score complete captured results")
    score.add_argument("dataset")
    score.add_argument("run")
    score.add_argument("--output", required=True)
    score.add_argument("--baseline")
    score.add_argument(
        "--allow-automated-review", action="store_true", help="score a labeled pilot"
    )
    review = commands.add_parser("review-pack", help="export seed-blind assessor candidates")
    review.add_argument("dataset")
    review.add_argument("--output", required=True)
    review.add_argument("--run", action="append", default=[], help="ranked capture, repeatable")
    review.add_argument("--nominations", help="additional frozen query and item pairs")
    review.add_argument("--pool-depth", type=int, default=DEFAULT_POOL_DEPTH, help="ranks per run")
    imported = commands.add_parser("apply-review", help="import assessments into a new version")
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
                        **(
                            {
                                "unreviewed_queries": sum(
                                    q.expected_outcome == "unreviewed" for q in dataset.queries
                                )
                            }
                            if dataset.schema_version == "1.1"
                            else {}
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
                result_scope=args.result_scope,
                depth=args.depth
                if args.depth is not None
                else (100 if args.result_scope == "bounded_candidates" else 200),
                queries=[
                    RankedQuery(query_id=q.query_id, status="not_run") for q in dataset.queries
                ],
            ).model_dump(mode="json")
        elif args.command == "evaluate":
            run = read(args.run, Run)
            output = (
                compare(
                    dataset,
                    read(args.baseline, Run),
                    run,
                    allow_automated=args.allow_automated_review,
                )
                if args.baseline
                else evaluate(dataset, run, allow_automated=args.allow_automated_review)
            )
        elif args.command == "review-pack":
            output = review_pack(
                dataset,
                runs=[read(path, Run) for path in args.run],
                nominations=read(args.nominations, CandidateNominations)
                if args.nominations
                else None,
                pool_depth=args.pool_depth,
            )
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
