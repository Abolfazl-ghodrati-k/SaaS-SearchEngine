"""Bounded redacted timings, driver completion and diagnostic route coverage."""

import json
import logging
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError

from search_platform.infrastructure import database
from search_platform.infrastructure import query_diagnostics as diagnostics
from search_platform.main import app


def test_templates_remove_values_comments_bind_names_and_preserve_query_identity():
    statement = """SELECT platform.prepare_contextual_request(%(private_tenant)s::text),
      'private-query', E'escaped\\'private-token', 'doubled''private-value',
      $body$private-cursor$body$, $$private-password$$, "private-identifier", 123.456
      /* outer private-comment /* nested private-comment */ end */
      -- private-line-comment
      FROM platform.customer_account WHERE account_id=:private_account AND field2 = %s"""
    template = diagnostics.sql_template(statement)
    assert "private" not in template
    assert "prepare_contextual_request(?::text)" in template
    assert "FROM platform.customer_account" in template
    assert "field2 = ?" in template and "123" not in template
    other = diagnostics.sql_template("SELECT platform.customer_billed_tenant()")
    assert template != other


@pytest.mark.parametrize(
    "statement",
    [
        r"SELECT 'trailing\', 'CANARY_SECRET'",
        r"SELECT 'escaped\'CANARY_SECRET', 'SECOND_CANARY'",
        r"SELECT 'ordinary\\', 'CANARY_SECRET'",
        r"SELECT N'trailing\', 'CANARY_SECRET'",
        r"SELECT U&'unicode\0061', 'CANARY_SECRET'",
        r"SELECT 'unterminated CANARY_SECRET",
        r"SELECT E'unterminated\'CANARY_SECRET",
    ],
)
def test_ambiguous_literal_modes_redact_the_complete_template(statement):
    # The same ordinary literal may parse differently with PostgreSQL's
    # standard_conforming_strings on/off. Neither mode may leak a later value.
    template = diagnostics.sql_template(statement)
    assert template == diagnostics.REDACTED_TEMPLATE
    trace = diagnostics.Trace()
    trace.sql(statement, trace.started, 42, False)
    serialized = json.dumps(trace.snapshot())
    assert "CANARY" not in serialized
    assert len(trace.events[0]["fingerprint"]) == 16


@pytest.mark.parametrize(
    "statement",
    [
        r"SELECT E'escaped\'CANARY_SECRET', 'SECOND_CANARY'",
        r"SELECT e'trailing\\', 'CANARY_SECRET'",
        "SELECT 'doubled''CANARY_SECRET', 'SECOND_CANARY'",
        r"SELECT $$trailing\'CANARY_SECRET$$, 'SECOND_CANARY'",
        r"SELECT $tag$trailing\'CANARY_SECRET$tag$, 'SECOND_CANARY'",
        r"SELECT $فارسی$trailing\'CANARY_SECRET$فارسی$, 'SECOND_CANARY'",
        "SELECT 1 /* outer 'CANARY_SECRET /* nested 'SECOND_CANARY */ end */",
    ],
)
def test_explicit_escape_dollar_and_doubled_quote_modes_remove_all_canaries(statement):
    template = diagnostics.sql_template(statement)
    assert template.startswith("SELECT ")
    assert "CANARY" not in template


def test_bounded_capture_and_template_dictionary_have_explicit_drop_counts():
    with diagnostics.capture(False) as disabled:
        assert disabled is None and diagnostics.current.get() is None
    with diagnostics.capture(True) as trace:
        assert trace is not None
        for number in range(diagnostics.MAX_EVENTS + 10):
            trace.sql(f"SELECT fn{number}('secret')", trace.started, 42, False)
        assert trace.sql_count == trace.event_count == diagnostics.MAX_EVENTS + 10
        assert len(trace.events) == diagnostics.MAX_EVENTS
        assert trace.events_dropped == 10
        assert len(trace.templates) == diagnostics.MAX_TEMPLATES
        assert trace.templates_dropped == diagnostics.MAX_EVENTS - diagnostics.MAX_TEMPLATES
        assert "secret" not in json.dumps(trace.snapshot())
    assert diagnostics.current.get() is None


