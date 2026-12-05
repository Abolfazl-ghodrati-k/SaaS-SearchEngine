"""Descriptive synthetic A/A reconciliation; no live statistical approval or margins.

The caller supplies retained audit records for one trusted tenant/source and one
experiment. Allocation denominators are unique eligible sessions. Response
missingness uses every first-search attempt, including failed and unknown
responses. Retries, pages and shadow records cannot enlarge those denominators.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, field_validator

from search_platform.routing.contracts import Contract, Decision, ExperimentId, ScopeId

MAX_ANALYSIS_RECORDS = 100000


class RoutingOutcome(Contract):
    tenant_id: ScopeId
    source_id: ScopeId
    request_id: UUID
    response_status: Annotated[int, Field(strict=True, ge=100, le=599)]
    observed_at: AwareDatetime
    shadow: StrictBool = False

    @field_validator("observed_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class RoutingEvent(Contract):
    """Authenticated retained measurement metadata, joined by the analysis caller.

    The experiment/variant fields come from the measurement registry's signed
    pilot/variant binding. This model does not authenticate client assertions.
    Search-reference and eligible-results tokens differ and are never compared.
    """

    event_id: UUID
    tenant_id: ScopeId
    source_id: ScopeId
    request_id: UUID
    session_id: UUID
    experiment_id: ExperimentId
    variant: Literal["control", "treatment"]
    occurred_at: AwareDatetime
    observed_at: AwareDatetime
    shadow: StrictBool = False

    @field_validator("occurred_at", "observed_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ArmSummary:
    """Assignment/event fractions use sessions; response fractions use search attempts."""

    assignments: int
    search_attempts: int
    responses_succeeded: int
    responses_redirected: int
    responses_informational: int
    responses_failed: int
    responses_unknown: int
    response_missing_fraction: float
    assignments_with_events: int
    event_missing_fraction: float


@dataclass(frozen=True)
class AAReport:
    tenant_id: str | None
    source_id: str | None
    experiment_id: str | None
    eligible_assignments: int
    eligible_search_attempts: int
    excluded_assignments: int
    excluded_search_attempts: int
    # Number of first-search attempts excluded as bots, rather than allocated units.
    bot_exclusions: int
    control: ArmSummary
    treatment: ArmSummary
    expected_treatment_bps: int
    observed_treatment_bps: float | None
    allocation_deviation_bps: float | None
    sample_ratio_pearson: float | None
    all_eligible_use_incumbent: bool
    response_missing_fraction_difference: float
    event_missing_fraction_difference: float
    duplicate_decisions: int
    continuation_decisions: int
    unmatched_outcomes: int
    duplicate_outcomes: int
    conflicting_outcomes: int
    shadow_outcomes: int
    future_outcomes: int
    matched_events: int
    unmatched_events: int
    duplicate_events: int
    shadow_events: int
    future_events: int
    delayed_events: int
    statistical_conclusion: Literal["descriptive_only"] = "descriptive_only"


def _same_assignment(left: Decision, right: Decision) -> bool:
    fields = (
        "request_id",
        "journey_id",
        "tenant_id",
        "source_id",
        "session_id",
        "experiment_id",
        "revision",
        "arm",
        "target",
        "bucket",
        "eligible",
        "created_at",
        "expires_at",
    )
    return all(getattr(left, field) == getattr(right, field) for field in fields)


def reconcile(
    decisions: Iterable[Decision],
    outcomes: Iterable[RoutingOutcome],
    *,
    candidate_bps: int,
    as_of: datetime,
    events: Iterable[RoutingEvent] = (),
    delay_seconds: int = 60,
) -> AAReport:
    """Reconcile bounded retained records deterministically without success filtering.

    Pearson's allocation statistic characterizes the supplied sample only. It is
    not a test result, a preregistered margin, a stopping rule or live approval.
    Outcomes/events observed after ``as_of`` and events occurring after it stay
    outside that snapshot. A later snapshot can match delayed outcomes without
    changing its assignment count.
    Accepted measurement clock skew is preserved; only positive receipt delays
    above the threshold count as delayed events. No automatic decision is made.
    """
    if type(candidate_bps) is not int or not 0 <= candidate_bps <= 10000:
        raise ValueError("Allocation must be integer basis points")
    if type(delay_seconds) is not int or not 0 <= delay_seconds <= 86400:
        raise ValueError("The delayed-event threshold must be bounded")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("Analysis snapshot must include a UTC offset")
    by_request: dict[UUID, Decision] = {}
    experiment_id: str | None = None
    scope: tuple[str, str] | None = None
    duplicate_decisions = 0
    for index, decision in enumerate(decisions):
        if index >= MAX_ANALYSIS_RECORDS:
            raise ValueError("Routing analysis record budget exceeded")
        if decision.created_at > as_of:
            raise ValueError("Routing decisions must exist by the analysis snapshot")
        decision_scope = (decision.tenant_id, decision.source_id)
        if scope is not None and decision_scope != scope:
            raise ValueError("Reconcile one authenticated tenant/source scope at a time")
        scope = decision_scope
        if experiment_id is not None and decision.experiment_id != experiment_id:
            raise ValueError("Reconcile one experiment at a time")
        experiment_id = decision.experiment_id
        previous = by_request.get(decision.request_id)
        if previous is not None:
            duplicate_decisions += 1
            if not _same_assignment(previous, decision):
                raise ValueError("Conflicting retained routing decision provenance")
            continue
        by_request[decision.request_id] = decision

    first = {
        request_id: decision
        for request_id, decision in by_request.items()
        if decision.journey_id == request_id
    }
    continuations = len(by_request) - len(first)
    for decision in by_request.values():
        journey = first.get(decision.journey_id)
        if decision.request_id != decision.journey_id and (
            journey is None
            or (
                decision.arm,
                decision.target,
                decision.eligible,
                decision.bucket,
                decision.session_id,
            )
            != (journey.arm, journey.target, journey.eligible, journey.bucket, journey.session_id)
        ):
            raise ValueError("Continuation does not match its retained first-search assignment")
    eligible = {request_id: decision for request_id, decision in first.items() if decision.eligible}
    units: dict[UUID, Decision] = {}
    for decision in eligible.values():
        previous_unit = units.get(decision.session_id)
        if previous_unit is not None and (decision.arm, decision.target, decision.bucket) != (
            previous_unit.arm,
            previous_unit.target,
            previous_unit.bucket,
        ):
            raise ValueError("A retained session has conflicting routing assignments")
        units[decision.session_id] = decision

    statuses: dict[UUID, int] = {}
    conflicting: set[UUID] = set()
    unmatched_outcomes = duplicate_outcomes = shadow_outcomes = future_outcomes = 0
    for index, outcome in enumerate(outcomes):
        if index >= MAX_ANALYSIS_RECORDS:
            raise ValueError("Routing analysis record budget exceeded")
        if scope != (outcome.tenant_id, outcome.source_id):
            raise ValueError("Outcome belongs to a different authenticated scope")
        if outcome.shadow:
            shadow_outcomes += 1
            continue
        if outcome.observed_at > as_of:
            future_outcomes += 1
            continue
        outcome_decision = eligible.get(outcome.request_id)
        if outcome_decision is None or outcome.observed_at < outcome_decision.created_at:
            unmatched_outcomes += 1
            continue
        if outcome.request_id in statuses:
            duplicate_outcomes += 1
            if statuses[outcome.request_id] != outcome.response_status:
                conflicting.add(outcome.request_id)
        else:
            statuses[outcome.request_id] = outcome.response_status

    with_events: set[UUID] = set()
    seen_events: dict[UUID, RoutingEvent] = {}
    matched_events = unmatched_events = duplicate_events = shadow_events = future_events = 0
    delayed_events = 0
    for index, event in enumerate(events):
        if index >= MAX_ANALYSIS_RECORDS:
            raise ValueError("Routing analysis record budget exceeded")
        if scope != (event.tenant_id, event.source_id):
            raise ValueError("Event belongs to a different authenticated scope")
        if event.shadow:
            shadow_events += 1
            continue
        if event.observed_at > as_of or event.occurred_at > as_of:
            future_events += 1
            continue
        previous_event = seen_events.get(event.event_id)
        if previous_event is not None:
            duplicate_events += 1
            if previous_event != event:
                raise ValueError("Conflicting retained measurement event provenance")
            continue
        seen_events[event.event_id] = event
        event_decision = by_request.get(event.request_id)
        if (
            event_decision is None
            or event_decision.journey_id not in eligible
            or event.session_id != event_decision.session_id
            or event.experiment_id != event_decision.experiment_id
            or event.variant != event_decision.arm
        ):
            unmatched_events += 1
            continue
        matched_events += 1
        with_events.add(event_decision.session_id)
        if (event.observed_at - event.occurred_at).total_seconds() > delay_seconds:
            delayed_events += 1

    def arm_summary(arm: Literal["control", "treatment"]) -> ArmSummary:
        assigned = [session_id for session_id, decision in units.items() if decision.arm == arm]
        attempts = [request_id for request_id, decision in eligible.items() if decision.arm == arm]
        known = [
            statuses[request_id]
            for request_id in attempts
            if request_id in statuses and request_id not in conflicting
        ]
        failed = sum(status >= 400 for status in known)
        succeeded = sum(200 <= status < 300 for status in known)
        redirected = sum(300 <= status < 400 for status in known)
        informational = sum(status < 200 for status in known)
        unknown = len(attempts) - len(known)
        event_count = sum(session_id in with_events for session_id in assigned)
        return ArmSummary(
            assignments=len(assigned),
            search_attempts=len(attempts),
            responses_succeeded=succeeded,
            responses_redirected=redirected,
            responses_informational=informational,
            responses_failed=failed,
            responses_unknown=unknown,
            response_missing_fraction=unknown / len(attempts) if attempts else 0.0,
            assignments_with_events=event_count,
            event_missing_fraction=(len(assigned) - event_count) / len(assigned)
            if assigned
            else 0.0,
        )

    control = arm_summary("control")
    treatment = arm_summary("treatment")
    total = len(units)
    excluded = [decision for decision in first.values() if not decision.eligible]
    excluded_units = {decision.session_id for decision in excluded} - set(units)
    observed = treatment.assignments * 10000 / total if total else None
    expected_treatment = total * candidate_bps / 10000
    expected_control = total - expected_treatment
    pearson = None
    if expected_treatment > 0 and expected_control > 0:
        pearson = (treatment.assignments - expected_treatment) ** 2 / expected_treatment + (
            control.assignments - expected_control
        ) ** 2 / expected_control
    return AAReport(
        tenant_id=scope[0] if scope is not None else None,
        source_id=scope[1] if scope is not None else None,
        experiment_id=experiment_id,
        eligible_assignments=total,
        eligible_search_attempts=len(eligible),
        excluded_assignments=len(excluded_units),
        excluded_search_attempts=len(excluded),
        bot_exclusions=sum(decision.reason == "bot" for decision in first.values()),
        control=control,
        treatment=treatment,
        expected_treatment_bps=candidate_bps,
        observed_treatment_bps=observed,
        allocation_deviation_bps=observed - candidate_bps if observed is not None else None,
        sample_ratio_pearson=pearson,
        all_eligible_use_incumbent=all(
            decision.target == "incumbent" for decision in eligible.values()
        ),
        response_missing_fraction_difference=(
            treatment.response_missing_fraction - control.response_missing_fraction
        ),
        event_missing_fraction_difference=(
            treatment.event_missing_fraction - control.event_missing_fraction
        ),
        duplicate_decisions=duplicate_decisions,
        continuation_decisions=continuations,
        unmatched_outcomes=unmatched_outcomes,
        duplicate_outcomes=duplicate_outcomes,
        conflicting_outcomes=len(conflicting),
        shadow_outcomes=shadow_outcomes,
        future_outcomes=future_outcomes,
        matched_events=matched_events,
        unmatched_events=unmatched_events,
        duplicate_events=duplicate_events,
        shadow_events=shadow_events,
        future_events=future_events,
        delayed_events=delayed_events,
    )
