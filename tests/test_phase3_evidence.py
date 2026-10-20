"""Protect complete-operation gates from accidental success-only filtering."""

from qualification.kafka.phase3_analyze import cohort


def sample(milliseconds, **changes):
    return {"operation_ms": milliseconds, "status": 200, "expected_matches": 5000, **changes}


def test_frozen_gates_are_strict_and_keep_failed_release_in_latency():
    assert cohort([sample(399.9)])["passed"]
    assert not cohort([sample(400)])["passed"]
    result = cohort([sample(10) for _ in range(99)] + [sample(900, release_failure=503)])
    assert result["success_fraction"] == 0.99
    assert result["operation_ms"]["p99"] == 10
    assert result["operation_ms"]["max"] == 900
    assert result["violations"][0]["release_failure"] == 503
    assert not cohort([sample(10, violation="Foreign generation")])["passed"]
    assert not cohort([])["passed"]


def test_rare_tail_and_non_http_failure_are_not_dropped():
    result = cohort([sample(10) for _ in range(98)] + [sample(800), sample(900)])
    assert result["operation_ms"]["p95"] == 10
    assert result["operation_ms"]["p99"] == 800
    assert not result["passed"]
    assert not cohort([sample(10, error="ReadTimeout")])["passed"]
