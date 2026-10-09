"""Read-only P0 measurement helper; no network calls or search implementation.

Usage: python analyze_traffic_csv.py INPUT.csv --expected-start ISO --expected-end ISO
Writes JSON to stdout. Quantiles use the nearest-rank empirical definition.
"""

import argparse
import csv
import hashlib
import io
import json
import math
from collections import Counter
from datetime import datetime, timezone

FIELDS = ["search_requests", "suggest_requests", "unclassified_search_requests"]


def epoch(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.microsecond:
        raise ValueError("Timestamps must be timezone-aware whole seconds")
    return int(parsed.timestamp())


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def intervals(seconds):
    output = []
    for value in sorted(seconds):
        if output and value == output[-1][1]:
            output[-1][1] += 1
        else:
            output.append([value, value + 1])
    return [{"start": iso(a), "end_exclusive": iso(b), "seconds": b - a} for a, b in output]


def quantiles(values):
    ordered = sorted(values)
    return (
        {
            f"p{100 * p:g}": ordered[math.ceil(p * len(ordered)) - 1]
            for p in [0.5, 0.9, 0.95, 0.99, 0.999]
        }
        if ordered
        else None
    )


def peak(windows, width):
    if not windows:
        return None
    maximum = max(count for _, count in windows)
    starts = [start for start, count in windows if count == maximum]
    return {
        "window_seconds": width,
        "valid_windows": len(windows),
        "max_requests": maximum,
        "mean_rps_in_max_window": maximum / width,
        "first_max_start": iso(starts[0]),
        "first_max_end_exclusive": iso(starts[0] + width),
        "tied_windows": len(starts),
        "first_five_max_starts": [iso(x) for x in starts[:5]],
    }


def analyze(path, expected_start, expected_end):
    with open(path, "rb") as source:
        raw = source.read()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    required = ["bucket_start_utc", *FIELDS, "coverage"]
    if reader.fieldnames != required:
        raise ValueError(f"Unexpected columns: {reader.fieldnames}")
    records = []
    seen = set()
    for line_number, row in enumerate(reader, 2):
        if None in row or any(row[x] is None for x in required):
            raise ValueError(f"Malformed row {line_number}")
        timestamp = epoch(row["bucket_start_utc"])
        if timestamp in seen:
            raise ValueError(f"Duplicate second at row {line_number}")
        seen.add(timestamp)
        coverage = row["coverage"]
        if coverage not in ("complete", "partial", "unknown"):
            raise ValueError(f"Invalid coverage at row {line_number}")
        counts = []
        for name in FIELDS:
            value = row[name]
            if value == "" and coverage != "complete":
                counts.append(None)
            elif value.isascii() and value.isdigit():
                counts.append(int(value))
            else:
                raise ValueError(f"Invalid nonnegative integer at row {line_number}, {name}")
        records.append((timestamp, counts, coverage))
    if not records:
        raise ValueError("Empty CSV")
    originally_sorted = all(a[0] < b[0] for a, b in zip(records, records[1:]))
    records.sort(key=lambda item: item[0])
    start, end = records[0][0], records[-1][0] + 1
    expected = set(range(expected_start, expected_end))
    present = {t for t, _, _ in records}
    report = {
        "source_file": str(path),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "rows": len(records),
        "originally_sorted": originally_sorted,
        "duplicate_seconds": 0,
        "start": iso(start),
        "end_exclusive": iso(end),
        "span_seconds": end - start,
        "coverage_labels": dict(Counter(c for _, _, c in records)),
        "missing_rows_within_file_span": intervals(set(range(start, end)) - present),
        "expected_start": iso(expected_start),
        "expected_end_exclusive": iso(expected_end),
        "expected_seconds": len(expected),
        "present_expected_seconds": len(present & expected),
        "expected_window_fraction": len(present & expected) / len(expected),
        "not_supplied_expected_intervals": intervals(expected - present),
        "outside_expected_intervals": intervals(present - expected),
        "quantile_method": "nearest rank: sorted values[ceil(p*n)-1]; includes observed zero seconds",
        "complete_is_source_claim": True,
        "statistics_scope": "supplied rows labeled complete, within expected interval only",
        "series": {},
    }
    names = [*FIELDS, "combined"]
    valid_records = [
        (t, counts)
        for t, counts, c in records
        if c == "complete" and expected_start <= t < expected_end
    ]
    for column, name in enumerate(names):
        data = {t: (counts[column] if column < 3 else sum(counts)) for t, counts in valid_records}
        seconds = sorted(data)
        values = [data[t] for t in seconds]
        summary = {
            "total": sum(values),
            "covered_seconds": len(values),
            "mean_rps": sum(values) / len(values) if values else None,
            "zero_seconds": values.count(0),
            "quantiles_1s": quantiles(values),
            "peak_1s": peak(list(data.items()), 1),
            "windows": {},
        }
        for width in [10, 60]:
            windows = []
            running = 0
            continuous = 0
            previous = None
            for timestamp in seconds:
                if previous is None or timestamp != previous + 1:
                    running, continuous = 0, 0
                running += data[timestamp]
                continuous += 1
                if continuous > width:
                    running -= data[timestamp - width]
                if continuous >= width:
                    windows.append((timestamp - width + 1, running))
                previous = timestamp
            aligned = [(t, count) for t, count in windows if t % width == 0]
            summary["windows"][str(width)] = {
                "rolling": peak(windows, width),
                "aligned_utc": peak(aligned, width),
                "aligned_count_quantiles": quantiles([x for _, x in aligned]),
            }
        summary["threshold_runs"] = {}
        for threshold in [5, 10, 15, 20, 50, 100, 250, 500]:
            runs = intervals([t for t in seconds if data[t] >= threshold])
            longest = max(runs, key=lambda x: x["seconds"]) if runs else None
            summary["threshold_runs"][str(threshold)] = {
                "definition": f"consecutive fully observed one-second buckets with count >= {threshold}",
                "run_count": len(runs),
                "total_seconds": sum(x["seconds"] for x in runs),
                "longest_seconds": longest["seconds"] if longest else 0,
                "first_longest": longest,
            }
        report["series"][name] = summary
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("--expected-start", required=True)
    parser.add_argument("--expected-end", required=True)
    args = parser.parse_args()
    start, end = epoch(args.expected_start), epoch(args.expected_end)
    if end <= start:
        parser.error("Expected end must be after start")
    print(json.dumps(analyze(args.input, start, end), indent=2))
