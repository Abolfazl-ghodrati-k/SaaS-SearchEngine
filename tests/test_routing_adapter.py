"""Authored adapter-path checks; Gemini owns execution and integration evidence."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.routing.adapter import PaidV2HTTPBackend, RoutingAdapter
from search_platform.routing.contracts import AdapterResponse, Decision, RouteInput
from search_platform.tenancy.authentication import Claims


def claims(**changes):
    values = {
        "sub": "owner",
        "tenant_id": "tenant-a",
        "source_id": "catalog",
        "credential_version": 1,
        "iat": 2000000000,
        "nbf": 2000000000,
        "exp": 2000000900,
    }
    return Claims.model_validate(values | changes)


def request(**changes):
    values = {
        "request_id": uuid4(),
        "session_id": uuid4(),
        "idempotency_key": SecretStr("opaque-paid-key"),
        "search": ContextualFirst(q="کفش", size=2),
    }
    return RouteInput.model_validate(values | changes)


def decision(value, **changes):
    now = datetime.now(timezone.utc)
    values = {
        "tenant_id": "tenant-a",
        "source_id": "catalog",
        "session_id": value.session_id,
        "request_id": value.request_id,
        "journey_id": value.journey_id or value.request_id,
        "experiment_id": "synthetic-routing",
        "revision": 1,
        "arm": "control",
        "target": "incumbent",
        "bucket": 42,
        "eligible": True,
        "reason": "control",
        "created_at": now,
        "expires_at": now + timedelta(minutes=5),
    }
    return Decision.model_validate(values | changes)


def repository(value):
    return SimpleNamespace(
        resolve=AsyncMock(return_value=value),
        finish=AsyncMock(),
        release_target=AsyncMock(return_value=value.target),
    )


def response(status=200):
    return AdapterResponse(
        status_code=status,
        body=b'{"items":[],"context":null,"next_cursor":null}',
        headers=(("X-Search-Cost-Rial", "32"), ("X-Idempotent-Replay", "false")),
    )


def test_default_disabled_commits_before_backend_and_preserves_exact_response():
    async def scenario():
        owner, value = claims(), request()
        chosen = decision(value, arm="excluded", bucket=None, reason="disabled", eligible=False)
        repo = repository(chosen)
        paid = response()

        async def incumbent(caller, payload, captured):
            repo.resolve.assert_awaited_once_with(owner, value, enabled=False)
            assert caller == owner and caller is not owner
            assert payload == value and payload is not value and captured is chosen
            return paid

        candidate = AsyncMock()
        result = await RoutingAdapter(repo, incumbent, candidate).search(owner, value)
        assert result.response is paid
        assert result.decision is chosen
        assert result.observer_recorded
        repo.finish.assert_awaited_once_with(owner, value, chosen, paid)
        candidate.assert_not_awaited()
        assert value.idempotency_key.get_secret_value() not in repr(result)

    asyncio.run(scenario())


@pytest.mark.parametrize("arm", ["control", "treatment"])
def test_aa_both_arms_invoke_the_actual_incumbent_callback(arm):
    async def scenario():
        value = request()
        repo = repository(decision(value, arm=arm, reason=arm, target="incumbent"))
        incumbent, candidate = AsyncMock(return_value=response()), AsyncMock()
        result = await RoutingAdapter(repo, incumbent, candidate, enabled=True).search(
            claims(), value
        )
        assert result.decision.arm == arm
        incumbent.assert_awaited_once()
        candidate.assert_not_awaited()

    asyncio.run(scenario())


def test_candidate_dispatches_only_after_durable_resolve():
    async def scenario():
        value, owner = request(), claims()
        chosen = decision(value, arm="treatment", reason="treatment", target="candidate")
        repo = repository(chosen)
        incumbent, candidate = AsyncMock(), AsyncMock(return_value=response())
        adapter = RoutingAdapter(repo, incumbent, candidate, enabled=True)
        result = await adapter.search(owner, value)
        assert result.decision.target == "candidate"
        candidate.assert_awaited_once_with(owner, value, chosen)
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


def test_rollback_during_admitted_request_changes_only_next_new_request():
    async def scenario():
        state = {"enabled": True}
        entered, complete = asyncio.Event(), asyncio.Event()
        first, next_request = request(), request(idempotency_key=SecretStr("new-paid-key"))
        repo = repository(decision(first))

        async def resolve(owner, value, *, enabled):
            return decision(
                value,
                target="candidate" if enabled else "incumbent",
                arm="treatment" if enabled else "excluded",
                reason="treatment" if enabled else "disabled",
                eligible=enabled,
                bucket=42 if enabled else None,
            )

        repo.resolve.side_effect = resolve
        paid = response()

        async def candidate(*args):
            entered.set()
            await complete.wait()
            return paid

        incumbent = AsyncMock(return_value=response())
        adapter = RoutingAdapter(repo, incumbent, candidate, enabled=lambda: state["enabled"])
        in_flight = asyncio.create_task(adapter.search(claims(), first))
        await entered.wait()
        state["enabled"] = False
        new_result = await adapter.search(claims(), next_request)
        complete.set()
        original_result = await in_flight
        assert original_result.response is paid
        assert original_result.decision.target == "candidate"
        assert new_result.decision.target == "incumbent"
        assert [call.kwargs["enabled"] for call in repo.resolve.await_args_list] == [True, False]
        incumbent.assert_awaited_once()

    asyncio.run(scenario())


def test_rollback_between_pages_keeps_owned_continuation_on_pinned_candidate():
    async def scenario():
        owner, first = claims(), request()
        pinned = decision(first, target="candidate", arm="treatment", reason="treatment")
        page = request(
            session_id=first.session_id,
            journey_id=pinned.journey_id,
            search=ContextualCursor(cursor="owned-cursor"),
            idempotency_key=SecretStr("continuation-paid-key"),
        )
        repo = repository(pinned)
        repo.resolve.side_effect = [
            pinned,
            decision(page, target="candidate", arm="treatment", reason="continuation"),
        ]
        state = {"enabled": True}
        incumbent, candidate = AsyncMock(), AsyncMock(return_value=response())
        adapter = RoutingAdapter(repo, incumbent, candidate, enabled=lambda: state["enabled"])
        await adapter.search(owner, first)
        state["enabled"] = False
        result = await adapter.search(owner, page)
        assert result.decision.journey_id == pinned.journey_id
        assert result.decision.target == "candidate"
        assert candidate.await_count == 2
        incumbent.assert_not_awaited()
        repo.resolve.assert_awaited_with(owner, page, enabled=False)

    asyncio.run(scenario())


def test_same_paid_key_retry_after_rollback_uses_original_backend_and_its_replay():
    async def scenario():
        owner, first = claims(), request()
        retry = first.model_copy(update={"request_id": uuid4()})
        pinned = decision(first, target="candidate", arm="treatment", reason="treatment")
        repo = repository(pinned)
        repo.resolve.side_effect = [
            pinned,
            pinned.model_copy(update={"duplicate": True, "reason": "retry"}),
        ]
        charges, calls = set(), []
        paid = response()
        replay = paid.model_copy(update={"headers": (("X-Idempotent-Replay", "true"),)})

        async def existing_paid_backend(caller, payload, captured):
            key = (caller.tenant_id, caller.source_id, payload.idempotency_key.get_secret_value())
            calls.append(key)
            if key in charges:
                return replay
            charges.add(key)
            return paid

        state = {"enabled": True}
        incumbent = AsyncMock()
        adapter = RoutingAdapter(
            repo, incumbent, existing_paid_backend, enabled=lambda: state["enabled"]
        )
        await adapter.search(owner, first)
        state["enabled"] = False
        result = await adapter.search(owner, retry)
        assert len(charges) == 1 and len(calls) == 2
        assert result.response is replay
        assert result.decision.request_id == first.request_id
        incumbent.assert_not_awaited()
        repo.resolve.assert_awaited_with(owner, retry, enabled=False)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure",
    [RuntimeError("commit response lost"), AcceptanceError(401, "AUTHENTICATION_FAILED", "Denied")],
)
def test_resolve_failure_fails_closed_before_any_paid_backend(failure):
    async def scenario():
        value = request()
        repo = repository(decision(value))
        repo.resolve.side_effect = failure
        incumbent, candidate = AsyncMock(), AsyncMock()
        with pytest.raises(type(failure)) as caught:
            await RoutingAdapter(repo, incumbent, candidate).search(claims(), value)
        assert caught.value is failure
        incumbent.assert_not_awaited()
        candidate.assert_not_awaited()
        repo.finish.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [400, 402, 403, 409, 429, 500, 503])
def test_paid_backend_failure_response_is_returned_without_fallback_or_refund(status):
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        paid = response(status)
        incumbent, candidate = AsyncMock(), AsyncMock(return_value=paid)
        result = await RoutingAdapter(repo, incumbent, candidate, enabled=True).search(
            claims(), value
        )
        assert result.response is paid
        assert result.observer_recorded
        assert repo.finish.await_args.args[3] is paid
        incumbent.assert_not_awaited()
        candidate.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure,status",
    [
        (RuntimeError("opaque failure"), 500),
        (AcceptanceError(403, "SOURCE_NOT_ADMITTED", "Denied"), 403),
        (TimeoutError(), 504),
    ],
)
def test_backend_error_keeps_original_exception_and_records_failed_eligible_decision(
    failure, status
):
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        incumbent, candidate = AsyncMock(), AsyncMock(side_effect=failure)
        with pytest.raises(type(failure)) as caught:
            await RoutingAdapter(repo, incumbent, candidate, enabled=True).search(claims(), value)
        assert caught.value is failure
        assert repo.finish.await_args.args[2] is chosen
        assert repo.finish.await_args.args[3].status_code == status
        assert chosen.eligible
        incumbent.assert_not_awaited()
        candidate.assert_awaited_once()

    asyncio.run(scenario())


def test_callback_owns_refund_and_adapter_never_makes_a_second_charge():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        ledger = []
        failure = RuntimeError("engine failed after reservation")

        async def paid_backend(*args):
            ledger.append("debit")
            try:
                raise failure
            except Exception:
                ledger.append("refund")
                raise

        incumbent = AsyncMock()
        with pytest.raises(RuntimeError) as caught:
            await RoutingAdapter(repo, incumbent, paid_backend, enabled=True).search(
                claims(), value
            )
        assert caught.value is failure
        assert ledger == ["debit", "refund"]
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


def test_observer_failure_after_success_preserves_paid_response_and_never_reexecutes():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        repo.finish.side_effect = RuntimeError("observer unavailable")
        paid = response()
        incumbent, candidate = AsyncMock(return_value=paid), AsyncMock()
        result = await RoutingAdapter(repo, incumbent, candidate).search(claims(), value)
        assert result.response is paid
        assert not result.observer_recorded
        incumbent.assert_awaited_once()
        candidate.assert_not_awaited()
        repo.finish.assert_awaited_once()

    asyncio.run(scenario())


def test_observer_timeout_joins_cancellation_and_preserves_response():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        exited = asyncio.Event()

        async def blocked_finish(*args):
            try:
                await asyncio.Event().wait()
            finally:
                exited.set()

        repo.finish.side_effect = blocked_finish
        paid = response()
        backend = AsyncMock(return_value=paid)
        result = await RoutingAdapter(repo, backend, observer_timeout_seconds=0.001).search(
            claims(), value
        )
        assert result.response is paid and not result.observer_recorded
        assert exited.is_set()
        backend.assert_awaited_once()
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]

    asyncio.run(scenario())


def test_cancellation_records_failure_and_keeps_original_cancellation_without_fallback():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        entered = asyncio.Event()
        released = asyncio.Event()

        async def backend(*args):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                released.set()

        incumbent = AsyncMock()
        task = asyncio.create_task(RoutingAdapter(repo, incumbent, backend).search(claims(), value))
        await entered.wait()
        task.cancel("original-cancellation")
        with pytest.raises(asyncio.CancelledError) as caught:
            await task
        assert caught.value.args == ("original-cancellation",)
        assert released.is_set()
        assert repo.finish.await_args.args[3].status_code == 499
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


def test_observer_error_during_error_cleanup_never_masks_original_error():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        repo.finish.side_effect = asyncio.CancelledError("observer cancellation")
        original = ValueError("backend failure")
        backend = AsyncMock(side_effect=original)
        with pytest.raises(ValueError) as caught:
            await RoutingAdapter(repo, backend).search(claims(), value)
        assert caught.value is original
        backend.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("scope", [{"tenant_id": "tenant-b"}, {"source_id": "other"}])
def test_inherited_auth_scope_is_passed_to_repository_and_rejection_prevents_backend(scope):
    async def scenario():
        value, caller = request(), claims(**scope)
        repo = repository(decision(value))
        repo.resolve.side_effect = AcceptanceError(403, "ROUTING_SCOPE_DENIED", "Denied")
        backend = AsyncMock()
        with pytest.raises(AcceptanceError):
            await RoutingAdapter(repo, backend).search(caller, value)
        repo.resolve.assert_awaited_once_with(caller, value, enabled=False)
        backend.assert_not_awaited()

    asyncio.run(scenario())


def test_release_after_rollback_uses_original_owned_context_and_is_free():
    async def scenario():
        value, owner = request(), claims()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        paid_search, incumbent_release = AsyncMock(), AsyncMock()
        released = AdapterResponse(status_code=204, body=b"")
        candidate_release = AsyncMock(return_value=released)
        adapter = RoutingAdapter(
            repo,
            paid_search,
            paid_search,
            incumbent_release=incumbent_release,
            candidate_release=candidate_release,
            enabled=False,
        )
        result = await adapter.release(owner, chosen.journey_id, "owned-context")
        assert result is released
        repo.release_target.assert_awaited_once_with(owner, chosen.journey_id, "owned-context")
        candidate_release.assert_awaited_once_with(owner, "owned-context")
        incumbent_release.assert_not_awaited()
        paid_search.assert_not_awaited()
        repo.resolve.assert_not_awaited()
        repo.finish.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure",
    [
        AcceptanceError(404, "ROUTING_CONTEXT_NOT_FOUND", "Denied"),
        AcceptanceError(403, "ROUTING_SCOPE_DENIED", "Denied"),
    ],
)
def test_unknown_or_cross_scope_release_never_guesses_a_backend(failure):
    async def scenario():
        value = request()
        repo = repository(decision(value))
        repo.release_target.side_effect = failure
        backend, release = AsyncMock(), AsyncMock()
        adapter = RoutingAdapter(
            repo, backend, backend, incumbent_release=release, candidate_release=release
        )
        with pytest.raises(AcceptanceError) as caught:
            await adapter.release(claims(), uuid4(), "unowned-context")
        assert caught.value is failure
        backend.assert_not_awaited()
        release.assert_not_awaited()

    asyncio.run(scenario())


def test_missing_pinned_candidate_is_failed_without_incumbent_fallback():
    async def scenario():
        value = request()
        repo = repository(decision(value, target="candidate", arm="treatment", reason="treatment"))
        incumbent = AsyncMock()
        with pytest.raises(AcceptanceError) as caught:
            await RoutingAdapter(repo, incumbent, enabled=True).search(claims(), value)
        assert caught.value.status == 503
        assert repo.finish.await_args.args[3].status_code == 503
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("enabled", [1, "true", lambda: "false"])
def test_truthy_non_boolean_enablement_fails_before_repository_or_backend(enabled):
    async def scenario():
        value = request()
        repo = repository(decision(value))
        backend = AsyncMock()
        with pytest.raises(ValueError):
            await RoutingAdapter(repo, backend, enabled=enabled).search(claims(), value)
        repo.resolve.assert_not_awaited()
        backend.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), True])
def test_observer_timeout_must_be_finite_positive(timeout):
    value = request()
    with pytest.raises(ValueError):
        RoutingAdapter(repository(decision(value)), AsyncMock(), observer_timeout_seconds=timeout)


def test_http_callback_uses_existing_paid_route_and_preserves_body_status_and_headers():
    async def scenario():
        value, owner = request(), claims()
        chosen = decision(value, measurement_reference="m1.synthetic." + "x" * 32)
        sent = []
        exact_body = b'{"items":[], "preserved":true}\n'
        exact_headers = [
            (b"X-Billing-Operation-Id", b"operation"),
            (b"X-Test", b"one"),
            (b"X-Test", b"two"),
        ]

        async def handler(outgoing):
            sent.append(outgoing)
            assert (
                outgoing.method == "POST" and str(outgoing.url) == "https://paid.example/v2/search"
            )
            assert outgoing.headers["Authorization"] == "Bearer closure-only-secret"
            assert outgoing.headers["Idempotency-Key"] == value.idempotency_key.get_secret_value()
            assert outgoing.headers["X-Search-Measurement"] == chosen.measurement_reference
            assert b'"tenant_id"' not in outgoing.content
            return httpx.Response(200, stream=httpx.ByteStream(exact_body), headers=exact_headers)

        def credential(caller):
            assert caller == owner and caller is not owner
            return SecretStr("closure-only-secret")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=credential
            )
            result = await RoutingAdapter(repository(chosen), backend).search(owner, value)
        assert result.response.body == exact_body
        assert result.response.status_code == 200
        assert result.response.headers[:3] == tuple(
            (k.decode(), v.decode()) for k, v in exact_headers
        )
        assert len(sent) == 1

    asyncio.run(scenario())


def test_http_release_uses_existing_free_route_without_paid_or_measurement_header():
    async def scenario():
        owner, value = claims(), request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")

        async def handler(outgoing):
            assert str(outgoing.url) == "https://paid.example/v2/search/contexts/release"
            assert "Idempotency-Key" not in outgoing.headers
            assert "X-Search-Measurement" not in outgoing.headers
            assert outgoing.content == b'{"context":"owned-context"}'
            return httpx.Response(204, stream=httpx.ByteStream(b""))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=lambda _: SecretStr("secret")
            )
            adapter = RoutingAdapter(
                repository(chosen), AsyncMock(), candidate_release=backend.release
            )
            result = await adapter.release(owner, chosen.journey_id, "owned-context")
        assert result.status_code == 204 and result.body == b""

    asyncio.run(scenario())


def test_http_redirect_is_returned_without_forwarding_credentials_or_retrying():
    async def scenario():
        value = request()
        sent = []

        async def handler(outgoing):
            sent.append(outgoing)
            return httpx.Response(
                307,
                stream=httpx.ByteStream(b""),
                headers={"Location": "https://untrusted.example/v2/search"},
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=True
        ) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=lambda _: SecretStr("secret")
            )
            result = await RoutingAdapter(repository(decision(value)), backend).search(
                claims(), value
            )
        assert result.response.status_code == 307 and len(sent) == 1

    asyncio.run(scenario())


def test_http_ambiguous_timeout_is_not_retried_or_sent_to_incumbent():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        sent = []

        async def handler(outgoing):
            sent.append(outgoing)
            raise httpx.ReadTimeout("delivery unknown", request=outgoing)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=lambda _: SecretStr("secret")
            )
            incumbent = AsyncMock()
            with pytest.raises(httpx.ReadTimeout):
                await RoutingAdapter(repo, incumbent, backend, enabled=True).search(claims(), value)
        assert len(sent) == 1
        assert repo.finish.await_args.args[3].status_code == 504
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "origin",
    [
        "ftp://paid.example",
        "https://name:password@paid.example",
        "https://paid.example/other",
        "https://paid.example?tenant=other",
        "https://paid.example#fragment",
    ],
)
def test_http_backend_origin_is_trusted_configuration_only(origin):
    # Constructing an AsyncClient opens no network connection.
    async def scenario():
        async with httpx.AsyncClient(trust_env=False) as client:
            with pytest.raises(ValueError):
                PaidV2HTTPBackend(client, base_url=origin, credential=lambda _: SecretStr("secret"))

    asyncio.run(scenario())


def test_caller_mutation_during_resolve_cannot_change_scope_or_paid_request():
    async def scenario():
        owner, value = claims(), request()
        entered, complete = asyncio.Event(), asyncio.Event()
        repo = repository(decision(value))
        captured = []

        async def resolve(caller, payload, *, enabled):
            captured.append((caller, payload))
            entered.set()
            await complete.wait()
            return decision(payload)

        repo.resolve.side_effect = resolve

        async def backend(caller, payload, chosen):
            assert caller.tenant_id == "tenant-a" and caller.source_id == "catalog"
            assert caller.sub == "owner" and payload.search.q == "کفش"
            assert payload.idempotency_key.get_secret_value() == "opaque-paid-key"
            assert caller is captured[0][0] and payload is captured[0][1]
            return response()

        task = asyncio.create_task(RoutingAdapter(repo, backend).search(owner, value))
        await entered.wait()
        owner.tenant_id = "tenant-b"
        owner.source_id = "another-source"
        owner.sub = "another-principal"
        value.search.q = "mutated query"
        value.idempotency_key._secret_value = "mutated-paid-key"
        complete.set()
        result = await task
        assert result.observer_recorded
        finish = repo.finish.await_args.args
        assert finish[0].tenant_id == "tenant-a" and finish[1].search.q == "کفش"

    asyncio.run(scenario())


def test_mutated_invalid_nested_input_is_revalidated_before_repository_or_charge():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        value.search.q = ""
        backend = AsyncMock()
        with pytest.raises(ValueError):
            await RoutingAdapter(repo, backend).search(claims(), value)
        repo.resolve.assert_not_awaited()
        backend.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "changed",
    [{"tenant_id": "tenant-b"}, {"source_id": "other"}, {"session_id": uuid4()}],
)
def test_decision_scope_mismatch_fails_closed_before_backend(changed):
    async def scenario():
        value = request()
        chosen = decision(value).model_copy(update=changed)
        repo = repository(chosen)
        incumbent, candidate = AsyncMock(), AsyncMock()
        with pytest.raises(AcceptanceError) as caught:
            await RoutingAdapter(repo, incumbent, candidate).search(claims(), value)
        assert caught.value.error.code == "ROUTING_SCOPE_MISMATCH"
        incumbent.assert_not_awaited()
        candidate.assert_not_awaited()
        repo.finish.assert_not_awaited()

    asyncio.run(scenario())


def test_release_uses_stable_authenticated_scope_during_repository_await():
    async def scenario():
        owner, value = claims(), request()
        chosen = decision(value)
        repo = repository(chosen)
        entered, complete = asyncio.Event(), asyncio.Event()

        async def lookup(caller, journey_id, context):
            assert caller.tenant_id == "tenant-a"
            entered.set()
            await complete.wait()
            return "incumbent"

        async def release(caller, context):
            assert caller.tenant_id == "tenant-a" and caller.source_id == "catalog"
            return AdapterResponse(status_code=204, body=b"")

        repo.release_target.side_effect = lookup
        adapter = RoutingAdapter(repo, AsyncMock(), incumbent_release=release)
        task = asyncio.create_task(adapter.release(owner, chosen.journey_id, "context"))
        await entered.wait()
        owner.tenant_id = "tenant-b"
        owner.source_id = "other"
        complete.set()
        assert (await task).status_code == 204

    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["bot", "ineligible"])
def test_trusted_exclusion_keeps_backend_on_incumbent_without_changing_observer_contract(reason):
    async def scenario():
        value = request(bot=reason == "bot", eligible=reason != "ineligible")
        chosen = decision(value, arm="excluded", eligible=False, bucket=None, reason=reason)
        repo = repository(chosen)
        incumbent, candidate = AsyncMock(return_value=response()), AsyncMock()
        result = await RoutingAdapter(repo, incumbent, candidate, enabled=True).search(
            claims(), value
        )
        assert not result.decision.eligible
        incumbent.assert_awaited_once()
        candidate.assert_not_awaited()

    asyncio.run(scenario())


def test_http_total_deadline_has_unknown_delivery_and_never_falls_back():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        ended = asyncio.Event()

        async def handler(outgoing):
            try:
                await asyncio.Event().wait()
            finally:
                ended.set()

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client,
                base_url="https://paid.example",
                credential=lambda _: SecretStr("secret"),
                timeout_seconds=0.001,
            )
            incumbent = AsyncMock()
            with pytest.raises(TimeoutError):
                await RoutingAdapter(repo, incumbent, backend, enabled=True).search(claims(), value)
        assert ended.is_set()
        assert repo.finish.await_args.args[3].status_code == 504
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


def test_http_response_byte_budget_closes_stream_without_repeating_paid_search():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        sent = []

        async def handler(outgoing):
            sent.append(outgoing)
            return httpx.Response(
                200, stream=httpx.ByteStream(b"x" * (PaidV2HTTPBackend.MAX_BODY_BYTES + 1))
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=lambda _: SecretStr("secret")
            )
            incumbent = AsyncMock()
            with pytest.raises(AcceptanceError) as caught:
                await RoutingAdapter(repo, incumbent, backend, enabled=True).search(claims(), value)
        assert caught.value.error.code == "ROUTING_BACKEND_RESPONSE_TOO_LARGE"
        assert repo.finish.await_args.args[3].status_code == 502
        assert len(sent) == 1
        incumbent.assert_not_awaited()

    asyncio.run(scenario())


def test_http_preserves_native_large_paid_response_and_signed_results_reference():
    async def scenario():
        value = request()
        chosen = decision(value)
        exact_body = b"x" * (3 * 1024 * 1024)
        reference = "m1.synthetic." + "x" * 8000

        async def handler(outgoing):
            return httpx.Response(
                200,
                stream=httpx.ByteStream(exact_body),
                headers=[(b"X-Search-Results-Reference", reference.encode("ascii"))],
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            backend = PaidV2HTTPBackend(
                client, base_url="https://paid.example", credential=lambda _: SecretStr("secret")
            )
            result = await RoutingAdapter(repository(chosen), backend).search(claims(), value)
        assert result.response.body == exact_body
        assert result.response.headers == (("X-Search-Results-Reference", reference),)
        assert result.observer_recorded

    asyncio.run(scenario())


def test_cancellation_after_paid_success_preserves_response_without_second_backend():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        entered = asyncio.Event()
        paid = response()

        async def finish(*args):
            entered.set()
            await asyncio.Event().wait()

        repo.finish.side_effect = finish
        backend = AsyncMock(return_value=paid)
        task = asyncio.create_task(RoutingAdapter(repo, backend).search(claims(), value))
        await entered.wait()
        task.cancel("observer-only-cancellation")
        result = await task
        assert result.response is paid and not result.observer_recorded
        backend.assert_awaited_once()
        repo.finish.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "invalid_journey", ["not-a-uuid", "00000000-0000-0000-0000-000000000000", None]
)
def test_release_requires_journey_uuid_before_owned_context_lookup(invalid_journey):
    async def scenario():
        value = request()
        repo = repository(decision(value))
        release = AsyncMock()
        adapter = RoutingAdapter(repo, AsyncMock(), incumbent_release=release)
        with pytest.raises(ValueError):
            await adapter.release(claims(), invalid_journey, "context")
        repo.release_target.assert_not_awaited()
        release.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("invalid_context", ["", "x" * 129])
def test_release_bounds_context_before_owned_hash_lookup(invalid_context):
    async def scenario():
        value = request()
        repo = repository(decision(value))
        release = AsyncMock()
        adapter = RoutingAdapter(repo, AsyncMock(), incumbent_release=release)
        with pytest.raises(ValueError):
            await adapter.release(claims(), uuid4(), invalid_context)
        repo.release_target.assert_not_awaited()
        release.assert_not_awaited()

    asyncio.run(scenario())


def test_cancellation_with_unknown_resolve_commit_never_enters_paid_backend():
    async def scenario():
        value = request()
        chosen = decision(value, target="candidate", arm="treatment", reason="treatment")
        repo = repository(chosen)
        committed = asyncio.Event()
        retained_attempts = []

        async def resolve(*args, **kwargs):
            retained_attempts.append(chosen)
            committed.set()
            await asyncio.Event().wait()

        repo.resolve.side_effect = resolve
        incumbent, candidate = AsyncMock(), AsyncMock()
        task = asyncio.create_task(
            RoutingAdapter(repo, incumbent, candidate, enabled=True).search(claims(), value)
        )
        await committed.wait()
        task.cancel("resolution-delivery-unknown")
        with pytest.raises(asyncio.CancelledError):
            await task
        assert retained_attempts == [chosen] and retained_attempts[0].eligible
        incumbent.assert_not_awaited()
        candidate.assert_not_awaited()
        repo.finish.assert_not_awaited()

    asyncio.run(scenario())


def test_second_cancellation_during_observer_cleanup_preserves_original_cancellation():
    async def scenario():
        value = request()
        repo = repository(decision(value))
        cleanup_entered = asyncio.Event()

        async def backend(*args):
            raise asyncio.CancelledError("original-backend-cancellation")

        async def finish(*args):
            cleanup_entered.set()
            await asyncio.Event().wait()

        repo.finish.side_effect = finish
        task = asyncio.create_task(RoutingAdapter(repo, backend).search(claims(), value))
        await cleanup_entered.wait()
        task.cancel("second-cleanup-cancellation")
        with pytest.raises(asyncio.CancelledError) as caught:
            await task
        assert caught.value.args == ("original-backend-cancellation",)
        assert repo.finish.await_args.args[3].status_code == 499

    asyncio.run(scenario())


def test_http_callback_isolates_inherited_client_auth_keys_cookies_and_query():
    async def scenario():
        value = request()
        chosen = decision(value)
        sent = []

        async def handler(outgoing):
            sent.append(outgoing)
            assert outgoing.headers["Authorization"] == "Bearer closure-only-secret"
            assert "Cookie" not in outgoing.headers
            assert "X-Search-Measurement" not in outgoing.headers
            assert not outgoing.url.query
            if outgoing.url.path == "/v2/search":
                assert outgoing.headers["Idempotency-Key"] == "opaque-paid-key"
                return httpx.Response(200, stream=httpx.ByteStream(b"{}"))
            assert outgoing.url.path == "/v2/search/contexts/release"
            assert "Idempotency-Key" not in outgoing.headers
            return httpx.Response(204, stream=httpx.ByteStream(b""))

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            auth=("ambient-user", "ambient-password"),
            headers={
                "Authorization": "Bearer ambient-owner",
                "Idempotency-Key": "ambient-paid-key",
                "X-Search-Measurement": "ambient-reference",
            },
            cookies={"session": "ambient-owner"},
            params={"tenant_id": "foreign-tenant"},
        ) as client:
            backend = PaidV2HTTPBackend(
                client,
                base_url="https://paid.example",
                credential=lambda _: SecretStr("closure-only-secret"),
            )
            adapter = RoutingAdapter(repository(chosen), backend, incumbent_release=backend.release)
            await adapter.search(claims(), value)
            await adapter.release(claims(), chosen.journey_id, "context")
        assert len(sent) == 2

    asyncio.run(scenario())
