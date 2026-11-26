"""Search explanation spans contain only closed, low-cardinality evidence."""

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from search_platform.contracts.contextual_facets import SearchExplanation
from search_platform.search.explanation_diagnostics import record


def test_search_explanation_attributes_on_current_span():
    explanation = SearchExplanation(
        text_mode="any_words",
        text_role="eligibility",
        analyzed_matching=True,
        aliases_applied=False,
        protected_identifiers=False,
        structured_filters=True,
        category_scope=True,
        outcome="empty",
        correction_reason="ambiguous",
    )
    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    try:
        with provider.get_tracer(__name__).start_as_current_span("http.request"):
            record(explanation)

        (span,) = exporter.get_finished_spans()
        assert span.attributes == {
            "search.explanation.version": "1.0",
            "search.explanation.text_mode": "any_words",
            "search.explanation.text_role": "eligibility",
            "search.explanation.aliases_applied": False,
            "search.explanation.analyzed_matching": True,
            "search.explanation.protected_identifiers": False,
            "search.explanation.structured_filters": True,
            "search.explanation.category_scope": True,
            "search.explanation.outcome": "empty",
            "search.explanation.correction_reason": "ambiguous",
        }
        assert not span.events
    finally:
        provider.shutdown()
