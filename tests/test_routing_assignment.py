"""Routing contract, stable assignment and retained synthetic A/A fixtures.

Authored by Codex; execution and qualification belong to Gemini.
"""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import SecretStr, ValidationError

from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.routing.analysis import RoutingEvent, RoutingOutcome, reconcile
from search_platform.routing.assignment import decide, stable_bucket
from search_platform.routing.contracts import (
    MAX_RESPONSE_BYTES,
    AdapterResponse,
    Decision,
    Policy,
    RoutedResponse,
    RouteInput,
)

NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
KEY = SecretStr("synthetic-assignment-key-32-bytes-minimum")
SCOPE = {"tenant_id": "synthetic-tenant", "source_id": "synthetic-source"}


def request(number: int, **changes: object) -> RouteInput:
    values: dict[str, object] = {
        "request_id": UUID(int=number),
        "session_id": UUID(int=number + 10000),
        "idempotency_key": SecretStr(f"synthetic-{number:08d}"),
        "search": ContextualFirst(q="private synthetic query"),
    }
    values.update(changes)
    return RouteInput.model_validate(values)


def policy(**changes: object) -> Policy:
    values: dict[str, object] = {
        "revision": 1,
        "experiment_id": "synthetic-aa",
        "enabled": True,
        "candidate_bps": 5000,
    }
    values.update(changes)
    return Policy.model_validate(values)


def assigned(number: int, *, treatment: bool = False, **changes: object) -> Decision:
    result = decide(
        policy(candidate_bps=10000 if treatment else 0),
        request(number),
        secret=KEY,
        now=NOW,
        **SCOPE,
    )
    return result.model_copy(update=changes)


def outcome(number: int, status: int = 200, **changes: object) -> RoutingOutcome:
    values: dict[str, object] = {
        **SCOPE,
        "request_id": UUID(int=number),
        "response_status": status,
        "observed_at": NOW + timedelta(seconds=1),
    }
    values.update(changes)
    return RoutingOutcome.model_validate(values)


def event(
    number: int, event_number: int, *, treatment: bool = False, **changes: object
) -> RoutingEvent:
    values: dict[str, object] = {
        **SCOPE,
        "event_id": UUID(int=event_number),
        "request_id": UUID(int=number),
        "session_id": UUID(int=number + 10000),
        "experiment_id": "synthetic-aa",
        "variant": "treatment" if treatment else "control",
        "occurred_at": NOW + timedelta(seconds=2),
        "observed_at": NOW + timedelta(seconds=3),
    }
    values.update(changes)
    return RoutingEvent.model_validate(values)


