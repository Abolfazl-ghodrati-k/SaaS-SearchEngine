"""Exercise the indexed orchestration with transactional control/engine test doubles.

These tests execute authentication, control selection, completion, persistence and
cleanup call sites. Real RLS/locking and engine qualification live in the separate
integration tests; this model does not claim to prove PostgreSQL concurrency.
"""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.document import index_name
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search import indexed
from search_platform.tenancy import authentication


class Result:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value

    scalar_one_or_none = scalar_one
    one = scalar_one
    one_or_none = scalar_one

    def mappings(self):
        return self


class Control:
    def __init__(self):
        self.now = datetime.now(UTC)
        self.valid = True
        self.admitted = True
        self.suppressed = []
        self.connected = 0
        self.transactions = 0
        self.fail_commit = None
        self.lose_ack = None
        self.statements = []
        self.sessions = {}
        self.leases = {}
        self.operations = {}
        self.context = None
        self.generations = {}
        for name in ("original", "replacement"):
            identity = uuid4()
            self.generations[identity] = {
                "generation_id": identity,
                "physical_index": index_name(identity),
                "generation_plan_id": name,
                "compiled_semantic_digest": name,
                "plan_row": {},
                "registry_row": {},
                "compilation_row": {"artifact": name},
                "version": 1,
                "epoch": 1,
            }
        self.original, self.replacement = self.generations
        self.active = self.original

    @contextmanager
    def transaction(self, engine):
        assert self.connected == 0
        self.connected += 1
        self.transactions += 1
        before = deepcopy((self.sessions, self.leases, self.operations))
        self.context = None
        try:
            yield self
        except BaseException:
            self.sessions, self.leases, self.operations = before
            raise
        else:
            if self.transactions == self.fail_commit:
                self.sessions, self.leases, self.operations = before
                raise RuntimeError("failed commit")
            if self.transactions == self.lose_ack:
                raise RuntimeError("lost acknowledgement")
        finally:
            self.context = None
            self.connected -= 1

    def execute(self, statement, parameters=None):
        sql = str(statement)
        p = parameters or {}
        self.statements.append(sql)
        if "authenticate_source_context" in sql:
            self.context = (p["tenant"], p["source"], p["principal"], p["credential"])
            return Result(self.valid)
        if "resume_indexed_request" in sql:
            self.context = self.leases.get(p["lease"])
            return Result(self.context is not None)
        if "finalize_indexed_request" in sql:
            return Result(self.finalize(p))
        assert self.context is not None
        if "FROM (SELECT 1) anchor" in sql:
            generation = dict(self.generations[p.get("generation") or self.active])
            generation.update(
                authority_now=self.now, suppressed_items=self.suppressed, admitted=self.admitted
            )
            return Result(generation)
        if "SELECT s.*,s.expires_at" in sql:
            session = self.sessions.get(p["token"])
            if session is None or session["owner"] != self.context:
                return Result(None)
            return Result(
                {
                    **session,
                    "live": session["expires_at"] > self.now,
                    "boundary": session["boundaries"].get(p["page"]),
                }
            )
        if "acquire_indexed_budget" in sql or "acquire_search_budget" in sql:
            lease = str(uuid4())
            self.leases[lease] = self.context
            if "operation" in p:
                self.operations[lease] = {
                    **json.loads(p["operation"]),
                    "generation": str(p["generation"]),
                }
            return Result(lease)
        if "SELECT (SELECT suppressed_items" in sql:
            return Result((self.suppressed, self.now))
        if "persist_admitted_indexed_cursor" in sql or "persist_indexed_cursor" in sql:
            return Result(self.persist(p))
        if "FROM platform.source_search_policy" in sql:
            return Result(self.admitted)
        if "DELETE FROM platform.indexed_search_session" in sql:
            session = self.sessions.get(p["token"])
            if session is not None and session["owner"] == self.context:
                del self.sessions[p["token"]]
                return Result(session["pit_id"])
            return Result(None)
        if "release_search_budget" in sql:
            assert self.leases[p["lease"]] == self.context
            del self.leases[p["lease"]]
            return Result(None)
        raise AssertionError(sql)

    def persist(self, p):
        session = json.loads(p["session"]) if p["session"] else None
        if session:
            self.sessions[p["token"]] = {
                "owner": self.context,
                "generation_id": next(
                    g for g in self.generations if str(g) == session["generation"]
                ),
                "generation_version": session["version"],
                "generation_epoch": session["epoch"],
                "compiled_semantic_digest": session["digest"],
                "request_hash": session["request"],
                "security_hash": session["security"],
                "pit_id": session["pit"],
                "frozen_at": datetime.fromisoformat(session["now"]),
                "expires_at": datetime.fromisoformat(session["expiry"]),
                "facet_snapshot": session["facets"],
                "boundaries": {},
            }
        self.sessions[p["token"]]["boundaries"][p["page"] + 1] = json.loads(p["boundary"])
        return "ok"

    def finalize(self, p):
        # Test-double implementation; actual RLS, locking and atomicity are
        # independently verified by the real PostgreSQL integration tests.
        operation = self.operations.get(p["lease"])
        if operation is None or operation["binding"] != p["binding"]:
            return "capability_invalid"
        self.context = self.leases[p["lease"]]
        if set(operation["suppressed"]) != set(self.suppressed):
            return "stale"
        value = json.loads(p["result"]) if p["result"] is not None else None
        if operation["kind"] == "lexical":
            if value is not None:
                return "operation_invalid"
        else:
            if datetime.fromisoformat(operation["expiry"]) <= self.now:
                return "expired"
            if not isinstance(value, dict) or set(value) != {
                "pit",
                "more",
                "boundary",
                "groups",
                "item_total",
                "group_total",
                "facets",
            }:
                return "operation_invalid"
            if operation["page"] > 0:
                saved = self.sessions.get(operation["token"])
                if (
                    saved is None
                    or saved["owner"] != self.context
                    or any(
                        [
                            str(saved["generation_id"]) != operation["generation"],
                            saved["request_hash"] != operation["request"],
                            saved["pit_id"] != value["pit"],
                            saved["pit_id"] != operation["pit"],
                            saved["frozen_at"].isoformat() != operation["now"],
                            saved["expires_at"].isoformat() != operation["expiry"],
                        ]
                    )
                ):
                    return "cursor_invalid"
            if value["more"]:
                session = None if operation["page"] else {**operation, **value}
                self.persist(
                    {
                        "session": json.dumps(session) if session else None,
                        "token": operation["token"],
                        "page": operation["page"],
                        "boundary": json.dumps(value["boundary"]),
                    }
                )
        del self.leases[p["lease"]]
        return "ok"


