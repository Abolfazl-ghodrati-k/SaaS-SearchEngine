"""Paired replay keeps input identity, caller surfaces and relevance gates distinct."""

import copy
import json

import pytest
from pydantic import ValidationError

from search_platform.evaluation.contracts import Dataset, context_digest, digest
from search_platform.pilot.cli import capture_template, main, scripted_capture
from search_platform.pilot.contracts import QueryPlan, ReplayCapture, ReplayPlan, ScriptedProvider
from search_platform.pilot.replay import paired_report, validate_capture


def dataset():
    challenges = [
        ("persian", "قلم قرمز", "dev"),
        ("mixed-script", "Galaxy A15 گوشی", "dev"),
        ("typo", "دفترر", "test"),
        ("tail", "کاور مدل XA-900", "test"),
    ]
    return Dataset.model_validate(
        {
            "schema_version": "1.1",
            "dataset_id": "synthetic-replay",
            "version": "1",
            "description": "Synthetic caller-boundary replay contract fixture",
            "origin": "synthetic",
            "catalog_revision": "catalog-frozen-1",
            "evaluation_time": "2026-12-04T00:00:00Z",
            "judgment_guideline_version": "human-review-pending-1",
            "tenant_id": "synthetic-tenant",
            "source_id": "synthetic-source",
            "products": [{"item_id": item, "title": "کالا " + item} for item in ("a", "b")],
            "queries": [
                {
                    "query_id": name,
                    "text": text,
                    "family_id": name,
                    "split": split,
                    "slices": [name],
                    "intent": "discovery",
                    "expected_outcome": "unreviewed",
                    "judgments": [],
                }
                for name, text, split in challenges
            ],
        }
    )


def plan(catalog):
    return ReplayPlan(
        context_sha256=context_digest(catalog),
        adapter_boundary="synthetic-product-search-v1",
        origin="synthetic",
        eligibility_revision="published-stock-1",
        freshness_context="frozen-price-stock-1",
        judgment_guideline_version=catalog.judgment_guideline_version,
        critical_slices=["persian", "mixed-script", "typo", "tail"],
        queries=[QueryPlan(query_id=query.query_id) for query in catalog.queries],
    )


def capture(catalog, protocol, ids=None):
    ids = ["a", "b"] if ids is None else ids
    value = capture_template(catalog, protocol).model_dump(mode="json")
    value["adapter_revision"] = "synthetic-stub-1"
    value["ranking"].update(
        run_id="scripted-capture-1",
        engine="synthetic-stub",
        engine_revision="stub-revision-1",
        configuration_revision="config-1",
        index_generation="catalog-frozen-1",
        queries=[
            {
                "query_id": query.query_id,
                "status": "ok",
                "item_ids": ids,
                "exhausted": True,
            }
            for query in catalog.queries
        ],
    )
    value["surfaces"] = [
        {
            "query_id": query.query_id,
            "status": "ok",
            "pages": [
                {
                    "page_number": 1,
                    "request_offset": 0,
                    "item_ids": ids,
                    "hydrated_ids": ids,
                    "item_total": len(ids),
                    "group_total": len(ids),
                    "total_unit": "item",
                    "has_next": False,
                }
            ],
        }
        for query in catalog.queries
    ]
    return ReplayCapture.model_validate(value)


def amended(captured, mutation):
    value = captured.model_dump(mode="json")
    mutation(value)
    return ReplayCapture.model_validate(value)


def test_paired_replay_reports_ranking_difference_without_inventing_relevance_pass():
    catalog = dataset()
    protocol = plan(catalog)
    incumbent = capture(catalog, protocol)
    candidate = capture(catalog, protocol, ["b", "a"])
    report = paired_report(catalog, protocol, incumbent, candidate)
    assert report["severe_defect_count"] == 0
    assert all(not row["ordered_ids_equal"] for row in report["ranking_differences"])
    assert report["relevance"]["status"] == "open"
    assert report["release_ready"] is False
    assert paired_report(catalog, protocol, incumbent, candidate) == report


def test_capture_cannot_cross_scope_plan_or_catalog_context():
    catalog = dataset()
    protocol = plan(catalog)
    captured = capture(catalog, protocol)
    for mutation in (
        lambda value: value["ranking"].update(tenant_id="foreign-tenant"),
        lambda value: value["ranking"].update(context_sha256="sha256:" + "0" * 64),
        lambda value: value.update(plan_sha256="sha256:" + "0" * 64),
        lambda value: value.update(freshness_context="different-stock-snapshot"),
        lambda value: value.update(eligibility_revision="different-eligibility"),
    ):
        with pytest.raises(ValueError):
            validate_capture(catalog, protocol, amended(captured, mutation))


def test_error_is_distinct_from_valid_empty_and_remains_a_severe_observation():
    catalog = dataset()
    protocol = plan(catalog)
    empty = capture(catalog, protocol, [])
    value = empty.model_dump(mode="json")
    value["ranking"]["queries"][0].update(
        status="error", exhausted=False, error="dependency_unavailable"
    )
    value["surfaces"][0].update(
        status="error", pages=[], null_result=True, error_code="dependency_unavailable"
    )
    failed = ReplayCapture.model_validate(value)
    report = paired_report(catalog, protocol, empty, failed)
    first = report["severe_defects"][0]
    assert "failure_or_empty_mapping" in first["parity"]
    assert "unexpected_result_status" in first["defects"]["candidate"]
    assert report["severe_defect_count"] == 1


