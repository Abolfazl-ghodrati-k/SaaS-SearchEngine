"""Join a serial diagnostic to server phases only with unambiguous coverage."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path


def distribution(values):
    if not values:
        return None
    values = sorted(values)
    return {
        "samples": len(values),
        "min": values[0],
        "median": statistics.median(values),
        "p95": values[math.ceil(len(values) * 0.95) - 1],
        "p99": values[math.ceil(len(values) * 0.99) - 1],
        "max": values[-1],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("phases", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    assert not args.output.exists(), "Retain historical assessments"
    reports = json.loads(args.input.read_text())
    phases = [json.loads(line) for line in args.phases.read_text().splitlines()]
    search_phases = [p for p in phases if p["route"] == "/v1/search"]
    samples = [s for r in reports for s in r["samples"]]
    # This driver makes one serial request per sample, with no concurrent
    # search traffic. Never assign completed server work to a timed-out or
    # retried client operation on an assumed positional match.
    correlated = (
        len(samples) == len(search_phases)
        and [s.get("search_sequence") for s in samples] == list(range(len(samples)))
        and all("transport_error" not in s and "status" in s for s in samples)
        and all(s["status"] == p["status"] for s, p in zip(samples, search_phases))
    )
    summary = {
        "input": str(args.input),
        "input_sha256": hashlib.sha256(args.input.read_bytes()).hexdigest(),
        "phases": str(args.phases),
        "phases_sha256": hashlib.sha256(args.phases.read_bytes()).hexdigest(),
        "scope": "Serial diagnostic; quantiles do not qualify frozen load gates",
        "phase_correlation": (
            "ordered single-client coverage/status verified" if correlated else "unavailable"
        ),
        "client_samples": len(samples),
        "server_search_phases": len(search_phases),
        "all_samples_succeeded": all(r["successes"] == len(r["samples"]) for r in reports),
        "violations": sum("violation" in s for s in samples),
        "reports": [],
    }
    for report in reports:
        measured = {
            key: report[key]
            for key in (
                "tenant",
                "cohort",
                "query",
                "exact_matches",
                "match_fraction",
                "successes",
                "http",
                "operation",
                "release",
            )
        }
        if correlated:
            pairs = [(s, search_phases[s["search_sequence"]]) for s in report["samples"]]
            metrics = {}
            for key in (
                "candidate_count",
                "candidate_batches",
                "candidate_byte_retries",
                "proof_input_count",
                "proof_rows_returned",
                "proof_round_trips",
                "proof_attempt_batches",
                "page_fill_candidates",
                "page_fill_ms",
                "canonical_verification_ms",
                "sql.candidate_proofs_ms",
                "opensearch_ms",
                "opensearch_took_ms",
                "global_aggregation_ms",
                "sql.cursor_ms",
                "snapshot_accounted_bytes",
                "spool_bytes",
                "sql_ms",
                "sql_count",
                "handler_ms",
                "http_ms",
            ):
                metrics[key] = distribution([p[key] for _, p in pairs if key in p])
            for field, key in (
                ("page_fill_candidates_per_returned", "page_fill_candidates"),
                ("global_candidates_per_returned", "candidate_count"),
                ("global_proof_inputs_per_returned", "proof_input_count"),
            ):
                metrics[field] = distribution(
                    [p[key] / s["returned"] for s, p in pairs if s.get("returned") and key in p]
                )
            measured["server_metrics"] = metrics
            measured["request_ids"] = [p["request_id"] for _, p in pairs]
        summary["reports"].append(measured)
    args.output.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "reports"}))


if __name__ == "__main__":
    main()