@pytest.fixture
def serving(monkeypatch):
    control = Control()
    monkeypatch.setattr(authentication, "_engine_transaction", control.transaction)
    monkeypatch.setattr(indexed, "_engine_transaction", control.transaction)
    monkeypatch.setattr(indexed.compiled_index_construction, "verify_plan_binding", lambda *a: None)
    monkeypatch.setattr(indexed, "verify_registry_row", lambda *a: None)
    monkeypatch.setattr(
        indexed, "_response", lambda c: SimpleNamespace(compiled_artifact=c["artifact"])
    )
    artifacts = {}
    for name in ("original", "replacement"):
        artifacts[name] = SimpleNamespace(
            name=name,
            index_contract=SimpleNamespace(schema_version="title-index-v1"),
            sort_contract=SimpleNamespace(fields=[]),
        )
    monkeypatch.setattr(
        indexed.compiled_index_construction, "verify_artifact_binding", lambda g, c, a: artifacts[a]
    )
    compiled = []

    def compile_query(artifact, request, tenant):
        compiled.append(artifact.name)
        return (
            {
                "query": {"bool": {"filter": [{"range": {"date": {"lte": "now"}}}]}},
                "sort": [{"item_id": "asc"}],
            },
            request.size or 1,
            request.q,
        )

    monkeypatch.setattr(indexed, "compile_query", compile_query)
    monkeypatch.setattr(indexed, "_facets", lambda *a: ({}, {}))
    monkeypatch.setattr(indexed, "qualifying_offers", lambda *a: [])
    monkeypatch.setattr(indexed, "selected_offer", lambda *a: None)
    monkeypatch.setattr(
        indexed, "_parse_page", lambda adapter, payload, *a, **kw: payload["hits"]["hits"]
    )
    calls = []
    hook = [lambda: None]

    def request(method, path, **kw):
        assert control.connected == 0, "Connection held across engine I/O"
        calls.append((method, path, deepcopy(kw)))
        hook[0]()
        if path.endswith("/_search/point_in_time") and method == "POST":
            return httpx.Response(
                200,
                json={
                    "pit_id": path.split("/")[1],
                    "_shards": {"total": 1, "successful": 1, "failed": 0},
                },
            )
        if method == "DELETE":
            return httpx.Response(200)
        body = kw["json"]
        after = body.get("search_after", [""])[0]
        hits = [
            {"item_id": item, "title": item, "order": [item]}
            for item in ("a", "b", "c")
            if item > after
        ]
        return httpx.Response(
            200,
            json={
                "timed_out": False,
                "_shards": {"total": 1, "successful": 1, "failed": 0},
                "hits": {"hits": hits[: body["size"]], "total": {"value": 3, "relation": "eq"}},
            },
        )

    adapter = SimpleNamespace(request=request)
    settings = Settings(database_url="postgresql+psycopg://unused", auth_signing_key="x" * 32)
    claims = authentication.Claims(
        sub="principal",
        tenant_id="tenant",
        source_id="source",
        credential_version=1,
        exp=2000000000,
        iat=1999999100,
        nbf=1999999100,
    )

    def run(cursor=None, **changes):
        return indexed.run(
            control,
            adapter,
            settings,
            claims,
            ProfileSearchRequest(q="shared", size=1, cursor=cursor, **changes),
        )

    return SimpleNamespace(
        db=control,
        run=run,
        hook=hook,
        calls=calls,
        compiled=compiled,
        claims=claims,
        adapter=adapter,
        settings=settings,
    )