@pytest.mark.parametrize(
    "changes",
    [
        {"revision": 0},
        {"revision": True},
        {"experiment_id": "x" * 65},
        {"experiment_id": "not a safe experiment"},
        {"enabled": "false"},
        {"mode": "live"},
        {"candidate_bps": -1},
        {"candidate_bps": 10001},
        {"candidate_bps": True},
        {"session_seconds": 59},
        {"session_seconds": 86401},
        {"retention_days": 0},
        {"retention_days": 31},
        {"unknown": "field"},
    ],
)
def test_policy_is_bounded_and_rejects_coercions(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        policy(**changes)


def test_policy_defaults_to_disabled_and_accepts_boundary_values() -> None:
    default = Policy(revision=1, experiment_id="synthetic-aa")
    assert default.enabled is False
    assert default.mode == "aa"
    assert default.candidate_bps == 0
    assert policy(session_seconds=60, retention_days=1).session_seconds == 60
    assert policy(session_seconds=86400, retention_days=30).retention_days == 30


@pytest.mark.parametrize("key", ["x7Qz", "invalid key", "invalid\nkey", "الفبای-خصوصی"])
def test_paid_retry_key_rejects_invalid_header_values_without_echoing(key: str) -> None:
    with pytest.raises(ValidationError) as error:
        request(1, idempotency_key=key)
    assert key not in str(error.value)


def test_request_requires_exact_first_and_continuation_shape_and_hides_private_inputs() -> None:
    first = request(1)
    assert first.journey_id is None
    assert "private synthetic query" not in repr(first)
    assert first.idempotency_key.get_secret_value() not in repr(first)
    with pytest.raises(ValidationError):
        request(1, journey_id=UUID(int=99))
    with pytest.raises(ValidationError):
        request(1, search=ContextualCursor(cursor="opaque-private-cursor"))
    assert (
        request(
            2, journey_id=first.request_id, search=ContextualCursor(cursor="opaque-private-cursor")
        ).journey_id
        == first.request_id
    )


def test_hmac_assignments_repeat_and_bind_tenant_source_experiment_and_secret() -> None:
    sessions = [UUID(int=index) for index in range(1, 129)]
    baseline = [stable_bucket(KEY, "tenant-a", "source-a", "aa", session) for session in sessions]
    assert baseline == [
        stable_bucket(KEY, "tenant-a", "source-a", "aa", session) for session in sessions
    ]
    assert all(0 <= bucket < 10000 for bucket in baseline)
    assert baseline != [
        stable_bucket(KEY, "tenant-b", "source-a", "aa", session) for session in sessions
    ]
    assert baseline != [
        stable_bucket(KEY, "tenant-a", "source-b", "aa", session) for session in sessions
    ]
    assert baseline != [
        stable_bucket(KEY, "tenant-a", "source-a", "ab", session) for session in sessions
    ]
    assert baseline != [
        stable_bucket(
            b"another-synthetic-key-at-least-32-bytes", "tenant-a", "source-a", "aa", session
        )
        for session in sessions
    ]


def test_policy_revision_and_request_identity_do_not_reshuffle_session_bucket() -> None:
    first = decide(policy(), request(1), secret=KEY, now=NOW, **SCOPE)
    later = decide(
        policy(revision=2),
        request(2, session_id=request(1).session_id),
        secret=KEY,
        now=NOW,
        **SCOPE,
    )
    assert first.bucket == later.bucket
    assert first.arm == later.arm
    assert later.revision == 2
    assert later.journey_id == later.request_id
    assert KEY.get_secret_value() not in repr(first)
    assert "private synthetic query" not in str(first.model_dump())


@pytest.mark.parametrize(
    ("changes", "enabled", "reason"),
    [
        ({}, False, "disabled"),
        ({"bot": True}, True, "bot"),
        ({"eligible": False}, True, "ineligible"),
    ],
)
def test_disabled_bot_and_ineligible_requests_do_not_need_assignment_secrets(
    changes: dict[str, object],
    enabled: bool,
    reason: str,
) -> None:
    result = decide(
        policy(),
        request(1, **changes),
        secret=None,
        now=NOW,
        enabled=enabled,
        **SCOPE,
    )
    assert (result.arm, result.target, result.bucket, result.eligible, result.reason) == (
        "excluded",
        "incumbent",
        None,
        False,
        reason,
    )


def test_default_policy_never_assigns_candidate_and_aa_treatment_uses_incumbent() -> None:
    disabled = decide(
        Policy(revision=1, experiment_id="synthetic-aa"),
        request(1),
        secret=None,
        now=NOW,
        **SCOPE,
    )
    assert disabled.reason == "disabled"
    aa = decide(policy(candidate_bps=10000), request(1), secret=KEY, now=NOW, **SCOPE)
    assert (aa.arm, aa.target) == ("treatment", "incumbent")
    candidate = decide(
        policy(candidate_bps=10000, mode="candidate"),
        request(1),
        secret=KEY,
        now=NOW,
        **SCOPE,
    )
    assert (candidate.arm, candidate.target) == ("treatment", "candidate")
    control = decide(policy(candidate_bps=0), request(1), secret=KEY, now=NOW, **SCOPE)
    assert (control.arm, control.target) == ("control", "incumbent")


def test_missing_secret_and_unresolved_continuation_fail_with_safe_errors() -> None:
    with pytest.raises(AcceptanceError) as missing:
        decide(policy(), request(1), secret=None, now=NOW, **SCOPE)
    assert missing.value.error.code == "ROUTING_ASSIGNMENT_UNAVAILABLE"
    with pytest.raises(AcceptanceError) as short:
        stable_bucket(SecretStr("short-sensitive-key"), "tenant", "source", "aa", UUID(int=1))
    assert "short-sensitive-key" not in str(short.value)
    with pytest.raises(AcceptanceError) as cursor:
        decide(
            policy(),
            request(2, search=ContextualCursor(cursor="opaque"), journey_id=UUID(int=1)),
            secret=KEY,
            now=NOW,
            **SCOPE,
        )
    assert cursor.value.error.code == "ROUTING_JOURNEY_REQUIRED"


def test_decision_is_immutable_aware_and_session_bounded() -> None:
    result = assigned(1)
    assert result.expires_at - result.created_at == timedelta(hours=1)
    with pytest.raises(ValidationError):
        result.target = "candidate"  # type: ignore[misc]
    values = result.model_dump()
    values["created_at"] = NOW.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        Decision.model_validate(values)
    values["created_at"] = NOW
    values["expires_at"] = NOW
    with pytest.raises(ValidationError):
        Decision.model_validate(values)


def test_adapter_response_preserves_bytes_headers_status_and_original_model_identity() -> None:
    body = b'{ "items" : [], "opaque" : "\\u06cc" }\n'
    response = AdapterResponse(
        status_code=503,
        body=body,
        headers=(
            ("Content-Type", "application/json"),
            ("Set-Cookie", "a=1"),
            ("Set-Cookie", "b=2"),
        ),
    )
    routed = RoutedResponse(response=response, decision=assigned(1))
    assert routed.response is response
    assert routed.response.body is body
    assert routed.response.status_code == 503
    assert routed.response.headers == response.headers
    assert routed.observer_recorded is False
    assert body.decode() not in repr(response)


def test_adapter_response_preserves_native_max_body_and_signed_reference_header() -> None:
    body = b"x" * MAX_RESPONSE_BYTES
    reference = "x" * 8192
    response = AdapterResponse(
        status_code=200,
        body=body,
        headers=(("X-Search-Results-Reference", reference), ("Content-Type", "application/json")),
    )
    assert response.body is body
    assert response.headers[0][1] == reference


@pytest.mark.parametrize(
    "changes",
    [
        {"status_code": 99},
        {"status_code": 600},
        {"status_code": True},
        {"body": "not bytes"},
        {"body": b"x" * (MAX_RESPONSE_BYTES + 1)},
        {"headers": (("bad:name", "value"),)},
        {"headers": (("Safe", "unsafe\r\nInjected: 1"),)},
        {"headers": (("Safe", "x" * 8193),)},
        {"headers": tuple(("Safe", "value") for _ in range(65))},
    ],
)
def test_adapter_response_rejects_unbounded_or_invalid_http_fields(
    changes: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        AdapterResponse.model_validate({"status_code": 200, "body": b"{}", **changes})


def test_synthetic_aa_keeps_failed_and_unknown_responses_in_assignment_denominator() -> None:
    decisions = [assigned(1), assigned(2), assigned(3, treatment=True), assigned(4, treatment=True)]
    report = reconcile(
        decisions,
        [outcome(1), outcome(2, 503), outcome(3, 500)],
        candidate_bps=5000,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.eligible_assignments == 4
    assert (report.control.assignments, report.treatment.assignments) == (2, 2)
    assert (report.control.responses_succeeded, report.control.responses_failed) == (1, 1)
    assert (report.treatment.responses_failed, report.treatment.responses_unknown) == (1, 1)
    assert report.observed_treatment_bps == 5000
    assert report.sample_ratio_pearson == 0
    assert report.response_missing_fraction_difference == 0.5
    assert report.statistical_conclusion == "descriptive_only"
    assert report.all_eligible_use_incumbent is True


def test_repeat_first_searches_count_one_session_assignment_and_all_response_attempts() -> None:
    shared_session = UUID(int=10001)
    repeated = [
        decide(
            policy(candidate_bps=0),
            request(number, session_id=shared_session),
            secret=KEY,
            now=NOW,
            **SCOPE,
        )
        for number in (1, 2, 3)
    ]
    report = reconcile(
        [*repeated, assigned(4, treatment=True)],
        [outcome(1), outcome(2, 503), outcome(4)],
        events=[event(1, 11), event(2, 12, session_id=shared_session)],
        candidate_bps=5000,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.eligible_assignments == 2
    assert report.eligible_search_attempts == 4
    assert (report.control.assignments, report.control.search_attempts) == (1, 3)
    assert (report.treatment.assignments, report.treatment.search_attempts) == (1, 1)
    assert report.control.responses_succeeded == 1
    assert report.control.responses_failed == 1
    assert report.control.responses_unknown == 1
    assert report.control.response_missing_fraction == pytest.approx(1 / 3)
    assert report.control.assignments_with_events == 1
    assert report.matched_events == 2
    assert report.sample_ratio_pearson == 0


def test_repeated_session_with_conflicting_assignment_is_rejected() -> None:
    first = assigned(1)
    conflicting = decide(
        policy(candidate_bps=10000),
        request(2, session_id=first.session_id),
        secret=KEY,
        now=NOW,
        **SCOPE,
    )
    with pytest.raises(ValueError, match="session"):
        reconcile([first, conflicting], [], candidate_bps=5000, as_of=NOW + timedelta(minutes=5))


def test_retries_pages_exclusions_and_shadow_do_not_inflate_live_denominators() -> None:
    first = assigned(1)
    page = first.model_copy(update={"request_id": UUID(int=2), "reason": "continuation"})
    bot = decide(policy(), request(3, bot=True), secret=KEY, now=NOW, **SCOPE)
    excluded = decide(policy(), request(4, eligible=False), secret=KEY, now=NOW, **SCOPE)
    report = reconcile(
        [first, first.model_copy(update={"duplicate": True}), page, bot, excluded],
        [outcome(1), outcome(1), outcome(3), outcome(4, shadow=True)],
        candidate_bps=5000,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.eligible_assignments == 1
    assert report.excluded_assignments == 2
    assert report.bot_exclusions == 1
    assert report.duplicate_decisions == 1
    assert report.continuation_decisions == 1
    assert report.duplicate_outcomes == 1
    assert report.unmatched_outcomes == 1
    assert report.shadow_outcomes == 1


def test_delayed_verified_events_match_metadata_and_keep_shadow_and_mismatches_out() -> None:
    first = assigned(1, measurement_reference="search-reference-token")
    second = assigned(2, treatment=True)
    delayed = event(1, 11, observed_at=NOW + timedelta(minutes=2))
    events = [
        delayed,
        delayed,
        event(2, 12, treatment=True),
        event(1, 13, variant="treatment"),
        event(1, 14, session_id=UUID(int=987)),
        event(1, 15, experiment_id="different-experiment"),
        event(1, 16, shadow=True),
    ]
    report = reconcile(
        [first, second],
        [outcome(1), outcome(2)],
        events=events,
        candidate_bps=5000,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.matched_events == 2
    assert report.unmatched_events == 3
    assert report.duplicate_events == 1
    assert report.shadow_events == 1
    assert report.delayed_events == 1
    assert report.control.assignments_with_events == 1
    assert report.treatment.assignments_with_events == 1
    assert "search-reference-token" not in str(asdict(report))
    assert "measurement_reference" not in str(asdict(report))


def test_later_snapshot_matches_delayed_outcomes_without_changing_assignments() -> None:
    decisions = [assigned(1), assigned(2, treatment=True)]
    delayed_outcome = outcome(2, observed_at=NOW + timedelta(minutes=2))
    delayed_event = event(2, 12, treatment=True, observed_at=NOW + timedelta(minutes=2))
    early = reconcile(
        decisions,
        [outcome(1), delayed_outcome],
        events=[delayed_event],
        candidate_bps=5000,
        as_of=NOW + timedelta(seconds=30),
    )
    later = reconcile(
        decisions,
        [outcome(1), delayed_outcome],
        events=[delayed_event],
        candidate_bps=5000,
        as_of=NOW + timedelta(minutes=3),
    )
    assert early.eligible_assignments == later.eligible_assignments == 2
    assert early.treatment.responses_unknown == 1
    assert later.treatment.responses_unknown == 0
    assert early.future_outcomes == early.future_events == 1
    assert later.matched_events == later.delayed_events == 1


def test_retained_accepted_future_clock_skew_is_preserved_without_negative_delay() -> None:
    accepted = event(
        1,
        11,
        occurred_at=NOW + timedelta(minutes=4),
        observed_at=NOW + timedelta(minutes=1),
    )
    report = reconcile(
        [assigned(1)],
        [outcome(1)],
        events=[accepted],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.matched_events == 1
    assert report.delayed_events == 0


def test_accepted_registration_clock_skew_is_not_rejected_by_analysis() -> None:
    accepted = event(
        1,
        11,
        occurred_at=NOW - timedelta(milliseconds=500),
        observed_at=NOW + timedelta(seconds=1),
    )
    report = reconcile(
        [assigned(1)],
        [outcome(1)],
        events=[accepted],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.matched_events == 1


def test_conflicting_response_receipts_are_unknown_and_preserve_denominator() -> None:
    report = reconcile(
        [assigned(1)],
        [outcome(1), outcome(1, 500)],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.eligible_assignments == 1
    assert report.control.responses_unknown == 1
    assert report.conflicting_outcomes == 1
    assert report.sample_ratio_pearson is None


def test_all_http_status_classes_preserve_the_known_attempt_denominator() -> None:
    report = reconcile(
        [assigned(number) for number in range(1, 5)],
        [outcome(1, 101), outcome(2, 302), outcome(3, 204), outcome(4, 500)],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    assert report.control.search_attempts == 4
    assert report.control.responses_informational == 1
    assert report.control.responses_redirected == 1
    assert report.control.responses_succeeded == 1
    assert report.control.responses_failed == 1
    assert report.control.responses_unknown == 0


def test_duplicate_record_order_does_not_change_reconciliation() -> None:
    first = assigned(1)
    duplicate = first.model_copy(update={"duplicate": True, "reason": "retry"})
    forward = reconcile(
        [first, duplicate],
        [outcome(1)],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    reverse = reconcile(
        [duplicate, first],
        [outcome(1)],
        candidate_bps=0,
        as_of=NOW + timedelta(minutes=5),
    )
    assert forward == reverse
    assert forward.duplicate_decisions == 1
    assert forward.eligible_assignments == forward.eligible_search_attempts == 1


@pytest.mark.parametrize("record_type", ["decision", "outcome", "event"])
def test_analysis_rejects_cross_scope_records(record_type: str) -> None:
    decisions = [assigned(1)]
    outcomes = [outcome(1)]
    events = [event(1, 11)]
    if record_type == "decision":
        decisions.append(assigned(2, tenant_id="different-tenant"))
    elif record_type == "outcome":
        outcomes.append(outcome(2, source_id="different-source"))
    else:
        events.append(event(1, 12, tenant_id="different-tenant"))
    with pytest.raises(ValueError, match="scope"):
        reconcile(
            decisions, outcomes, events=events, candidate_bps=5000, as_of=NOW + timedelta(minutes=5)
        )


def test_analysis_is_order_independent_and_detects_non_aa_candidate_traffic() -> None:
    first = assigned(1)
    second = assigned(2, treatment=True, target="candidate")
    rows = [outcome(1), outcome(2, 503)]
    forward = reconcile([first, second], rows, candidate_bps=5000, as_of=NOW + timedelta(minutes=5))
    reverse = reconcile(
        [second, first], reversed(rows), candidate_bps=5000, as_of=NOW + timedelta(minutes=5)
    )
    assert forward == reverse
    assert forward.all_eligible_use_incumbent is False
