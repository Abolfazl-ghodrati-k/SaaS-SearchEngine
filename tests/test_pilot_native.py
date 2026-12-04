"""Private native execution releases contexts and never calls the paid boundary."""

import asyncio
import json
from time import time
from types import SimpleNamespace

import pytest

from search_platform.configuration.settings import Settings
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.pilot import native
from search_platform.tenancy.authentication import Claims


def authority():
    now = int(time())
    return Claims(
        sub="owner",
        tenant_id="tenant",
        source_id="source",
        credential_version=1,
        iat=now,
        nbf=now,
        exp=now + 900,
    )


def configuration():
    return Settings(
        database_url="postgresql+psycopg://unused",
        auth_signing_key="unit-test-auth-key-with-at-least-32-bytes",
        search_indexed_enabled=True,
    )


def response():
    return {
        "contract": "contextual-facets-v1",
        "items": [{"item_id": "private-item", "title": "private title"}],
        "selected_offers": {},
        "item_total": 1,
        "group_total": None,
        "total_relation": "exact",
        "total_scope": "indexed_pit_matches",
        "total_unit": "item",
        "compiled_semantic_digest": "sha256:" + "a" * 64,
        "generation_id": "00000000-0000-4000-8000-000000000001",
        "policy": {"revision": 1, "digest": "sha256:" + "b" * 64},
        "category_scopes": [],
        "profile_id": None,
        "facets": [],
        "availability": [],
        "next_cursor": "private-cursor",
        "context": {"token": "private-context", "expires_at": "2030-01-01T00:00:00Z"},
    }


def resources(monkeypatch, payload):
    operations = []
    engine = SimpleNamespace(dispose=lambda: operations.append("dispose"))
    adapter = SimpleNamespace(close=lambda: operations.append("close"))
    monkeypatch.setattr(native, "build_engine", lambda settings: engine)
    monkeypatch.setattr(native, "OpenSearch", lambda settings: adapter)

    def run(actual_engine, actual_adapter, settings, claims, search):
        assert actual_engine is engine and actual_adapter is adapter
        assert settings.database_pool_size == 1 and settings.search_cursor_seconds <= 30
        assert settings.search_execution_seconds <= 1
        operations.append("run")
        return json.dumps(payload).encode()

    def release(actual_engine, actual_adapter, settings, claims, token):
        assert token == "private-context"
        operations.append("release")

    monkeypatch.setattr(native.contextual, "run", run)
    monkeypatch.setattr(native.contextual, "release", release)
    return operations


def test_native_summary_and_context_release_do_not_export_private_payload(monkeypatch):
    operations = resources(monkeypatch, response())
    job = native.NativeJob(
        claims=authority(), search=ContextualFirst(q="private query"), execution_seconds=1
    )
    summary = native.execute_once(job, configuration())
    assert summary["item_count"] == 1 and summary["status"] == 200
    assert "private" not in json.dumps(summary)
    assert operations == ["run", "release", "close", "dispose"]


def test_invalid_response_still_releases_context_and_resources(monkeypatch):
    operations = resources(monkeypatch, response() | {"item_total": -1})
    job = native.NativeJob(
        claims=authority(), search=ContextualFirst(q="query"), execution_seconds=1
    )
    with pytest.raises(ValueError):
        native.execute_once(job, configuration())
    assert operations == ["run", "release", "close", "dispose"]