@pytest.mark.parametrize("change", ["revoke", "policy", "activation"])
def test_admitted_first_page_finishes_and_releases_after_mutation(serving, change):
    s = serving

    def mutate():
        if change == "revoke":
            s.db.valid = False
        elif change == "policy":
            s.db.admitted = False
        else:
            s.db.active = s.db.replacement

    s.hook[0] = mutate
    first = s.run()
    assert first.generation_id == str(s.db.original)
    assert first.next_cursor and len(s.db.sessions) == 1 and not s.db.leases
    assert sum("authenticate_source_context" in q for q in s.db.statements) == 1
    assert len(s.db.statements) == 4 and s.db.transactions == 2
    if change != "activation":
        calls = len(s.calls)
        with pytest.raises(AcceptanceError) as failure:
            s.run(first.next_cursor)
        assert failure.value.status == (401 if change == "revoke" else 403)
        assert len(s.calls) == calls


def test_original_artifacts_pit_time_expiry_replay_and_new_journey_after_activation(serving):
    s = serving
    first = s.run()
    session = deepcopy(next(iter(s.db.sessions.values())))
    s.db.active = s.db.replacement
    s.db.now += timedelta(seconds=1)
    s.db.generations[s.db.original].update(version=8, epoch=9)
    second = s.run(first.next_cursor)
    assert second.generation_id == first.generation_id
    assert s.run(first.next_cursor) == second
    assert s.compiled == ["original"] * 3
    for _, path, options in s.calls:
        if path == "/_search":
            assert options["json"]["pit"]["id"] == index_name(s.db.original)
            assert (
                options["json"]["query"]["bool"]["filter"][0]["range"]["date"]["lte"]
                == session["frozen_at"].isoformat()
            )
    assert next(iter(s.db.sessions.values()))["expires_at"] == session["expires_at"]
    third = s.run(second.next_cursor)
    assert third.next_cursor is None and third.items[0].item_id == "c"
    assert s.run().generation_id == str(s.db.replacement)
    assert s.compiled[-1] == "replacement" and not s.db.leases


def test_activation_during_continuation_finishes_original_generation(serving):
    first = serving.run()
    serving.hook[0] = lambda: setattr(serving.db, "active", serving.db.replacement)
    second = serving.run(first.next_cursor)
    assert second.generation_id == first.generation_id
    assert not serving.db.leases


@pytest.mark.parametrize("failure", ["engine", "suppression", "cancel"])
def test_failure_and_cancellation_cleanup_after_revocation(serving, failure):
    def mutate():
        serving.db.valid = False
        if failure == "engine":
            raise EngineFailure("injected")
        if failure == "cancel":
            raise KeyboardInterrupt("injected")
        serving.db.suppressed = ["a"]

    serving.hook[0] = mutate
    expected = KeyboardInterrupt if failure == "cancel" else AcceptanceError
    with pytest.raises(expected):
        serving.run()
    assert not serving.db.leases and not serving.db.sessions


