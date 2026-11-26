"""Record bounded search explanation facts on the existing request span."""

from opentelemetry import trace

from search_platform.contracts.contextual_facets import SearchExplanation


def record(explanation: SearchExplanation) -> None:
    span = trace.get_current_span()
    if not span.is_recording():
        return
    span.set_attributes(
        {
            "search.explanation.version": explanation.version,
            "search.explanation.text_mode": explanation.text_mode,
            "search.explanation.text_role": explanation.text_role,
            "search.explanation.aliases_applied": explanation.aliases_applied,
            "search.explanation.analyzed_matching": explanation.analyzed_matching,
            "search.explanation.protected_identifiers": explanation.protected_identifiers,
            "search.explanation.structured_filters": explanation.structured_filters,
            "search.explanation.category_scope": explanation.category_scope,
            "search.explanation.outcome": explanation.outcome,
            "search.explanation.correction_reason": explanation.correction_reason,
        }
    )
