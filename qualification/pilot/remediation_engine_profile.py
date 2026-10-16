"""Profile the actual bounded PIT DSL separately from acceptance traffic."""

import argparse
import os
import time
from contextlib import closing

from common import ROOT, load_state, save, token
from sqlalchemy import text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.infrastructure.performance import measuring
from search_platform.search.candidates import CandidatePages, freeze_time
from search_platform.search.profile import _scan, _verified, compile_query
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default=os.environ.get("REMEDIATION_LABEL", "s1"))
    parser.add_argument("--scalable", action="store_true")
    args = parser.parse_args()
    label = args.label
    assert not (ROOT / f"engine-profile-{label}.json").exists()
    customer = load_state()["customers"][0]
    settings = Settings()
    engine, adapter = build_engine(settings), OpenSearch(settings)
    claims = verify_bearer("Bearer " + token(customer), settings)
    original = adapter.request
    details = []

    def request(method, path, **kwargs):
        if method == "POST" and path == "/_search":
            kwargs["json"] = {**kwargs["json"], "profile": True}
        started = time.perf_counter()
        response = original(method, path, **kwargs)
        if method == "POST" and path == "/_search":
            payload = response.json()
            details.append(
                {
                    "dsl": kwargs["json"],
                    "status": response.status_code,
                    "client_ms": (time.perf_counter() - started) * 1000,
                    "took_ms": payload.get("took"),
                    "bytes": len(response.content),
                    "profile": payload.get("profile"),
                }
            )
        return response

    adapter.request = request
    try:
        results = []
        with authenticated_transaction(engine, claims, compact=True) as (c, _):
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
            artifact = compiled_index_construction._load_artifact(c, generation)
            for name, query in [
                ("exact", {"q": "Sentinel"}),
                ("moderate", {"q": "گوشی سامسونگ"}),
                ("broad", {"q": "کالای"}),
                (
                    "structured",
                    {
                        "q": "کالای",
                        "currency": "IRR",
                        "amount_scale": 0,
                        "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
                    },
                ),
            ]:
                body, size, _ = compile_query(
                    artifact, ProfileSearchRequest(**query, size=50), customer["tenant"]
                )
                try:
                    count = verified_count = 0
                    verification_ms = 0
                    grouping = (
                        artifact.grouping.model_dump(mode="json") if artifact.grouping else None
                    )
                    with measuring(True) as phases:
                        if args.scalable:
                            now = c.execute(text("SELECT clock_timestamp()")).scalar_one()
                            pages = CandidatePages(
                                adapter,
                                generation["physical_index"],
                                freeze_time(body, now.isoformat()),
                                customer["tenant"],
                                settings,
                                size,
                                rich=True,
                            )
                            batches = iter(pages)
                        else:
                            batches = (
                                hits
                                for hits in [
                                    _scan(
                                        adapter,
                                        generation["physical_index"],
                                        body,
                                        customer["tenant"],
                                        rich=True,
                                    )
                                ]
                            )
                        with closing(batches):
                            for hits in batches:
                                start = time.perf_counter()
                                verified = _verified(
                                    c,
                                    customer["tenant"],
                                    generation["generation_id"],
                                    hits,
                                    artifact.index_contract.schema_version,
                                    grouping,
                                    max_payload_bytes=min(
                                        settings.search_batch_bytes,
                                        settings.search_memory_bytes // 128,
                                    )
                                    if args.scalable
                                    else None,
                                )
                                verification_ms += (time.perf_counter() - start) * 1000
                                count += len(hits)
                                verified_count += len(verified)
                                if args.scalable:
                                    pages.observe(len(verified), len(verified))
                    results.append(
                        {
                            "cohort": name,
                            "candidates": count,
                            "verified": verified_count,
                            "verification_ms": verification_ms,
                            "phases": dict(phases or {}),
                        }
                    )
                except AcceptanceError as exc:
                    results.append({"cohort": name, "status": exc.status, "code": exc.error.code})
                except EngineFailure as exc:
                    results.append({"cohort": name, "status": 503, "code": exc.code})
        stats = {}
        for name, path in [
            ("nodes", "/_nodes/stats"),
            ("indices", f"/{generation['physical_index']}/_stats"),
            ("segments", f"/{generation['physical_index']}/_segments"),
        ]:
            response = original("GET", path)
            assert response.status_code == 200
            stats[name] = response.json()
        save(
            f"engine-profile-{label}.json",
            {
                "runtime": "3.8.0",
                "profile_overhead": True,
                "scalable_candidate_traversal": args.scalable,
                "scope": "engine profile and bounded canonical proofs; excludes HTTP, snapshot persistence and aggregation",
                "results": results,
                "requests": details,
                "stats": stats,
            },
        )
        print(results, flush=True)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
