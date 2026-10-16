"""Separate actual page-fill/proof work from complete-result scanning costs."""

import argparse
import hashlib
import resource
import time
from contextlib import closing
from pathlib import Path

from common import ROOT, load_state, save, token
from sqlalchemy import text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import measuring
from search_platform.search.admission import execution_deadline
from search_platform.search.candidates import CandidatePages, freeze_time
from search_platform.search.catalog_profile import offer_scope_required, qualifying_offers
from search_platform.search.profile import _verified, compile_query
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def bounded_sizes(value, maximum):
    try:
        sizes = [int(part) for part in value.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use comma-separated integer batch sizes") from exc
    if not sizes or len(sizes) > 16 or any(not 1 <= size <= maximum for size in sizes):
        raise argparse.ArgumentTypeError(f"Use 1–16 batch sizes between 1 and {maximum}")
    return list(dict.fromkeys(sizes))


class DiagnosticCandidatePages(CandidatePages):
    """An optional bounded first-batch experiment, never used by the public API."""

    first_batch = None

    def batch_size(self):
        if self.fetched == 0 and self.first_batch is not None:
            return min(self.byte_batch_limit, self.first_batch)
        return super().batch_size()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--query", default="کالای")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--memory", action="store_true")
    parser.add_argument("--execution-seconds", type=float, default=30)
    parser.add_argument(
        "--first-batch",
        type=int,
        help="Diagnostic first fetch size; public adaptive default remains unchanged",
    )
    parser.add_argument(
        "--batches",
        type=lambda value: bounded_sizes(value, 1000),
        default=[50, 100, 250, 500, 1000],
    )
    parser.add_argument(
        "--proof-batches", type=lambda value: bounded_sizes(value, 100), default=[25, 50, 100]
    )
    parser.add_argument(
        "--page-only",
        action="store_true",
        help="Stop after diagnostic page fill; no exact global metadata is produced",
    )
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("Use a positive repeat count")
    if args.first_batch is not None and not 1 <= args.first_batch <= 1000:
        parser.error("Use a first batch between 1 and 1000")
    if not 0 < args.execution_seconds <= 30:
        parser.error("Use an execution bound greater than zero and at most30 seconds")
    assert not (ROOT / f"adaptive-{args.label}.json").exists()
    state = load_state()
    reports = []
    for repeat in range(args.repeats):
        customer = state["customers"][repeat % 3]
        for batch in args.batches:
            for proof_batch in args.proof_batches:
                settings = Settings(
                    search_candidate_batch_max=batch,
                    search_verification_batch_size=proof_batch,
                    search_execution_seconds=args.execution_seconds,
                )
                engine, adapter = build_engine(settings), OpenSearch(settings)
                claims = verify_bearer("Bearer " + token(customer), settings)
                if args.memory:
                    import tracemalloc

                    tracemalloc.start()
                began = time.perf_counter()
                rss_samples = []
                page_fill_phases = None
                generation = pages = None
                count = 0
                first_page = []
                failure = None

                def sample_rss():
                    # Observed resident samples, separate from tracemalloc's
                    # optional, overhead-bearing Python allocation measurement.
                    for line in Path("/proc/self/status").read_text().splitlines():
                        if line.startswith("VmRSS:"):
                            rss_samples.append(int(line.split()[1]) * 1024)
                            break

                sample_rss()
                try:
                    with measuring(True) as phases:
                        try:
                            with execution_deadline(settings.search_execution_seconds):
                                with authenticated_transaction(
                                    engine.execution_options(isolation_level="REPEATABLE READ"),
                                    claims,
                                    compact=True,
                                ) as (c, _):
                                    generation = (
                                        c.execute(
                                            text(
                                                "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                                            ),
                                            {"tenant": customer["tenant"]},
                                        )
                                        .mappings()
                                        .one()
                                    )
                                    compiled_index_construction._verify_plan_binding(c, generation)
                                    artifact = compiled_index_construction._load_artifact(
                                        c, generation
                                    )
                                    request = ProfileSearchRequest(q=args.query, size=50)
                                    body, size, _ = compile_query(
                                        artifact, request, customer["tenant"]
                                    )
                                    now = c.execute(text("SELECT clock_timestamp()")).scalar_one()
                                    pages = DiagnosticCandidatePages(
                                        adapter,
                                        generation["physical_index"],
                                        freeze_time(body, now.isoformat()),
                                        customer["tenant"],
                                        settings,
                                        size,
                                        rich=True,
                                    )
                                    pages.first_batch = args.first_batch
                                    count = 0
                                    first_page = []
                                    with closing(iter(pages)) as batches:
                                        for hits in batches:
                                            verified = _verified(
                                                c,
                                                customer["tenant"],
                                                generation["generation_id"],
                                                hits,
                                                artifact.index_contract.schema_version,
                                                artifact.grouping.model_dump(mode="json")
                                                if artifact.grouping
                                                else None,
                                                batch_size=proof_batch,
                                                max_payload_bytes=min(
                                                    settings.search_batch_bytes,
                                                    settings.search_memory_bytes // 128,
                                                ),
                                            )
                                            eligible_hits = [
                                                h
                                                for h in verified
                                                if not offer_scope_required(artifact, request)
                                                or bool(
                                                    qualifying_offers(h, artifact, request, now)
                                                )
                                            ]
                                            eligible = len(eligible_hits)
                                            first_page.extend(
                                                {
                                                    "item_id": h["item_id"],
                                                    "title": h["title"],
                                                    "order": h["order"],
                                                }
                                                for h in eligible_hits[
                                                    : max(0, 50 - len(first_page))
                                                ]
                                            )
                                            count += eligible
                                            pages.observe(eligible, eligible)
                                            sample_rss()
                                            if (
                                                pages.page_fill_candidates is not None
                                                and page_fill_phases is None
                                            ):
                                                page_fill_phases = dict(phases or {})
                                            if (
                                                args.page_only
                                                and pages.page_fill_candidates is not None
                                            ):
                                                break
                        except (AcceptanceError, EngineFailure) as exc:
                            failure = {
                                "exception_class": type(exc).__name__,
                                "code": exc.error.code
                                if isinstance(exc, AcceptanceError)
                                else exc.code,
                            }
                        row = {
                            "tenant": customer["tenant"],
                            "repeat": repeat,
                            "candidate_batch_max": batch,
                            "diagnostic_first_batch": args.first_batch,
                            "proof_batch": proof_batch,
                            "execution_seconds": settings.search_execution_seconds,
                            "helper_sha256": hashlib.sha256(
                                Path(__file__).read_bytes()
                            ).hexdigest(),
                            "verified_eligible_count": count,
                            "succeeded": failure is None,
                            "failure": failure,
                            "complete_result_verified": failure is None and not args.page_only,
                            "client_wall_ms": (time.perf_counter() - began) * 1000,
                            "phases": dict(phases or {}),
                            "page_fill_phases": page_fill_phases,
                            "page_ids": [h["item_id"] for h in first_page],
                            "page_order_sha256": hashlib.sha256(
                                canonical_json(first_page).encode()
                            ).hexdigest(),
                            "generation_id": str(generation["generation_id"])
                            if generation is not None
                            else None,
                            "compiled_semantic_digest": generation["compiled_semantic_digest"]
                            if generation is not None
                            else None,
                            "page_fill_engine_requests_including_pit_open": (
                                page_fill_phases or {}
                            ).get("opensearch_count", 0),
                            "all_engine_requests_including_pit_open_close": (phases or {}).get(
                                "opensearch_count", 0
                            ),
                            "resident_sample_peak_bytes": max(rss_samples),
                            "resident_sample_baseline_bytes": rss_samples[0],
                            "process_cumulative_rss_high_water_bytes": resource.getrusage(
                                resource.RUSAGE_SELF
                            ).ru_maxrss
                            * 1024,
                            "resident_sampling_scope": "before request and after each bounded proof batch; high water is cumulative across this driver process",
                            "scope": "actual PIT retrieval and canonical verification; excludes cursor persistence, aggregation, HTTP and generator queue",
                            "scan_scope": "page_fill_only" if args.page_only else "complete_result",
                            "exact_global_metadata_produced": False,
                        }
                        fetched = pages.fetched if pages is not None else 0
                        row["candidates_per_page_result"] = fetched / max(1, min(50, count))
                        row["page_fill_candidates_per_result"] = (
                            (pages.page_fill_candidates or fetched) if pages is not None else 0
                        ) / max(1, min(50, count))
                        row["proof_input_rows_per_page_result"] = (phases or {}).get(
                            "proof_input_count", 0
                        ) / max(1, min(50, count))
                        row["page_fill_proof_input_rows_per_result"] = (page_fill_phases or {}).get(
                            "proof_input_count", 0
                        ) / max(1, min(50, count))
                        if args.memory:
                            _, peak = tracemalloc.get_traced_memory()
                            row["python_allocated_peak_bytes"] = peak
                            row["memory_instrumentation_overhead"] = True
                            tracemalloc.stop()
                        reports.append(row)
                        save(
                            f"adaptive-{args.label}.json",
                            {
                                "reports": reports,
                                "query": args.query,
                                "exact_total_requires_complete_scan": True,
                                "scan_scope": "page_fill_only"
                                if args.page_only
                                else "complete_result",
                                "completed": False,
                            },
                        )
                        print(row, flush=True)
                finally:
                    engine.dispose()
                    adapter.close()
    save(
        f"adaptive-{args.label}.json",
        {
            "reports": reports,
            "query": args.query,
            "exact_total_requires_complete_scan": True,
            "scan_scope": "page_fill_only" if args.page_only else "complete_result",
            "completed": True,
            "failed_runs": sum(not r["succeeded"] for r in reports),
        },
    )

    if any(not r["succeeded"] for r in reports):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
