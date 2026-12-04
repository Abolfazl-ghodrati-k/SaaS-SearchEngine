"""Authored shadow lifecycle and admission regressions; Gemini executes these."""

import asyncio
from uuid import uuid4

import pytest

from search_platform.contracts.contextual_facets import ContextualCursor, ContextualFirst
from search_platform.pilot.shadow import ShadowAdapter, ShadowShutdownTimeout
from search_platform.tenancy.authentication import Claims

SCOPE = ("pilot-tenant", "products")


def claims(tenant="pilot-tenant", source="products"):
    return Claims(
        sub="approved-source-principal",
        tenant_id=tenant,
        source_id=source,
        credential_version=1,
        iat=2000000000,
        nbf=2000000000,
        exp=2000000900,
    )


def query(text="دفتر"):
    return ContextualFirst(q=text, size=1)


async def primary():
    return {"status": "ok", "items": ["incumbent-item"]}


def adapter(candidate, **options):
    return ShadowAdapter(
        candidate,
        privacy_filter=lambda value: value,
        allowed_scopes=frozenset({SCOPE}),
        **options,
    )


def test_disabled_default_never_invokes_candidate_and_preserves_object():
    async def scenario():
        async def candidate(_claims, _search):
            raise AssertionError("Disabled candidate executed")

        result = object()

        async def incumbent():
            return result

        async with adapter(candidate) as shadow:
            assert await shadow.call(claims(), uuid4(), query(), incumbent) is result
            assert shadow.queue.empty()
            assert shadow.snapshot(claims()) == {"disabled": 1}

    asyncio.run(scenario())


def test_incumbent_returns_before_candidate_and_input_is_copied():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def candidate(identity, search):
            entered.set()
            await release.wait()
            seen.append((identity.tenant_id, search.q))
            return {"status": "ok", "item_count": 1}

        original, identity = query(), claims()
        async with adapter(candidate, enabled=True) as shadow:
            response = await shadow.call(identity, uuid4(), original, primary)
            assert response["items"] == ["incumbent-item"]
            assert not entered.is_set()
            original.q = "changed after admission"
            identity.tenant_id = "changed-tenant"
            await entered.wait()
            release.set()
            await shadow.queue.join()
            assert seen == [(SCOPE[0], "دفتر")]
            assert shadow.snapshot(claims())["completed"] == 1

    asyncio.run(scenario())


def test_scope_duplicate_conflict_and_result_classification():
    async def scenario():
        seen = []

        async def candidate(identity, search):
            seen.append((identity.source_id, search.q))
            return {}

        async with adapter(candidate, enabled=True) as shadow:
            request_id = uuid4()
            await shadow.call(claims(), request_id, query(), primary)
            await shadow.call(claims(), request_id, query(), primary)
            await shadow.call(claims(), request_id, query("other"), primary)
            await shadow.call(claims(source="other"), request_id, query(), primary)
            await shadow.call(
                claims(), uuid4(), query(), primary, incumbent_succeeded=lambda _: False
            )
            await shadow.call(claims(), uuid4(), query(), primary, overloaded=True)
            await shadow.queue.join()
            assert seen == [(SCOPE[1], "دفتر")]
            counts = shadow.snapshot(claims())
            assert counts["duplicate"] == counts["conflict"] == 1
            assert counts["incumbent_error"] == counts["load_shed"] == 1
            assert shadow.snapshot(claims(source="other")) == {}

    asyncio.run(scenario())


def test_primary_exception_propagates_without_shadow_work():
    async def scenario():
        async def candidate(_identity, _search):
            raise AssertionError("Candidate executed after incumbent failure")

        async def failed():
            raise LookupError("Incumbent unavailable")

        async with adapter(candidate, enabled=True) as shadow:
            with pytest.raises(LookupError):
                await shadow.call(claims(), uuid4(), query(), failed)
            assert shadow.queue.empty()
            assert shadow.snapshot(claims()) == {}

    asyncio.run(scenario())


def test_rate_queue_dedup_and_age_bounds_shed_only_candidate_work():
    async def scenario():
        seen = []

        async def candidate(_identity, search):
            seen.append(search.q)
            return {}

        async with adapter(candidate, enabled=True, qps_per_scope=1, clock=lambda: 0) as shadow:
            first = await shadow.call(claims(), uuid4(), query(), primary)
            second = await shadow.call(claims(), uuid4(), query(), primary)
            assert first == second
            await shadow.queue.join()
            assert shadow.snapshot(claims())["rate_shed"] == 1
        async with adapter(candidate, enabled=True, queue_size=1) as shadow:
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.call(claims(), uuid4(), query(), primary)
            assert shadow.snapshot(claims())["queue_shed"] == 1
            await shadow.queue.join()
        async with adapter(candidate, enabled=True, dedup_size=1) as shadow:
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.queue.join()
            await shadow.call(claims(), uuid4(), query(), primary)
            assert shadow.snapshot(claims())["dedup_shed"] == 1
        now = [0.0]
        async with adapter(candidate, enabled=True, clock=lambda: now[0]) as shadow:
            await shadow.call(claims(), uuid4(), query(), primary)
            now[0] = 2.0
            await shadow.queue.join()
            assert shadow.snapshot(claims())["expired"] == 1
        assert len(seen) == 3

    asyncio.run(scenario())


