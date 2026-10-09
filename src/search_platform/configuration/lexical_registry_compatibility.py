"""Pure deterministic lexical registry compatibility policy version 1.0."""

from typing import Literal

from search_platform.contracts.lexical_registry import (
    DifferenceValue,
    LexicalRegistryCompatibilityDifference,
    NormalizedLexicalRegistry,
)

ALGORITHM_VERSION = "1.0"
Classification = Literal[
    "initial_configuration",
    "no_change",
    "query_compatible",
    "rebuild_required",
    "unsupported",
]
Impact = Literal["query_time", "index_contract", "unsupported"]


def _difference(
    dimension: Literal["schema", "surface", "field", "pagination", "tie_break", "grouping"],
    subject: str,
    attribute: str,
    baseline: DifferenceValue,
    target: DifferenceValue,
    impact: Impact,
) -> LexicalRegistryCompatibilityDifference:
    return LexicalRegistryCompatibilityDifference(
        dimension=dimension,
        subject=subject,
        attribute=attribute,
        baseline=baseline,
        target=target,
        impact=impact,
    )


def _initial(target: NormalizedLexicalRegistry) -> list[LexicalRegistryCompatibilityDifference]:
    differences = [
        _difference(
            "schema", "registry", "schema_version", None, target.schema_version, "index_contract"
        ),
        _difference("surface", "registry", "surface", None, target.surface, "index_contract"),
    ]
    differences.extend(
        _difference("field", field.name, "membership", None, "present", "index_contract")
        for field in target.fields
    )
    differences.extend(
        [
            _difference(
                "pagination", "registry", "mode", None, target.pagination.mode, "query_time"
            ),
            _difference(
                "pagination",
                "registry",
                "default_size",
                None,
                target.pagination.default_size,
                "query_time",
            ),
            _difference(
                "pagination",
                "registry",
                "maximum_size",
                None,
                target.pagination.maximum_size,
                "query_time",
            ),
            _difference(
                "tie_break",
                "registry",
                "deterministic_tie_break",
                None,
                target.deterministic_tie_break,
                "index_contract",
            ),
        ]
    )
    return differences


def compare(
    baseline: NormalizedLexicalRegistry | None,
    target: NormalizedLexicalRegistry,
) -> tuple[Classification, list[LexicalRegistryCompatibilityDifference]]:
    if baseline is None:
        initial_differences = _initial(target)
        initial_differences.sort(
            key=lambda value: (value.dimension, value.subject, value.attribute)
        )
        return "initial_configuration", initial_differences

    differences: list[LexicalRegistryCompatibilityDifference] = []
    if baseline.schema_version != target.schema_version:
        differences.append(
            _difference(
                "schema",
                "registry",
                "schema_version",
                baseline.schema_version,
                target.schema_version,
                "unsupported",
            )
        )
    if baseline.surface != target.surface:
        differences.append(
            _difference(
                "surface",
                "registry",
                "surface",
                baseline.surface,
                target.surface,
                "unsupported",
            )
        )
    if baseline.replicas != target.replicas:
        differences.append(
            _difference(
                "field", "index", "replicas", baseline.replicas, target.replicas, "index_contract"
            )
        )
    before_grouping = baseline.grouping.model_dump(mode="json") if baseline.grouping else None
    after_grouping = target.grouping.model_dump(mode="json") if target.grouping else None
    if before_grouping != after_grouping:
        import json

        differences.append(
            _difference(
                "grouping",
                "registry",
                "recipe",
                json.dumps(before_grouping, sort_keys=True),
                json.dumps(after_grouping, sort_keys=True),
                "index_contract",
            )
        )
    baseline_fields = {field.name: field for field in baseline.fields}
    target_fields = {field.name: field for field in target.fields}
    for name in sorted(set(baseline_fields) | set(target_fields)):
        before = baseline_fields.get(name)
        after = target_fields.get(name)
        if before is None or after is None:
            differences.append(
                _difference(
                    "field",
                    name,
                    "membership",
                    None if before is None else "present",
                    None if after is None else "present",
                    "index_contract",
                )
            )
            continue
        before_values = before.model_dump(mode="json")
        after_values = after.model_dump(mode="json")
        for attribute in (
            "path",
            "attribute_key",
            "attribute_unit",
            "attribute_scale",
            "type",
            "searchable",
            "lexical_mode",
            "weight",
            "filterable",
            "filter_operators",
            "facetable",
            "facet_bucket_limit",
            "sortable",
            "sort_directions",
        ):
            if before_values.get(attribute) == after_values.get(attribute):
                continue
            impact: Impact = (
                "query_time" if attribute in ("weight", "facet_bucket_limit") else "index_contract"
            )
            differences.append(
                _difference(
                    "field",
                    name,
                    attribute,
                    before_values.get(attribute),
                    after_values.get(attribute),
                    impact,
                )
            )
    before_pagination = baseline.pagination.model_dump(mode="json")
    after_pagination = target.pagination.model_dump(mode="json")
    for attribute in ("mode", "default_size", "maximum_size"):
        if before_pagination[attribute] != after_pagination[attribute]:
            differences.append(
                _difference(
                    "pagination",
                    "registry",
                    attribute,
                    before_pagination[attribute],
                    after_pagination[attribute],
                    "unsupported" if attribute == "mode" else "query_time",
                )
            )
    if baseline.deterministic_tie_break != target.deterministic_tie_break:
        differences.append(
            _difference(
                "tie_break",
                "registry",
                "deterministic_tie_break",
                baseline.deterministic_tie_break,
                target.deterministic_tie_break,
                "unsupported",
            )
        )
    differences.sort(key=lambda value: (value.dimension, value.subject, value.attribute))
    impacts = {difference.impact for difference in differences}
    if not differences:
        classification: Classification = "no_change"
    elif "unsupported" in impacts:
        classification = "unsupported"
    elif "index_contract" in impacts:
        classification = "rebuild_required"
    else:
        classification = "query_compatible"
    return classification, differences
