"""Request-local SQL and Python profiling; preserves the authenticated serving path.

Run in pilot-driver with REMEDIATION_LABEL and REMEDIATION_OUTPUT set. Timers
overlap (SQL is included in verification) and are diagnostic, not acceptance.
"""

import cProfile
import importlib.metadata
import io
import json
import os
import pstats
import time
from pathlib import Path
from unittest.mock import patch

from common import API, load_state, token
from sqlalchemy import event, text

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search import profile
from search_platform.search.admission import budget
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    output = Path(os.environ.get("REMEDIATION_OUTPUT", "/evidence/remediation"))
    output.mkdir(parents=True, exist_ok=True)
    label = os.environ.get("REMEDIATION_LABEL", "baseline")
    customer = load_state()["customers"][0]
    settings = Settings(database_pool_size=1)
    engine, adapter, api = build_engine(settings), OpenSearch(settings), API(customer)
    claims = verify_bearer("Bearer " + token(customer), settings)
    queries = [
        ("exact", {"q": "Sentinel", "facets": ["source"]}),
        ("moderate", {"q": "گوشی سامسونگ", "size": 20}),
        ("broad", {"q": "کالای", "size": 20}),
        (
            "filtered",
            {
                "q": "کالای",
                "size": 20,
                "currency": "IRR",
                "amount_scale": 0,
                "filters": [
                    {"field": "stock", "operator": "equals", "value": "in_stock"},
                    {"field": "price", "operator": "range", "value": {"gte": 5000000}},
                ],
            },
        ),
    ]
    records = []
    sql = []

    def before(conn, cursor, statement, parameters, context, executemany):
        context.remediation_start = time.perf_counter()

    def after(conn, cursor, statement, parameters, context, executemany):
        sql.append(
            {
                "statement": statement,
                "milliseconds": (time.perf_counter() - context.remediation_start) * 1000,
                "rows": cursor.rowcount,
            }
        )

    event.listen(engine, "before_cursor_execute", before)
    event.listen(engine, "after_cursor_execute", after)
    original_scan, original_verify, original_request = (
        profile._scan,
        profile._verified,
        adapter.request,
    )
    original_connect = engine.connect
    try:
        for name, query in queries:
            for repetition in range(4):
                sql.clear()
                phases = {}
                calls = []
                checkouts = []

                def connect():
                    start = time.perf_counter()
                    connection = original_connect()
                    checkouts.append((time.perf_counter() - start) * 1000)
                    return connection

                def scan(*args, **kwargs):
                    start = time.perf_counter()
                    result = original_scan(*args, **kwargs)
                    phases["scan_ms"] = (time.perf_counter() - start) * 1000
                    phases["candidates"] = len(result)
                    return result

                def verify(*args, **kwargs):
                    start = time.perf_counter()
                    result = original_verify(*args, **kwargs)
                    phases["verification_ms"] = (time.perf_counter() - start) * 1000
                    phases["verified"] = len(result)
                    return result

                def request(method, path, **kwargs):
                    start = time.perf_counter()
                    response = original_request(method, path, **kwargs)
                    calls.append(
                        {
                            "method": method,
                            "path": path,
                            "milliseconds": (time.perf_counter() - start) * 1000,
                            "status": response.status_code,
                            "engine_took_ms": response.json().get("took"),
                        }
                    )
                    return response

                start = time.perf_counter()
                public = api.search(query)
                phases["http_ms"] = (time.perf_counter() - start) * 1000
                if public["next_cursor"]:
                    start = time.perf_counter()
                    api.post(
                        "/v1/search/cursors/release",
                        {"cursor": public["next_cursor"]},
                        statuses=(204,),
                    )
                    phases["http_release_ms"] = (time.perf_counter() - start) * 1000
                profiler = cProfile.Profile()
                start = time.perf_counter()
                with (
                    patch.object(profile, "_scan", scan),
                    patch.object(profile, "_verified", verify),
                    patch.object(adapter, "request", request),
                    patch.object(engine, "connect", connect),
                ):
                    if repetition == 3:
                        profiler.enable()
                    with budget(engine, claims) as connection:
                        result = profile.execute(
                            connection, adapter, settings, claims, ProfileSearchRequest(**query)
                        )
                    phases["operation_ms"] = (time.perf_counter() - start) * 1000
                    start = time.perf_counter()
                    result.model_dump_json()
                    phases["serialization_ms"] = (time.perf_counter() - start) * 1000
                    if result.next_cursor:
                        start = time.perf_counter()
                        profile.release_cursor(engine, settings, claims, result.next_cursor)
                        phases["release_ms"] = (time.perf_counter() - start) * 1000
                    profiler.disable()
                assert result.item_total == public["item_total"]
                phases.update(sql_ms=sum(s["milliseconds"] for s in sql), sql_count=len(sql))
                phases.update(pool_checkout_ms=sum(checkouts), pool_checkouts=len(checkouts))
                records.append(
                    {
                        "query": name,
                        "repetition": repetition,
                        **phases,
                        "sql": list(sql),
                        "engine": calls,
                    }
                )
                if repetition == 3:
                    stream = io.StringIO()
                    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(55)
                    (output / f"{label}-{name}.txt").write_text(stream.getvalue())
        with authenticated_transaction(engine, claims, compact=True) as (connection, _):
            generation = connection.execute(
                text(
                    "SELECT generation_id FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                ),
                {"tenant": claims.tenant_id},
            ).scalar_one()
            items = [f"PRD-{i:04d}" for i in range(1, 101)]
            plans = {}
            for name, statement in [
                (
                    "visibility",
                    "SELECT * FROM platform.search_candidate_proofs(:tenant,:generation,CAST(:items AS text[]))",
                ),
                (
                    "catalog",
                    "SELECT * FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))",
                ),
            ]:
                plans[name] = connection.execute(
                    text("EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) " + statement),
                    {"tenant": claims.tenant_id, "generation": generation, "items": items},
                ).scalar_one()
            plans["role"] = dict(
                connection.execute(
                    text("SELECT current_user, current_setting('app.tenant_id') AS tenant")
                )
                .mappings()
                .one()
            )
            (output / f"{label}-plans.json").write_text(json.dumps(plans, indent=2))
        versions = {
            p: importlib.metadata.version(p)
            for p in ["fastapi", "starlette", "sqlalchemy", "psycopg", "httpx", "pytest"]
        }
        (output / f"{label}.json").write_text(
            json.dumps({"versions": versions, "records": records}, indent=2)
        )
        print(
            json.dumps(
                [{k: v for k, v in r.items() if k not in ("sql", "engine")} for r in records]
            ),
            flush=True,
        )
    finally:
        engine.dispose()
        adapter.close()
        api.client.close()


if __name__ == "__main__":
    main()
