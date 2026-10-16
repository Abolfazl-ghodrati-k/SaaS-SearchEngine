"""Measure bounded cursor fetch sizes separately from canonical function bounds."""

import argparse
import time

from common import ROOT, load_state, save, token
from scalability_queries import ALL_QUERY, canonical_oracle
from sqlalchemy import text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.indexing.store import lock_resource
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.infrastructure.performance import measuring
from search_platform.search import scalable
from search_platform.search.exact_snapshot import decode, release, restore
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    output = f"cursor-restore-{args.label}.json"
    assert not (ROOT / output).exists()
    settings = Settings(search_scalable_enabled=True)
    report = {
        "scope": "Direct streamed restoration; excludes HTTP/global aggregation. Diagnostic timers enabled; not performance qualification.",
        "canonical_function_batch_size": settings.search_verification_batch_size,
        "payload_bytes": min(settings.search_batch_bytes, settings.search_memory_bytes // 128),
        "samples": [],
        "completed": False,
    }
    engine, adapter = build_engine(settings), OpenSearch(settings)
    try:
        for repeat in range(args.repeats):
            customer = load_state()["customers"][repeat % 3]
            expected = canonical_oracle(customer)
            assert len(expected) == args.count
            expected_ids = [r["item_id"] for r in expected]
            claims = verify_bearer("Bearer " + token(customer), settings)
            initial = scalable.run(
                engine,
                adapter,
                settings,
                claims,
                ProfileSearchRequest(
                    q=ALL_QUERY, size=50, sort={"field": "identifier", "direction": "asc"}
                ),
            )
            assert initial.item_total == args.count and initial.next_cursor
            token_hash = decode(initial.next_cursor, settings)[0]
            try:
                # Rotate order to avoid always giving the same size the coldest run.
                sizes = [25, 50, 100, 250, 500, 1000]
                sizes = sizes[repeat % len(sizes) :] + sizes[: repeat % len(sizes)]
                for fetch_size in sizes:
                    restored_ids = []
                    began = time.perf_counter()
                    with measuring(True) as counters:
                        with authenticated_transaction(
                            engine.execution_options(isolation_level="REPEATABLE READ"),
                            claims,
                            compact=True,
                        ) as (connection, _):
                            snapshot = (
                                connection.execute(
                                    text(
                                        "SELECT generation_id,ready,expires_at>clock_timestamp() AS live FROM platform.exact_search_snapshot WHERE token_hash=:token"
                                    ),
                                    {"token": token_hash},
                                )
                                .mappings()
                                .one()
                            )
                            assert snapshot["ready"] and snapshot["live"]
                            generation = (
                                connection.execute(
                                    text(
                                        "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND generation_id=:generation AND state='active'"
                                    ),
                                    {
                                        "tenant": customer["tenant"],
                                        "generation": snapshot["generation_id"],
                                    },
                                )
                                .mappings()
                                .one()
                            )
                            lock_resource(connection, generation["generation_id"], shared=True)
                            compiled_index_construction._verify_plan_binding(connection, generation)
                            artifact = compiled_index_construction._load_artifact(
                                connection, generation
                            )
                            grouping = (
                                artifact.grouping.model_dump(mode="json")
                                if artifact.grouping
                                else None
                            )
                            statement = text(
                                "SELECT proof FROM platform.exact_search_snapshot_item WHERE token_hash=:token ORDER BY ordinal"
                            ).execution_options(yield_per=fetch_size)
                            with connection.execute(statement, {"token": token_hash}).yield_per(
                                fetch_size
                            ) as rows:
                                for partition in rows.partitions(fetch_size):
                                    hits = restore(
                                        connection,
                                        customer["tenant"],
                                        generation["generation_id"],
                                        [r[0] for r in partition],
                                        artifact.index_contract.schema_version,
                                        grouping,
                                        settings.search_verification_batch_size,
                                        max_payload_bytes=report["payload_bytes"],
                                    )
                                    restored_ids.extend(hit["item_id"] for hit in hits)
                    assert restored_ids == expected_ids
                    report["samples"].append(
                        {
                            "repeat": repeat,
                            "tenant": customer["tenant"],
                            "fetch_size": fetch_size,
                            "elapsed_ms": (time.perf_counter() - began) * 1000,
                            "restored_count": len(restored_ids),
                            "counters": counters,
                        }
                    )
                    save(output, report)
            finally:
                release(engine, claims, token_hash)
        report["completed"] = True
        save(output, report)
        print({"completed": True, "samples": len(report["samples"])}, flush=True)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
