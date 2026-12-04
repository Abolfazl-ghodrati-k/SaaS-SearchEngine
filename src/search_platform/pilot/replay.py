"""Paired local captures with a frozen protocol and explicit compatibility defects."""

from typing import Any

from search_platform.evaluation.contracts import Dataset, context_digest, digest, validate_run
from search_platform.evaluation.metrics import compare
from search_platform.pilot.contracts import QuerySurface, ReplayCapture, ReplayPlan


def validate_plan(dataset: Dataset, plan: ReplayPlan) -> None:
    if plan.context_sha256 != context_digest(dataset) or plan.origin != dataset.origin:
        raise ValueError("plan does not match the frozen dataset context/origin")
    if plan.judgment_guideline_version != dataset.judgment_guideline_version:
        raise ValueError("plan does not match the frozen judgment rubric")
    if {query.query_id for query in plan.queries} != {query.query_id for query in dataset.queries}:
        raise ValueError("plan must contain every dataset query exactly once")
    available = {name for query in dataset.queries for name in query.slices}
    if set(plan.critical_slices) - available:
        raise ValueError("critical slices must exist in the frozen dataset")
    splits = {query.split for query in dataset.queries}
    if plan.stratum_weights and set(plan.stratum_weights) != splits:
        raise ValueError("fixed stratum weights must name every dataset split")
    # Freeze a conservative execution budget before labels/rankings are known.
    family_draws = len({query.family_id for query in dataset.queries}) + sum(
        len({query.family_id for query in dataset.queries if name in query.slices})
        for name in plan.critical_slices
    )
    if family_draws * plan.bootstrap_resamples > 5_000_000:
        raise ValueError("frozen bootstrap plan exceeds five million family draws")


def validate_capture(dataset: Dataset, plan: ReplayPlan, capture: ReplayCapture) -> None:
    validate_plan(dataset, plan)
    validate_run(dataset, capture.ranking)
    if dataset.origin != "synthetic" and capture.capture_method == "synthetic_stub":
        raise ValueError("synthetic providers cannot stand in for approved incumbent captures")
    if capture.plan_sha256 != digest(plan):
        raise ValueError("capture belongs to a different frozen replay plan")
    if capture.ranking.depth != plan.depth:
        raise ValueError("capture depth differs from the frozen plan")
    if (capture.eligibility_revision, capture.freshness_context) != (
        plan.eligibility_revision,
        plan.freshness_context,
    ):
        raise ValueError("capture eligibility/freshness differs from the frozen plan")
    results = {query.query_id: query for query in capture.ranking.queries}
    catalog = {product.item_id for product in dataset.products}
    for surface in capture.surfaces:
        result = results[surface.query_id]
        if surface.status != result.status:
            raise ValueError("ranking and caller surface disagree about result status")
        if len(surface.pages) > plan.max_pages:
            raise ValueError("capture exceeds its frozen page bound")
        flattened = [item for page in surface.pages for item in page.item_ids]
        if flattened != result.item_ids:
            raise ValueError("ranking must retain the captured caller order across pages")
        if any(item not in catalog for page in surface.pages for item in page.hydrated_ids):
            raise ValueError("hydrated IDs must belong to the frozen catalog")
        if surface.pages and result.exhausted != (not surface.pages[-1].has_next):
            raise ValueError("ranking exhaustion must match the final page")


def _surface_defects(plan: ReplayPlan, surface: QuerySurface) -> list[str]:
    faults: list[str] = []
    planned = next(query for query in plan.queries if query.query_id == surface.query_id)
    if surface.status != planned.expected_status:
        faults.append("unexpected_result_status")
    if surface.status == "error" and surface.null_result != planned.error_null_result:
        faults.append("error_null_mapping")
    if not surface.context_released:
        faults.append("context_not_released")
    if surface.status != "ok":
        return faults
    if surface.sort_applied != planned.sort:
        faults.append("sort_not_applied")
    if sorted(surface.protected_identifiers_applied) != sorted(planned.protected_identifiers):
        faults.append("protected_identifier_not_applied")
    if surface.constraint_violations:
        faults.append("hard_constraint_violation")
    for number, page in enumerate(surface.pages, 1):
        if page.page_number != number or page.request_offset != (number - 1) * plan.page_size:
            faults.append("pagination_request_mismatch")
        if len(page.item_ids) > plan.page_size:
            faults.append("page_size_exceeded")
        if number < len(surface.pages) and not page.has_next:
            faults.append("traversed_after_exhaustion")
        total = page.item_total if page.total_unit == "item" else page.group_total
        if total is not None:
            end = page.request_offset + len(page.item_ids)
            if end > total or (page.has_next and end >= total):
                faults.append("cursor_or_page_exceeds_total")
            if not page.has_next and end < total:
                faults.append("premature_exhaustion")
        returned = set(page.item_ids)
        surviving = [item for item in page.item_ids if item in set(page.hydrated_ids)]
        if not set(page.hydrated_ids) <= returned or surviving != page.hydrated_ids:
            faults.append("hydration_order_or_membership")
        if not set(page.pinned_ids) <= returned:
            faults.append("pinned_membership")
        if sorted(facet.name for facet in page.facets) != sorted(planned.requested_facets):
            faults.append("requested_facets_mismatch")
        first = surface.pages[0]
        if (page.item_total, page.group_total, page.total_unit) != (
            first.item_total,
            first.group_total,
            first.total_unit,
        ):
            faults.append("totals_changed_during_traversal")
    return sorted(set(faults))


