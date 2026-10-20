"""Slow diagnostics have hard bounds and contain no request or SQL parameters."""

import json
from time import perf_counter

from search_platform.infrastructure import slow_requests


def test_sql_capture_is_opt_in_and_payload_free():
    with slow_requests.capture(False):
        slow_requests.sql("SELECT :secret", perf_counter(), 123)
        assert slow_requests.current.get() is None
    with slow_requests.capture(True) as trace:
        for _ in range(50):
            slow_requests.sql("SELECT :secret", perf_counter(), 123)
        assert trace.statements == 50 and len(trace.sql) == 32
        output = json.dumps(list(trace.sql))
        assert "secret" not in output and "SELECT" not in output
        assert all(event["backend_pid"] == 123 for event in trace.sql)
    assert slow_requests.current.get() is None


def test_ring_bounds_expiry_and_snapshot_isolation(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(slow_requests, "monotonic", lambda: clock[0])
    ring = slow_requests.SlowRequests()
    for value in range(100):
        ring.append({"http_ms": value})
    assert len(ring.snapshot()) == 64 and ring.snapshot()[0]["http_ms"] == 36
    snapshot = ring.snapshot()
    snapshot[0]["http_ms"] = -1
    assert ring.snapshot()[0]["http_ms"] == 36
    clock[0] += 600
    assert ring.snapshot() == []