def test_long_templates_are_bounded_and_explicitly_marked_as_truncated():
    trace = diagnostics.Trace()
    trace.sql("SELECT " + "long_identifier," * 300, trace.started, 42, False)
    assert max(map(len, trace.templates.values())) == diagnostics.MAX_TEMPLATE_CHARS
    assert trace.snapshot()["templates_truncated"] == 1


def test_sql_time_excludes_template_rendering_cost(monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(diagnostics, "perf_counter", lambda: clock[0])

    def expensive_redaction(statement):
        clock[0] += 5
        return "SELECT ?"

    monkeypatch.setattr(diagnostics, "sql_template", expensive_redaction)
    trace = diagnostics.Trace(started=9)
    trace.begin(42)
    trace.sql("SELECT 'secret'", 9.99, 42, False)
    event = trace.events[0]
    assert event["duration_ms"] == pytest.approx(10)
    assert event["start_offset_ms"] == pytest.approx(990)
    assert event["transaction_sequence"] == 1


@pytest.mark.parametrize("operation", ["commit", "rollback"])
@pytest.mark.parametrize("fails", [False, True])
def test_driver_completion_is_timed_after_return_or_failure(monkeypatch, operation, fails):
    clock = [1.0]
    monkeypatch.setattr(database, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(diagnostics, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(
        database.DiagnosticDeadlineConnection,
        "info",
        property(lambda self: SimpleNamespace(backend_pid=42)),
    )

    def driver_call(self):
        clock[0] += 0.125
        if fails:
            raise RuntimeError("private-driver-error")

    monkeypatch.setattr(database.DeadlineConnection, operation, driver_call)
    connection = database.DiagnosticDeadlineConnection.__new__(
        database.DiagnosticDeadlineConnection
    )
    with diagnostics.capture(True) as trace:
        trace.begin(42)
        if fails:
            with pytest.raises(RuntimeError):
                getattr(connection, operation)()
        else:
            getattr(connection, operation)()
    event = trace.events[0]
    assert event["kind"] == operation and event["duration_ms"] == pytest.approx(125)
    assert event["backend_pid"] == 42 and event["transaction_sequence"] == 1
    assert event["failed"] is fails
    assert trace.active_transactions == {}
    assert "private-driver-error" not in json.dumps(trace.snapshot())


def test_pool_timeout_has_failed_acquisition_timing_and_retains_capacity():
    class Driver:
        info = SimpleNamespace(backend_pid=42)

        def rollback(self):
            pass

        def close(self):
            pass

    pool = database.DiagnosticQueuePool(Driver, pool_size=1, max_overflow=0, timeout=0.03)

    def waiter():
        with diagnostics.capture(True) as trace, pytest.raises(TimeoutError):
            pool.connect()
        return trace

    held = pool.connect()
    try:
        with ThreadPoolExecutor(1) as executor:
            trace = executor.submit(waiter).result(timeout=2)
        assert pool.checkedout() == 1 and pool.overflow() == 0
        assert len(trace.events) == 1
        event = trace.events[0]
        assert event["kind"] == "pool_acquire" and event["failed"] is True
        assert event["duration_ms"] >= 20
    finally:
        held.close()
        pool.dispose()


def test_private_pid_sink_keeps_large_concurrent_records_intact_and_files_private(
    monkeypatch, tmp_path
):
    tmp_path.chmod(0o700)
    monkeypatch.setenv("QUERY_DIAGNOSTIC_DIRECTORY", str(tmp_path))
    output = diagnostics.Output(True)
    payloads = [{"request_id": number, "templates": "x" * 20000} for number in range(24)]
    with ThreadPoolExecutor(8) as executor:
        assert all(executor.map(output.write, payloads))
    file = tmp_path / f"queries-{os.getpid()}.jsonl"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    records = [json.loads(line) for line in file.read_text().splitlines()]
    assert sorted(records, key=lambda value: value["request_id"]) == payloads
    assert output.snapshot() == {
        "mode": "private_jsonl",
        "records_written": 24,
        "write_failures": 0,
    }


def test_sink_rejects_insecure_or_symlink_directory_and_ignores_env_when_disabled(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("QUERY_DIAGNOSTIC_DIRECTORY", str(tmp_path))
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        diagnostics.Output(True)
    assert diagnostics.Output(False).directory is None
    tmp_path.chmod(0o700)
    link = tmp_path / "link"
    link.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setenv("QUERY_DIAGNOSTIC_DIRECTORY", str(link))
    with pytest.raises(ValueError):
        diagnostics.Output(True)


def test_sink_refuses_symlink_or_public_file_without_changing_http_outcome(monkeypatch, tmp_path):
    tmp_path.chmod(0o700)
    monkeypatch.setenv("QUERY_DIAGNOSTIC_DIRECTORY", str(tmp_path))
    output = diagnostics.Output(True)
    target = tmp_path / "target"
    target.write_text("unchanged")
    target.chmod(0o600)
    file = tmp_path / f"queries-{os.getpid()}.jsonl"
    file.symlink_to(target)
    assert output.write({"request_id": "generated"}) is False
    assert target.read_text() == "unchanged"
    file.unlink()
    file.write_text("unchanged")
    file.chmod(0o644)
    assert output.write({"request_id": "generated"}) is False
    assert file.read_text() == "unchanged"
    assert output.snapshot()["write_failures"] == 2


@pytest.mark.parametrize("path", diagnostics.ROUTES[2:])
def test_v2_routes_emit_correlated_safe_diagnostics_only_when_enabled(monkeypatch, caplog, path):
    monkeypatch.delenv("QUERY_DIAGNOSTIC_DIRECTORY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused:unused@localhost/unused")
    monkeypatch.setenv("AUTH_SIGNING_KEY", "k" * 32)
    monkeypatch.setenv("OPENSEARCH_PASSWORD", "unused")
    caplog.set_level(logging.INFO, logger="search_platform.requests")
    for enabled in (False, True):
        monkeypatch.setenv("PERFORMANCE_DIAGNOSTICS", str(enabled).lower())
        caplog.clear()
        with TestClient(app) as client:
            response = client.post(
                path,
                json={"q": "private-query", "cursor": "private-cursor"},
                headers={"Authorization": "Bearer private-token"},
            )
            assert response.status_code == 401
            counters = app.state.http_metrics.diagnostics.snapshot(enabled)
            assert counters["captured_requests"] == int(enabled)
        messages = [r.message for r in caplog.records if "search_query_request " in r.message]
        assert len(messages) == int(enabled)
        if enabled:
            value = json.loads(messages[0].split("search_query_request ", 1)[1])
            assert value["route"] == path and value["status"] == 401
            assert value["request_id"] == response.headers["x-request-id"]
            assert value["pid"] > 0 and value["events_dropped"] == 0
            assert all(
                secret not in messages[0]
                for secret in ("private-query", "private-cursor", "private-token")
            )


def test_private_sink_failure_is_counted_and_http_response_is_preserved(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://unused:unused@localhost/unused")
    monkeypatch.setenv("AUTH_SIGNING_KEY", "k" * 32)
    monkeypatch.setenv("OPENSEARCH_PASSWORD", "unused")
    monkeypatch.setenv("PERFORMANCE_DIAGNOSTICS", "true")
    monkeypatch.setenv("QUERY_DIAGNOSTIC_DIRECTORY", str(tmp_path))
    tmp_path.chmod(0o700)
    with TestClient(app) as client:
        file = tmp_path / f"queries-{os.getpid()}.jsonl"
        file.symlink_to(tmp_path / "unwritten")
        response = client.post("/v2/search", json={"q": "private-query"})
        assert response.status_code == 401
        assert app.state.http_metrics.query_output.snapshot() == {
            "mode": "private_jsonl",
            "records_written": 0,
            "write_failures": 1,
        }