def paired_report(
    dataset: Dataset,
    plan: ReplayPlan,
    incumbent: ReplayCapture,
    candidate: ReplayCapture,
    *,
    allow_automated: bool = False,
) -> dict[str, Any]:
    validate_capture(dataset, plan, incumbent)
    validate_capture(dataset, plan, candidate)
    before = {surface.query_id: surface for surface in incumbent.surfaces}
    after = {surface.query_id: surface for surface in candidate.surfaces}
    differences: list[dict[str, Any]] = []
    severe: list[dict[str, Any]] = []
    for query in dataset.queries:
        left, right = before[query.query_id], after[query.query_id]
        defects = {
            "incumbent": _surface_defects(plan, left),
            "candidate": _surface_defects(plan, right),
        }
        parity: list[str] = []
        if (left.status, left.null_result) != (right.status, right.null_result):
            parity.append("failure_or_empty_mapping")
        for left_page, right_page in zip(left.pages, right.pages):
            if (left_page.item_total, left_page.group_total, left_page.total_unit) != (
                right_page.item_total,
                right_page.group_total,
                right_page.total_unit,
            ):
                parity.append("totals_or_count_unit")
            if {facet.name: facet.model_dump(mode="json") for facet in left_page.facets} != {
                facet.name: facet.model_dump(mode="json") for facet in right_page.facets
            }:
                parity.append("facet_values_or_counts")
            if left_page.has_next != right_page.has_next:
                parity.append("cursor_traversal")
            common = set(left_page.item_ids) & set(right_page.item_ids)
            if set(left_page.hydrated_ids) & common != set(right_page.hydrated_ids) & common:
                parity.append("hydration_membership")
            if set(left_page.pinned_ids) & common != set(right_page.pinned_ids) & common:
                parity.append("pinned_state")
        if len(left.pages) != len(right.pages):
            parity.append("page_count")
        if defects["incumbent"] or defects["candidate"] or parity:
            severe.append(
                {"query_id": query.query_id, "defects": defects, "parity": sorted(set(parity))}
            )
        left_ids = [item for page in left.pages for item in page.item_ids]
        right_ids = [item for page in right.pages for item in page.item_ids]
        planned = next(value for value in plan.queries if value.query_id == query.query_id)
        if planned.sort != "relevance" and left_ids != right_ids:
            if severe and severe[-1]["query_id"] == query.query_id:
                severe[-1]["parity"] = sorted(set(severe[-1]["parity"]) | {"explicit_sort_order"})
            else:
                severe.append(
                    {
                        "query_id": query.query_id,
                        "defects": defects,
                        "parity": ["explicit_sort_order"],
                    }
                )
        differences.append(
            {
                "query_id": query.query_id,
                "ordered_ids_equal": left_ids == right_ids,
                "overlap_count": len(set(left_ids) & set(right_ids)),
                "incumbent_items": len(left_ids),
                "candidate_items": len(right_ids),
                "incumbent_missing_hydration": sum(
                    len(set(page.item_ids) - set(page.hydrated_ids)) for page in left.pages
                ),
                "candidate_missing_hydration": sum(
                    len(set(page.item_ids) - set(page.hydrated_ids)) for page in right.pages
                ),
            }
        )
    relevance: dict[str, Any]
    if any(
        query.expected_outcome == "unreviewed"
        or any(judgment.review_status != "reviewed" for judgment in query.judgments)
        for query in dataset.queries
    ):
        relevance = {
            "status": "open",
            "reason": "Human-reviewed outcomes and judgments are incomplete.",
        }
    elif dataset.origin == "approved_catalog" and any(
        query.outcome_assessor_kind != "human"
        or any(judgment.assessor_kind != "human" for judgment in query.judgments)
        for query in dataset.queries
    ):
        relevance = {
            "status": "open",
            "reason": "Approved-catalog comparison requires explicit human assessor provenance.",
        }
    elif not allow_automated and any(
        query.outcome_assessor_kind == "automated"
        or any(judgment.assessor_kind == "automated" for judgment in query.judgments)
        for query in dataset.queries
    ):
        relevance = {
            "status": "open",
            "reason": "Automated assessments require explicit characterization mode.",
        }
    else:
        from search_platform.pilot.uncertainty import paired_uncertainty

        relevance = {
            "status": "characterization",
            "paired_scores": compare(
                dataset, incumbent.ranking, candidate.ranking, allow_automated=allow_automated
            ),
            "uncertainty": paired_uncertainty(
                dataset,
                incumbent.ranking,
                candidate.ranking,
                critical_slices=plan.critical_slices,
                resamples=plan.bootstrap_resamples,
                seed=plan.bootstrap_seed,
                confidence=plan.confidence,
                stratum_weights=plan.stratum_weights or None,
                allow_automated=allow_automated,
            ),
        }
    return {
        "schema_version": "pilot.paired-report.v1",
        "plan_sha256": digest(plan),
        "context_sha256": context_digest(dataset),
        "dataset_sha256": digest(dataset),
        "incumbent_capture_sha256": digest(incumbent),
        "candidate_capture_sha256": digest(candidate),
        "capture_methods": {
            "incumbent": incumbent.capture_method,
            "candidate": candidate.capture_method,
        },
        "adapter_boundary": plan.adapter_boundary,
        "origin": dataset.origin,
        "severe_defect_count": len(severe),
        "severe_defects": severe,
        "ranking_differences": differences,
        "relevance": relevance,
        "frozen_noninferiority_margin": plan.noninferiority_margin,
        "decision_policy_status": "No approved release margins or rollout decision are established by this report.",
        "release_ready": False,
        "limitations": [
            "Capture declarations must be independently verified against the adapter and source snapshot.",
            "Ordered ranking differences are observations; equivalent ranking algorithms are not required.",
            "Synthetic preparation does not establish incumbent compatibility or representative relevance.",
            "No latency, billing, exposure, live-shadow, or release gate is established by this file-only report.",
        ],
    }
