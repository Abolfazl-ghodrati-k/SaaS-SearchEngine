"""Summarize actual adaptive diagnostics without treating them as public gates."""

import argparse
import json
import statistics
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    assert not args.output.exists()
    data = json.loads(args.input.read_text())
    reports = data["reports"]
    assert reports
    scan_scope = data.get("scan_scope", "complete_result")
    groups = []
    for batch, proof in sorted({(r["candidate_batch_max"], r["proof_batch"]) for r in reports}):
        attempts = [
            r for r in reports if r["candidate_batch_max"] == batch and r["proof_batch"] == proof
        ]
        rows = [r for r in attempts if r.get("succeeded", True)]
        failures = [r for r in attempts if not r.get("succeeded", True)]
        group = {
            "candidate_batch_max": batch,
            "proof_batch": proof,
            "samples": len(rows),
            "attempts": len(attempts),
            "failed_attempts": len(failures),
            "failures": [
                {
                    "tenant": r["tenant"],
                    "failure": r["failure"],
                    "verified_prefix_count": r["verified_eligible_count"],
                    "work_phases": r["phases"],
                }
                for r in failures
            ],
        }
        if not rows:
            groups.append(group)
            continue
        measurements = {
            "read_verify_ms": [r["client_wall_ms"] for r in rows],
            "page_fill_ms": [r["phases"]["page_fill_ms"] for r in rows],
            "canonical_verification_ms": [
                r["phases"].get("canonical_verification_ms", 0) for r in rows
            ],
            "canonical_sql_ms": [r["phases"].get("sql.candidate_proofs_ms", 0) for r in rows],
            "engine_round_trip_ms": [r["phases"]["opensearch_ms"] for r in rows],
            "engine_reported_took_ms": [r["phases"]["opensearch_took_ms"] for r in rows],
            "engine_pages": [r["phases"]["candidate_batches"] for r in rows],
            "proof_round_trips": [r["phases"].get("proof_round_trips", 0) for r in rows],
            "proof_input_rows": [r["phases"].get("proof_input_count", 0) for r in rows],
            "page_fill_candidates_per_result": [r["page_fill_candidates_per_result"] for r in rows],
            "page_fill_proof_rows_per_result": [
                r["page_fill_proof_input_rows_per_result"] for r in rows
            ],
            "page_fill_engine_requests_including_pit_open": [
                (r["page_fill_phases"] or {}).get("opensearch_count", 0) for r in rows
            ],
            "page_fill_proof_client_round_trips": [
                (r["page_fill_phases"] or {}).get("proof_round_trips", 0) for r in rows
            ],
            (
                "global_candidates_per_page_result"
                if scan_scope == "complete_result"
                else "observed_candidates_per_page_result"
            ): [r["candidates_per_page_result"] for r in rows],
            (
                "global_proof_rows_per_page_result"
                if scan_scope == "complete_result"
                else "observed_proof_rows_per_page_result"
            ): [r["proof_input_rows_per_page_result"] for r in rows],
            "resident_sample_peak_bytes": [r["resident_sample_peak_bytes"] for r in rows],
        }
        for name, values in measurements.items():
            group[name] = {
                "min": min(values),
                "median": statistics.median(values),
                "max": max(values),
            }
        groups.append(group)
    result = {
        "input": str(args.input),
        "completed": data.get("completed", False),
        "runs": len(reports),
        "failed_runs": sum(not r.get("succeeded", True) for r in reports),
        "query": data["query"],
        "eligible_counts": sorted(
            {r["verified_eligible_count"] for r in reports if r.get("succeeded", True)}
        ),
        "public_performance_qualification": False,
        "scan_scope": scan_scope,
        "diagnostic_first_batch": sorted(
            {r.get("diagnostic_first_batch") for r in reports}, key=lambda v: -1 if v is None else v
        ),
        "exact_global_metadata_produced": False,
        "scope": reports[0]["scope"],
        "memory_scope": reports[0]["resident_sampling_scope"],
        "groups": groups,
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "groups"}))


if __name__ == "__main__":
    main()