def test_hydration_order_totals_and_context_release_are_checked_independently():
    catalog = dataset()
    protocol = plan(catalog)
    incumbent = capture(catalog, protocol)
    value = incumbent.model_dump(mode="json")
    value["surfaces"][0]["context_released"] = False
    value["surfaces"][0]["pages"][0].update(hydrated_ids=["b", "a"], group_total=1)
    candidate = ReplayCapture.model_validate(value)
    defect = paired_report(catalog, protocol, incumbent, candidate)["severe_defects"][0]
    assert "context_not_released" in defect["defects"]["candidate"]
    assert "hydration_order_or_membership" in defect["defects"]["candidate"]
    assert "totals_or_count_unit" in defect["parity"]


def test_declared_explicit_sort_requires_order_parity():
    catalog = dataset()
    value = plan(catalog).model_dump(mode="json")
    value["queries"][0]["sort"] = "price_ascending"
    protocol = ReplayPlan.model_validate(value)
    incumbent = capture(catalog, protocol)
    candidate = capture(catalog, protocol, ["b", "a"])
    for captured in (incumbent, candidate):
        captured.surfaces[0].sort_applied = "price_ascending"
    report = paired_report(catalog, protocol, incumbent, candidate)
    assert report["severe_defects"][0]["parity"] == ["explicit_sort_order"]


def test_facet_count_units_and_protected_identifiers_cannot_be_silently_dropped():
    catalog = dataset()
    value = plan(catalog).model_dump(mode="json")
    value["queries"][0].update(protected_identifiers=["sku:A15"], requested_facets=["brand"])
    protocol = ReplayPlan.model_validate(value)
    incumbent = capture(catalog, protocol)
    left = incumbent.model_dump(mode="json")
    left["surfaces"][0]["protected_identifiers_applied"] = ["sku:A15"]
    left["surfaces"][0]["pages"][0]["facets"] = [
        {"name": "brand", "count_unit": "item", "buckets": {"x": 2}}
    ]
    incumbent = ReplayCapture.model_validate(left)
    right = copy.deepcopy(left)
    right["surfaces"][0]["protected_identifiers_applied"] = []
    right["surfaces"][0]["pages"][0]["facets"][0]["count_unit"] = "group"
    candidate = ReplayCapture.model_validate(right)
    defects = paired_report(catalog, protocol, incumbent, candidate)["severe_defects"][0]
    assert defects["defects"]["candidate"] == ["protected_identifier_not_applied"]
    assert defects["parity"] == ["facet_values_or_counts"]


def test_unexecuted_template_and_inconsistent_traversal_cannot_be_scored():
    catalog = dataset()
    protocol = plan(catalog)
    with pytest.raises(ValueError, match="unexecuted"):
        validate_capture(catalog, protocol, capture_template(catalog, protocol))
    original = capture(catalog, protocol)
    value = original.model_dump(mode="json")
    value["surfaces"][0]["pages"][0]["has_next"] = True
    with pytest.raises(ValueError, match="exhaustion"):
        validate_capture(catalog, protocol, ReplayCapture.model_validate(value))
    value = protocol.model_dump(mode="json")
    value["max_pages"] = 1
    with pytest.raises(ValidationError, match="page bound"):
        ReplayPlan.model_validate(value)


def test_claimed_exhaustion_does_not_hide_remaining_caller_results():
    catalog = dataset()
    protocol = plan(catalog)
    incumbent = capture(catalog, protocol)
    value = incumbent.model_dump(mode="json")
    value["surfaces"][0]["pages"][0]["item_total"] = 3
    candidate = ReplayCapture.model_validate(value)
    report = paired_report(catalog, protocol, incumbent, candidate)
    assert "premature_exhaustion" in report["severe_defects"][0]["defects"]["candidate"]


def test_cli_preserves_old_outputs_and_exports_existing_review_format(tmp_path):
    catalog = dataset()
    protocol = plan(catalog)
    captured = capture(catalog, protocol)
    files = {}
    for name, value in (("dataset", catalog), ("plan", protocol), ("capture", captured)):
        files[name] = tmp_path / (name + ".json")
        files[name].write_text(value.model_dump_json())
    output = tmp_path / "native-run.json"
    args = [
        "export-ranking",
        str(files["dataset"]),
        str(files["plan"]),
        str(files["capture"]),
        "--output",
        str(output),
    ]
    assert main(args) == 0
    assert json.loads(output.read_text())["context_sha256"] == context_digest(catalog)
    assert main(args) == 2
    report = tmp_path / "report.json"
    assert (
        main(
            [
                "compare",
                str(files["dataset"]),
                str(files["plan"]),
                str(files["capture"]),
                str(files["capture"]),
                "--output",
                str(report),
            ]
        )
        == 0
    )
    assert json.loads(report.read_text())["plan_sha256"] == digest(protocol)


def test_scripted_capture_is_labeled_synthetic_and_cannot_replace_approved_data():
    catalog = dataset()
    protocol = plan(catalog)
    source = capture(catalog, protocol)
    script = ScriptedProvider(
        adapter_revision="fixture-adapter-1",
        engine="synthetic-script",
        engine_revision="fixture-1",
        configuration_revision="fixture-policy-1",
        index_generation="fixture-snapshot-1",
        surfaces=source.surfaces,
    )
    captured = scripted_capture(catalog, protocol, script, "scripted-run-1")
    assert captured.capture_method == "synthetic_stub"
    assert captured.ranking.queries[0].item_ids == ["a", "b"]
    assert protocol.noninferiority_margin is None
    approved = Dataset.model_validate(
        catalog.model_dump(mode="json") | {"origin": "approved_catalog"}
    )
    with pytest.raises(ValueError, match="restricted to synthetic"):
        scripted_capture(approved, protocol, script, "invalid-run")
