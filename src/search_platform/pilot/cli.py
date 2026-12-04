"""Local replay plans, capture templates and paired reports; no network access."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from search_platform.evaluation.cli import object_pairs, reject_constant, write
from search_platform.evaluation.contracts import Dataset, RankedQuery, Run, context_digest, digest
from search_platform.pilot.contracts import (
    QueryPlan,
    QuerySurface,
    ReplayCapture,
    ReplayPlan,
    ScriptedProvider,
)
from search_platform.pilot.replay import paired_report, validate_capture, validate_plan

Model = TypeVar("Model", bound=BaseModel)
MAX_INPUT_BYTES = 32 * 1024 * 1024


def read(path: str, model: type[Model]) -> Model:
    with Path(path).open("rb") as handle:
        content = handle.read(MAX_INPUT_BYTES + 1)
    if len(content) > MAX_INPUT_BYTES:
        raise ValueError("pilot input exceeds 32 MiB")
    value = json.loads(content, parse_constant=reject_constant, object_pairs_hook=object_pairs)
    return model.model_validate(value)


def capture_template(dataset: Dataset, plan: ReplayPlan) -> ReplayCapture:
    validate_plan(dataset, plan)
    return ReplayCapture(
        plan_sha256=digest(plan),
        adapter_revision="replace-with-actual-adapter-revision",
        eligibility_revision=plan.eligibility_revision,
        freshness_context=plan.freshness_context,
        ranking=Run(
            schema_version="1.0",
            run_id="replace-with-actual-run-id",
            context_sha256=context_digest(dataset),
            tenant_id=dataset.tenant_id,
            source_id=dataset.source_id,
            engine="replace-with-actual-engine-id",
            engine_revision="replace-with-actual-engine-revision",
            configuration_revision="replace-with-actual-configuration-revision",
            index_generation="replace-with-actual-index-generation",
            depth=plan.depth,
            queries=[
                RankedQuery(query_id=query.query_id, status="not_run") for query in dataset.queries
            ],
        ),
        surfaces=[
            QuerySurface(query_id=query.query_id, status="not_run") for query in dataset.queries
        ],
    )


def scripted_capture(
    dataset: Dataset, plan: ReplayPlan, script: ScriptedProvider, run_id: str
) -> ReplayCapture:
    if dataset.origin != "synthetic":
        raise ValueError("scripted providers are restricted to synthetic datasets")
    result = ReplayCapture(
        capture_method="synthetic_stub",
        plan_sha256=digest(plan),
        adapter_revision=script.adapter_revision,
        eligibility_revision=plan.eligibility_revision,
        freshness_context=plan.freshness_context,
        ranking=Run(
            schema_version="1.0",
            run_id=run_id,
            context_sha256=context_digest(dataset),
            tenant_id=dataset.tenant_id,
            source_id=dataset.source_id,
            engine=script.engine,
            engine_revision=script.engine_revision,
            configuration_revision=script.configuration_revision,
            index_generation=script.index_generation,
            depth=plan.depth,
            queries=[
                RankedQuery(
                    query_id=surface.query_id,
                    status=surface.status,
                    item_ids=[item for page in surface.pages for item in page.item_ids],
                    exhausted=bool(surface.pages and not surface.pages[-1].has_next),
                    error=surface.error_code,
                )
                for surface in script.surfaces
            ],
        ),
        surfaces=script.surfaces,
    )
    validate_capture(dataset, plan, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    planned = commands.add_parser("plan", help="freeze/edit a protocol before viewing captures")
    planned.add_argument("dataset")
    planned.add_argument("--adapter-boundary", default="synthetic-product-search-v1")
    planned.add_argument("--eligibility-revision", required=True)
    planned.add_argument("--freshness-context", required=True)
    planned.add_argument("--critical-slice", action="append", default=[])
    planned.add_argument("--noninferiority-margin", type=float)
    planned.add_argument("--output", required=True)
    template = commands.add_parser(
        "template", help="create an explicitly unexecuted capture template"
    )
    template.add_argument("dataset")
    template.add_argument("plan")
    template.add_argument("--output", required=True)
    comparison = commands.add_parser(
        "compare", help="compare completed paired caller-boundary captures"
    )
    comparison.add_argument("dataset")
    comparison.add_argument("plan")
    comparison.add_argument("incumbent")
    comparison.add_argument("candidate")
    comparison.add_argument("--allow-automated-review", action="store_true")
    comparison.add_argument("--output", required=True)
    exported = commands.add_parser(
        "export-ranking", help="export a validated capture for the existing review workflow"
    )
    exported.add_argument("dataset")
    exported.add_argument("plan")
    exported.add_argument("capture")
    exported.add_argument("--output", required=True)
    scripted = commands.add_parser(
        "scripted-capture", help="execute a finite synthetic provider script without services"
    )
    scripted.add_argument("dataset")
    scripted.add_argument("plan")
    scripted.add_argument("script")
    scripted.add_argument("--run-id", required=True)
    scripted.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        dataset = read(args.dataset, Dataset)
        if args.command == "plan":
            plan = ReplayPlan(
                context_sha256=context_digest(dataset),
                adapter_boundary=args.adapter_boundary,
                origin=dataset.origin,
                eligibility_revision=args.eligibility_revision,
                freshness_context=args.freshness_context,
                judgment_guideline_version=dataset.judgment_guideline_version,
                critical_slices=args.critical_slice,
                noninferiority_margin=args.noninferiority_margin,
                queries=[QueryPlan(query_id=query.query_id) for query in dataset.queries],
            )
            validate_plan(dataset, plan)
            output: dict[str, Any] = plan.model_dump(mode="json")
        else:
            plan = read(args.plan, ReplayPlan)
            if args.command == "template":
                output = capture_template(dataset, plan).model_dump(mode="json")
            elif args.command == "scripted-capture":
                output = scripted_capture(
                    dataset, plan, read(args.script, ScriptedProvider), args.run_id
                ).model_dump(mode="json")
            elif args.command == "export-ranking":
                capture = read(args.capture, ReplayCapture)
                validate_capture(dataset, plan, capture)
                output = capture.ranking.model_dump(mode="json")
            else:
                output = paired_report(
                    dataset,
                    plan,
                    read(args.incumbent, ReplayCapture),
                    read(args.candidate, ReplayCapture),
                    allow_automated=args.allow_automated_review,
                )
        write(args.output, output)
    except ValidationError as error:
        print(json.dumps(error.errors(include_input=False, include_context=False)), file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0
