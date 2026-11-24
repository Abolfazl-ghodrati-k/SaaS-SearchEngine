"""Explain bounded preview evidence without inferring identifier equivalence."""

import re
from typing import Any

from search_platform.contracts.search_tuning import AliasPreview
from search_platform.search.normalization import normalize_query_text


def diagnostics(
    request: AliasPreview, state: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    applied = request.rule.id in state["applied_rule_ids"]
    warnings = []
    if not applied:
        warnings.append("The candidate alias did not apply to this query.")
    if request.protected_identifiers:
        warnings.append("Declared identifiers remain exact in both searches.")
    if request.filters:
        warnings.append("Structured filters remain unchanged in both searches.")
    if any(
        any(c.isnumeric() for c in token) or any(c in "_-/.:\\" for c in token)
        for token in re.findall(r"\S+", request.q)
    ):
        warnings.append("Words inside model or code tokens are not rewritten.")
    negative_check = None
    if request.mode == "negative":
        negative_check = "unchanged" if result["before"] == result["after"] else "changed"
        warnings.append(
            "This check compares totals and the displayed sample, not every matching product."
        )
    return {
        "mode": request.mode,
        "candidate_applied": applied,
        "original_query": normalize_query_text(request.q),
        "expanded_queries": state["expanded_queries"],
        "protected_identifiers": [value.model_dump() for value in request.protected_identifiers],
        "preserved_filter_count": len(request.filters),
        "negative_check": negative_check,
        "warnings": warnings,
    }
