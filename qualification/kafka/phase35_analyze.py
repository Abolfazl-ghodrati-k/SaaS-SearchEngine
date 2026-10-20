"""Phase 3 analysis: preserve frozen gates, all samples and nested stage definitions."""

import gzip
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from qualification.kafka.phase1_analyze import analyze, distribution, parse_logs
from qualification.kafka.qualify_deferred_after_bootstrap import ROOT

EVIDENCE = ROOT / "docs/architecture/kafka-search-migration/evidence/phase-3.5"


def successful(sample):
    return sample["status"] == 200 and not any(
        sample.get(k) for k in ("violation", "release_failure", "error")
    )


def cohort(samples):
    values = distribution([s["operation_ms"] for s in samples])
    fraction = sum(successful(s) for s in samples) / len(samples) if samples else 0
    return {
        "attempts": len(samples),
        "success_fraction": fraction,
        "operation_ms": values,
        "matching_cardinalities": dict(Counter(s["expected_matches"] for s in samples)),
        "violations": [s for s in samples if not successful(s)],
        "passed": bool(values and values["p95"] < 400 and values["p99"] < 800 and fraction >= 0.99),
    }


def main():
    results = {}
    for path in sorted(EVIDENCE.iterdir()):
        if not path.is_dir() or not (path / "result.json").exists():
            continue
        report = json.loads((path / "result.json").read_text())
        if report["status"] != "measured":
            results[path.name] = {"status": report["status"], "error": report.get("error")}
            continue
        samples = json.loads((path / "load.json").read_text())["samples"]
        data = parse_logs(path / "api.log.gz")
        primary_ids = {h["request_id"] for sample in samples for h in sample["http"]}
        if report.get("restart_probe"):
            # The idle-kill probe is a separate post-load workload. Preserve the
            # raw combined log, but do not mix its work into the initial 30s
            # occupancy denominator or SQL/HTTP distributions.
            with TemporaryDirectory(prefix="phase3-analysis-") as temporary:
                view = Path(temporary)
                for filename in ("result.json", "load.json", "observer.jsonl", "resources.jsonl"):
                    (view / filename).symlink_to((path / filename).resolve())
                with (
                    gzip.open(path / "api.log.gz", "rt") as source,
                    gzip.open(view / "api.log.gz", "wt") as target,
                ):
                    for line in source:
                        payload = next(
                            (
                                json.loads(line.split(marker, 1)[1])
                                for marker in ("phase1_trace ", "search_phases ")
                                if marker in line
                            ),
                            None,
                        )
                        if payload is None or payload["request_id"] in primary_ids:
                            target.write(line)
                result = analyze(view)
            for kind in ("phases", "trace"):
                data[kind] = [event for event in data[kind] if event["request_id"] in primary_ids]
            result["restart_probe_summary"] = report["restart_probe"]["summary"]
            result["analysis_window_note"] = (
                "Primary HTTP IDs only for timed distributions and occupancy; idle-kill replacement and subsequent 15s load retained separately. Raw combined logs unchanged."
            )
        else:
            result = analyze(path)
        result["per_tenant_query"] = {
            tenant: {
                case: cohort([s for s in samples if s["tenant"] == tenant and s["case"] == case])
                for case in sorted({s["case"] for s in samples})
            }
            for tenant in sorted({s["tenant"] for s in samples})
        }
        result["per_tenant"] = {
            tenant: cohort([s for s in samples if s["tenant"] == tenant])
            for tenant in sorted({s["tenant"] for s in samples})
        }
        result["per_query"] = {
            case: cohort([s for s in samples if s["case"] == case])
            for case in sorted({s["case"] for s in samples})
        }
        if len(data["identity"]) == 1:
            for phase in data["phases"]:
                phase.setdefault("pid", data["identity"][0]["pid"])
        result["worker_request_counts"] = dict(Counter(p["pid"] for p in data["phases"]))
        result["worker_pool_observations"] = {
            str(pid): {
                "reported_sizes": sorted(
                    {
                        p.get("pool_size")
                        for p in data["phases"]
                        if p["pid"] == pid and "pool_size" in p
                    }
                ),
                "max_checked_out": max(
                    (p.get("pool_checked_out_peak", 0) for p in data["phases"] if p["pid"] == pid),
                    default=0,
                ),
            }
            for pid in {p["pid"] for p in data["phases"]}
        }
        result["per_query_http"] = {}
        for case in result["per_query"]:
            result["per_query_http"][case] = {}
            for kind in ("first", "continuation", "release"):
                values = [
                    h["ms"]
                    for s in samples
                    if s["case"] == case
                    for h in s["http"]
                    if (
                        "release"
                        if h["kind"] == "release"
                        else "continuation"
                        if h["page"]
                        else "first"
                    )
                    == kind
                ]
                result["per_query_http"][case][kind] = distribution(values)
        search_phases = [p for p in data["phases"] if p["route"] == "/v1/search"]
        result["correctness_instrumentation"] = {
            "search_requests_captured": len(search_phases),
            "forbidden_operation_maxima": {
                key: max((p.get(key, 0) for p in search_phases), default=0)
                for key in (
                    "canonical_candidate_verifications",
                    "canonical_product_reconstructions",
                    "canonical_facet_queries",
                    "full_match_cursor_reconstructions",
                )
            }
            if search_phases
            else None,
        }
        result["engine_overlap"] = {
            "aggregate_max": max(
                (p.get("opensearch_with_connection_count", 0) for p in data["phases"]), default=0
            )
            if data["phases"]
            else None,
            "detailed_max_ms": max(
                (
                    v.get("hold_during_opensearch", {}).get("max", 0)
                    for v in result["stages"].values()
                ),
                default=0,
            )
            if data["trace"]
            else None,
        }
        result["config"] = {
            k: report.get(k)
            for k in (
                "pools",
                "api_limits",
                "catalog_count",
                "seconds",
                "users",
                "light",
                "slow_capture",
                "aggregate_diagnostics",
                "api_health",
                "container_restart_count",
            )
        }
        result["worker_restarts"] = (
            (len(data["identity"]) - len(report["pools"])) if data["identity"] else None
        )
        result["case_completed_shares"] = {
            k: v["attempts"] / len(samples) for k, v in result["per_query"].items()
        }
        result["scheduling"] = {
            "client_non_http_ms": distribution(
                [max(0, s["operation_ms"] - sum(h["ms"] for h in s["http"])) for s in samples]
            ),
            "note": "Client non-HTTP envelope includes parsing/assertions/scheduling; not a pure scheduler measurement. Fixed per-user cases at 5/15 users change completed shares as service times change.",
        }
        if report.get("aggregate_diagnostics") is False:
            result["aggregate_phases"] = {}
            result["occupancy"] = {"method": "not captured; aggregate diagnostics disabled"}
        results[path.name] = result
    (EVIDENCE / "analysis.json").write_text(json.dumps(results, indent=2) + "\n")
    lines = [
        "# Phase 3.5 measured workloads",
        "",
        "Complete operation includes public cursor release; frozen aggregate, tenant and case gates retained.",
        "",
        "|Run|Catalog/tenant|Users|Correct/attempts|Ops/s|p50|p95|p99 ms|All gates|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for label, r in results.items():
        s = r.get("summary")
        if s:
            lines.append(
                f"|{label}|{s['catalog_count']}|{s['users']}|{s['successful']}/{s['attempted']}|{s['successful_operations_per_second']:.2f}|{s['operation_p50_ms']:.1f}|{s['operation_p95_ms']:.1f}|{s['operation_p99_ms']:.1f}|{'PASS' if s['passed'] else 'FAIL'}|"
            )
    (EVIDENCE / "measurement-tables.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
