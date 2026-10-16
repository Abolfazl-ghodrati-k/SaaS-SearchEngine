"""Bounded diagnostic of the same authenticated serving path; not qualification traffic."""

import cProfile
import io
import pstats
import time

from common import API, ROOT, load_state, save, token

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.admission import budget
from search_platform.search.profile import execute, release_cursor
from search_platform.tenancy.authentication import verify_bearer


def main():
    customer = load_state()["customers"][0]
    settings = Settings(database_pool_size=1)
    engine, adapter = build_engine(settings), OpenSearch(settings)
    api = API(customer)
    claims = verify_bearer("Bearer " + token(customer), settings)
    measurements = []
    try:
        for name, query in [
            ("sentinel", {"q": "Sentinel", "facets": ["source"]}),
            ("broad", {"q": "گوشی سامسونگ", "size": 20}),
            (
                "offer-filtered",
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
        ]:
            start = time.perf_counter()
            public = api.search(query)
            public_seconds = time.perf_counter() - start
            if public["next_cursor"]:
                api.post(
                    "/v1/search/cursors/release", {"cursor": public["next_cursor"]}, statuses=(204,)
                )
            profiler = cProfile.Profile()
            start = time.perf_counter()
            profiler.enable()
            with budget(engine, claims) as connection:
                result = execute(
                    connection, adapter, settings, claims, ProfileSearchRequest(**query)
                )
            if result.next_cursor:
                release_cursor(engine, settings, claims, result.next_cursor)
            profiler.disable()
            seconds = time.perf_counter() - start
            output = io.StringIO()
            pstats.Stats(profiler, stream=output).sort_stats("cumulative").print_stats(50)
            (ROOT / ("search-profile-" + name + ".txt")).write_text(output.getvalue())
            assert result.item_total == public["item_total"]
            measurements.append(
                {
                    "query": name,
                    "public_http_seconds": public_seconds,
                    "diagnostic_seconds": seconds,
                    "items": result.item_total,
                }
            )
        save("search-profile.json", measurements)
        print(measurements, flush=True)
    finally:
        engine.dispose()
        adapter.close()
        api.client.close()


if __name__ == "__main__":
    main()
