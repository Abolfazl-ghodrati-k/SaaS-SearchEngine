"""Validate the P0 seven-route minute export; read-only inputs, JSON on stdout.

These are statistics of exported observed log counts, not proof of telemetry
completeness. No network calls, production replay, or search implementation.
"""

import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROUTES = [
    ("GET", "/View/SearchView"),
    ("GET", "/View/v2/SearchView"),
    ("GET", "/View/SearchView-Store"),
    ("GET", "/View/StoreView-Search"),
    ("POST", "/View/v2/StoreView-Search"),
    ("POST", "/View/v3/SearchView"),
    ("GET", "/Product/Search/Suggestion"),
]
START = datetime(2026, 8, 31, tzinfo=timezone.utc)
MINUTES = 10080


def stats(values, times):
    ordered = sorted(values)
    peak = max(values)
    return {
        "total_observed_requests": sum(values),
        "observed_requests_per_calendar_day": sum(values) / 7,
        "observed_requests_per_second_over_calendar_window": sum(values) / 604800,
        "nearest_rank_minute_counts": {
            str(p): ordered[math.ceil(p * len(values)) - 1] for p in (0.5, 0.9, 0.95, 0.99, 0.999)
        },
        "maximum_aligned_minute_count": peak,
        "first_maximum_minute_utc": times[values.index(peak)] if peak else None,
        "maximum_tie_count": values.count(peak),
        "zero_count_minutes": values.count(0),
    }


def analyze(path):
    raw = path.read_bytes()
    series = {route: {} for route in ROUTES}
    coverage = Counter()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == [
            "bucket_start_utc",
            "ingress",
            "http_method",
            "route",
            "requests",
            "coverage",
        ], reader.fieldnames
        for row_number, row in enumerate(reader, 2):
            key = (row["http_method"], row["route"])
            assert key in series, (row_number, key)
            assert row["ingress"] == "qcommercegw.tapsi.shop", row_number
            time = datetime.strptime(row["bucket_start_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc
            )
            assert START <= time < START + timedelta(minutes=MINUTES), row_number
            assert time.second == 0 and time not in series[key], row_number
            assert row["requests"].isdigit(), row_number
            assert row["coverage"] == "observed", (row_number, row["coverage"])
            series[key][time] = int(row["requests"])
            coverage[row["coverage"]] += 1
    times = [START + timedelta(minutes=i) for i in range(MINUTES)]
    timestamps = [time.strftime("%Y-%m-%dT%H:%M:%SZ") for time in times]
    route_results = []
    for key, records in series.items():
        assert len(records) == MINUTES and set(records) == set(times), key
        route_results.append(
            {
                "method": key[0],
                "route": key[1],
                "minutes": len(records),
                **stats([records[t] for t in times], timestamps),
            }
        )
    combined = [sum(records[t] for records in series.values()) for t in times]
    return {
        "source_file": path.name,
        "source_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "rows": sum(coverage.values()),
        "start_inclusive": timestamps[0],
        "end_exclusive": "2026-09-07T00:00:00Z",
        "coverage_labels": dict(coverage),
        "unique_consecutive_minutes_per_route": MINUTES,
        "interpretation": "Exported observed log counts; zero-filled grid does not prove telemetry completeness.",
        "routes": route_results,
        "combined": stats(combined, timestamps),
        "delta_from_E01": {
            "search": sum(series[ROUTES[5]].values()) - 490553,
            "suggestion": sum(series[ROUTES[6]].values()) - 476854,
            "combined": sum(combined) - 967407,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.csv), indent=2))
