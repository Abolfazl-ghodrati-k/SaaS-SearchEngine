"""Uniform Phase 3 pools, initialized independently in spawned API workers.

Unlike the historical asymmetric slot allocator, replacements use the same pool.
No schema/readiness override; only qualification observability is mounted.
"""

import json
import logging
import os

import phase1_runtime


class WorkerIdentity(logging.Filter):
    """Add only process identity to existing aggregate diagnostic records."""

    def filter(self, record):
        if record.msg == "search_phases %s":
            values = json.loads(record.args[0])
            values["pid"] = os.getpid()
            record.args = (json.dumps(values),)
        return True


def create_app():
    logging.getLogger("search_platform.requests").addFilter(WorkerIdentity())
    pools = [int(n) for n in os.environ["PHASE1_POOLS"].split(",")]
    assert len(set(pools)) == 1 and 1 <= len(pools) <= 2
    # The Phase 1 wrapper allocates slots using this path. A uniform per-PID
    # path makes replacement workers safe without changing inherited helpers.
    original_path = phase1_runtime.Path

    def runtime_path(value):
        if value == "/tmp/phase1-pool-slot":
            return original_path(f"/tmp/phase3-pool-{os.getpid()}")
        return original_path(value)

    phase1_runtime.Path = runtime_path
    app = phase1_runtime.create_app()
    if os.environ.get("PHASE1_LIGHT") != "true":
        from search_platform.search import indexed

        indexed.token = phase1_runtime.wrap(indexed.token, "cursor_encode")
        indexed.decode = phase1_runtime.wrap(indexed.decode, "cursor_decode")
    return app