def test_timeout_error_circuit_and_recovery():
    async def scenario():
        cleaned = asyncio.Event()

        async def timeout(_identity, _search):
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        now = [0.0]
        async with adapter(
            timeout,
            enabled=True,
            deadline_seconds=0.01,
            error_threshold=1,
            cooldown_seconds=0.01,
            clock=lambda: now[0],
        ) as shadow:
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.queue.join()
            assert cleaned.is_set()
            assert shadow.snapshot(claims())["timeout"] == 1
            await shadow.call(claims(), uuid4(), query(), primary)
            assert shadow.snapshot(claims())["error_shed"] == 1
            now[0] = 1.0

            async def recovered(_identity, _search):
                return {"status": "ok"}

            shadow.candidate = recovered
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.queue.join()
            assert shadow.snapshot(claims())["completed"] == 1

    asyncio.run(scenario())


def test_disable_drops_queue_cancels_active_and_can_restart():
    async def scenario():
        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def candidate(_identity, _search):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async with adapter(candidate, enabled=True) as shadow:
            await shadow.call(claims(), uuid4(), query(), primary)
            await entered.wait()
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.set_enabled(False)
            assert cleaned.is_set()
            assert shadow.queue.empty()
            counts = shadow.snapshot(claims())
            assert counts["cancelled"] == counts["disabled_drop"] == 1
            await shadow.queue.join()

            async def recovered(_identity, _search):
                return {}

            shadow.candidate = recovered
            await shadow.set_enabled(True)
            await shadow.call(claims(), uuid4(), query(), primary)
            await shadow.queue.join()
            assert shadow.snapshot(claims())["completed"] == 1

    asyncio.run(scenario())


def test_privacy_filter_and_scalar_sink_drop_unapproved_metadata():
    async def scenario():
        observations = []

        async def candidate(identity, _search):
            identity.source_id = "mutated-callback-scope"
            return {
                "status": "ok",
                "item_count": 1,
                "query": "private text",
                "context": "private cursor",
                "user_token": "private identity",
            }

        async def sink(identity, request_id, summary):
            observations.append((identity.source_id, request_id, summary))

        async with adapter(candidate, enabled=True, result_sink=sink) as shadow:
            request_id = uuid4()
            await shadow.call(claims(), request_id, query(), primary)
            await shadow.queue.join()
            assert observations == [(SCOPE[1], request_id, {"item_count": 1, "status": "ok"})]
            shadow.privacy_filter = lambda _: None
            await shadow.call(claims(), uuid4(), query(), primary)
            assert shadow.snapshot(claims())["privacy_shed"] == 1
            shadow.privacy_filter = lambda value: value
            await shadow.call(claims(), uuid4(), ContextualCursor(cursor="foreign"), primary)
            assert shadow.snapshot(claims())["invalid"] == 1

    asyncio.run(scenario())


def test_shutdown_reports_cancellation_resistant_callback_with_finite_wait():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def candidate(_identity, _search):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
            return {}

        shadow = adapter(candidate, enabled=True, shutdown_seconds=0.01)
        shadow.start()
        try:
            await shadow.call(claims(), uuid4(), query(), primary)
            await entered.wait()
            with pytest.raises(ShadowShutdownTimeout):
                await shadow.close()
            assert shadow.closed
            assert len(shadow._workers) == 1
        finally:
            release.set()
            await shadow.close()
        assert not shadow._workers

    asyncio.run(scenario())


def test_candidate_and_sink_failures_preserve_primary_results():
    async def scenario():
        async def invalid(_identity, _search):
            return {"status": ["unbounded body"]}

        async def failed_sink(_identity, _request_id, _summary):
            raise RuntimeError("Private dependency details are never logged here")

        async def healthy(_identity, _search):
            return {"status": 200}

        async with adapter(invalid, enabled=True) as shadow:
            response = await shadow.call(claims(), uuid4(), query(), primary)
            assert response["status"] == "ok"
            await shadow.queue.join()
            assert shadow.snapshot(claims())["failed"] == 1
        async with adapter(healthy, enabled=True, result_sink=failed_sink) as shadow:
            response = await shadow.call(claims(), uuid4(), query(), primary)
            assert response["status"] == "ok"
            await shadow.queue.join()
            assert shadow.snapshot(claims())["failed"] == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "options",
    [
        {"queue_size": 0},
        {"workers": 9},
        {"qps_per_scope": 0},
        {"deadline_seconds": 11},
        {"dedup_size": 0},
        {"dedup_seconds": 0},
        {"shutdown_seconds": 0},
    ],
)
def test_configuration_bounds(options):
    async def candidate(_identity, _search):
        return {}

    with pytest.raises(ValueError):
        adapter(candidate, **options)