def test_expired_authority_is_rejected_before_opening_resources(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("expired authority opened resources")

    monkeypatch.setattr(native, "build_engine", forbidden)
    claims = authority().model_copy(update={"exp": int(time()) - 1})
    job = native.NativeJob(claims=claims, search=ContextualFirst(q="query"), execution_seconds=1)
    with pytest.raises(native.NativeShadowError, match="AUTHORITY_EXPIRED"):
        native.execute_once(job, configuration())


def test_disabled_or_unlisted_native_callback_does_not_spawn(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("disabled candidate started a subprocess")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)

    async def scenario():
        disabled = native.NativeCandidate(allowed_scopes=frozenset({("tenant", "source")}))
        with pytest.raises(native.NativeShadowError, match="DISABLED"):
            await disabled(authority(), ContextualFirst(q="query"))
        unlisted = native.NativeCandidate(
            allowed_scopes=frozenset({("other", "source")}), enabled=True
        )
        with pytest.raises(native.NativeShadowError, match="DISABLED"):
            await unlisted(authority(), ContextualFirst(q="query"))

    asyncio.run(scenario())


def test_native_cancellation_terminates_and_reaps_owned_child(monkeypatch):
    operations = []
    started = asyncio.Event()

    class Process:
        returncode = None

        def terminate(self):
            operations.append("terminate")
            self.returncode = -15

        async def wait(self):
            operations.append("reaped")
            return self.returncode

    async def spawn(*args, **kwargs):
        assert args == (native.sys.executable, "-m", "search_platform.pilot.native")
        assert kwargs["env"]["PYTHONPATH"].split(native.os.pathsep)[0].endswith("/src")
        return Process()

    async def exchange(process, payload):
        assert b'"tenant_id":"tenant"' in payload
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(native, "_exchange", exchange)

    async def scenario():
        candidate = native.NativeCandidate(
            allowed_scopes=frozenset({("tenant", "source")}), enabled=True
        )
        task = asyncio.create_task(candidate(authority(), ContextualFirst(q="query")))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert operations == ["terminate", "reaped"]

    asyncio.run(scenario())


def test_repeated_cancellation_cannot_discard_child_cleanup(monkeypatch):
    async def scenario():
        started, stopping, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
        operations = []

        class Process:
            returncode = None

            def terminate(self):
                operations.append("terminate")

            async def wait(self):
                stopping.set()
                await finish.wait()
                self.returncode = -15
                operations.append("reaped")
                return self.returncode

        async def spawn(*args, **kwargs):
            return Process()

        async def exchange(process, payload):
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        monkeypatch.setattr(native, "_exchange", exchange)
        candidate = native.NativeCandidate(
            allowed_scopes=frozenset({("tenant", "source")}), enabled=True
        )
        task = asyncio.create_task(candidate(authority(), ContextualFirst(q="query")))
        await started.wait()
        task.cancel()
        await stopping.wait()
        task.cancel()
        await asyncio.sleep(0)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert operations == ["terminate", "reaped"]

    asyncio.run(scenario())


def test_native_output_is_bounded_while_reading():
    async def scenario():
        class Writer:
            def write(self, payload):
                pass

            async def drain(self):
                pass

            def close(self):
                pass

        class Reader:
            async def read(self, size):
                return b"x" * size

        process = SimpleNamespace(stdin=Writer(), stdout=Reader())
        with pytest.raises(native.NativeShadowError, match="OUTPUT_LIMIT"):
            await native._exchange(process, b"bounded input")

    asyncio.run(scenario())


def test_client_close_failure_still_disposes_database_engine(monkeypatch):
    operations = resources(monkeypatch, response())
    engine = SimpleNamespace(dispose=lambda: operations.append("dispose"))

    def close():
        operations.append("close")
        raise RuntimeError("synthetic close failure")

    monkeypatch.setattr(native, "build_engine", lambda settings: engine)
    monkeypatch.setattr(native, "OpenSearch", lambda settings: SimpleNamespace(close=close))
    # This case focuses on cleanup after run fails before returning a context.
    monkeypatch.setattr(native.contextual, "run", lambda *args: b"invalid JSON")
    job = native.NativeJob(
        claims=authority(), search=ContextualFirst(q="query"), execution_seconds=1
    )
    with pytest.raises(RuntimeError, match="close failure"):
        native.execute_once(job, configuration())
    assert operations == ["close", "dispose"]
