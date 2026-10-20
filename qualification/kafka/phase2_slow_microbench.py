"""Isolated CPU cost of optional SQL capture; logging/I/O need the macro pairs."""

import json
from time import perf_counter, thread_time_ns

from qualification.kafka.phase1_analyze import distribution
from search_platform.infrastructure import slow_requests


def main():
    statement = "SELECT g.*, clock_timestamp() FROM platform.search_generation g WHERE tenant_id=%(tenant)s AND state='active'"
    result = {"disabled": [], "enabled": []}
    for iteration in range(2000):
        modes = (False, True) if iteration % 2 else (True, False)
        for enabled in modes:
            started = thread_time_ns()
            with slow_requests.capture(enabled):
                for _ in range(10):
                    slow_requests.sql(statement, perf_counter(), 123)
            result["enabled" if enabled else "disabled"].append((thread_time_ns() - started) / 1e6)
    pressure = []
    for _ in range(200):
        started = thread_time_ns()
        slow_requests.pressure()
        pressure.append((thread_time_ns() - started) / 1e6)
    print(
        json.dumps(
            {
                "scope": "2000 alternating pairs, ten SQL events/request; thread CPU, no DB/logging cost; threshold-only pressure reads measured separately",
                "request_capture_cpu_ms": {
                    key: distribution(values) for key, values in result.items()
                },
                "threshold_pressure_cpu_ms": distribution(pressure),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
