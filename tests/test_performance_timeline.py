"""Opt-in timelines stay payload-free, bounded and correct on errors."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from time import perf_counter

import pytest

from search_platform.infrastructure.performance import current, event, measuring, span, timeline


def test_off_by_default_and_error_spans():
    assert current.get() is None and timeline.get() is None
    with measuring(False):
        with span("ignored"):
            pass
        assert timeline.get() is None
    with measuring(True) as values:
        with pytest.raises(RuntimeError):
            with span("cleanup"):
                raise RuntimeError("not captured")
        assert values["cleanup_count"] == 1
        assert timeline.get()[0]["duration_ms"] >= 0
        assert "not captured" not in repr(timeline.get())
    assert current.get() is None and timeline.get() is None


def test_thread_context_shares_bounded_request_timeline():
    with measuring(True):
        context = copy_context()
        with ThreadPoolExecutor(1) as pool:
            pool.submit(context.run, event, "worker", perf_counter(), bytes=4).result()
        for _ in range(600):
            event("numeric", perf_counter(), bytes=1)
        assert timeline.get()[0]["stage"] == "worker"
        assert len(timeline.get()) == 512
        assert current.get()["timeline_dropped"] == 89