def test_foreign_owner_and_mismatch_rejected_before_engine(serving):
    first = serving.run()
    count = len(serving.calls)
    serving.claims.sub = "foreign"
    with pytest.raises(AcceptanceError):
        serving.run(first.next_cursor)
    assert len(serving.calls) == count
    serving.claims.sub = "principal"
    next(iter(serving.db.sessions.values()))["request_hash"] = "another query"
    with pytest.raises(AcceptanceError):
        serving.run(first.next_cursor)
    assert len(serving.calls) == count


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", "foreign"),
        ("source_id", "foreign"),
        ("sub", "foreign"),
        ("credential_version", 2),
    ],
)
def test_each_cursor_owner_binding_is_required(serving, field, value):
    first = serving.run()
    calls = len(serving.calls)
    setattr(serving.claims, field, value)
    with pytest.raises(AcceptanceError):
        serving.run(first.next_cursor)
    assert len(serving.calls) == calls and not serving.db.leases


def test_expired_continuation_does_no_engine_work(serving):
    first = serving.run()
    serving.db.now += timedelta(seconds=121)
    calls = len(serving.calls)
    with pytest.raises(AcceptanceError) as failure:
        serving.run(first.next_cursor)
    assert failure.value.status == 410
    assert len(serving.calls) == calls and not serving.db.leases


@pytest.mark.parametrize("uncertain", [False, True])
def test_failed_or_uncertain_commit_recovers_without_reauthorization(serving, uncertain):
    if uncertain:
        serving.db.lose_ack = 2
    else:
        serving.db.fail_commit = 2
    serving.hook[0] = lambda: setattr(serving.db, "valid", False)
    with pytest.raises(RuntimeError):
        serving.run()
    assert not serving.db.leases
    assert len(serving.db.sessions) == int(uncertain)
    assert serving.db.transactions == 3
    assert sum("authenticate_source_context" in q for q in serving.db.statements) == 1
    assert sum(method == "DELETE" for method, _, _ in serving.calls) == 1


def test_application_sql_and_transaction_counts_including_standalone_release(serving):
    s = serving
    first = s.run()
    assert (len(s.db.statements), s.db.transactions) == (4, 2)
    s.db.statements.clear()
    s.db.transactions = 0
    second = s.run(first.next_cursor)
    assert (len(s.db.statements), s.db.transactions) == (5, 2)
    s.db.statements.clear()
    s.db.transactions = 0
    indexed.release(s.db, s.adapter, s.settings, s.claims, second.next_cursor)
    assert (len(s.db.statements), s.db.transactions) == (2, 1)
    assert not s.db.sessions and not s.db.leases


def test_cleanup_database_failure_preserves_original_engine_error_and_durable_pin(
    serving, monkeypatch
):
    @contextmanager
    def unavailable(engine):
        raise RuntimeError("cleanup database unavailable")
        yield

    def fail_engine():
        monkeypatch.setattr(indexed, "_engine_transaction", unavailable)
        raise EngineFailure("engine unavailable")

    serving.hook[0] = fail_engine
    with pytest.raises(AcceptanceError) as failure:
        serving.run()
    assert failure.value.status == 503
    assert isinstance(failure.value.__cause__, EngineFailure)
    assert len(serving.db.leases) == 1 and not serving.db.sessions
    # The real lease has the pre-existing 300s expiry. The live orphan-pin test
    # separately verifies that expired leases cannot resume or block retirement.


@pytest.mark.parametrize("revoke", [True, False])
def test_standalone_release_authenticates_but_allows_rollout_exclusion(serving, revoke):
    first = serving.run()
    calls = len(serving.calls)
    if revoke:
        serving.db.valid = False
        with pytest.raises(AcceptanceError) as failure:
            indexed.release(
                serving.db, serving.adapter, serving.settings, serving.claims, first.next_cursor
            )
        assert failure.value.status == 401
        assert len(serving.calls) == calls and len(serving.db.sessions) == 1
    else:
        serving.db.admitted = False
        indexed.release(
            serving.db, serving.adapter, serving.settings, serving.claims, first.next_cursor
        )
        assert len(serving.calls) == calls + 1 and not serving.db.sessions
