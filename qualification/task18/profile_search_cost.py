"""Read-only direct profile of configured search over the frozen scale corpus."""

import cProfile
import json
import os
import pstats
from pathlib import Path
from time import thread_time

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.admission import budget
from search_platform.search.profile import execute
from search_platform.tenancy.authentication import Claims

settings = Settings()
engine = build_engine(settings)
adapter = OpenSearch(settings)
manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
profiler = (
    cProfile.Profile(timer=thread_time) if os.environ.get("PROFILE_CPU") else cProfile.Profile()
)
try:
    profiler.enable()
    for i in range(100):
        tenant = manifest["tenants"][i]
        claims = Claims(
            tenant_id=tenant["tenant"],
            source_id=tenant["source"],
            sub=tenant["principal"],
            credential_version=tenant["credential_version"],
            exp=9999999999,
            iat=1,
            nbf=1,
        )
        request = ProfileSearchRequest(
            q="shared", size=1, sort={"field": "identifier", "direction": "asc"}
        )
        with budget(engine, claims) as connection:
            result = execute(connection, adapter, settings, claims, request)
        while result.next_cursor:
            with budget(engine, claims) as connection:
                result = execute(
                    connection,
                    adapter,
                    settings,
                    claims,
                    request.model_copy(update={"cursor": result.next_cursor}),
                )
    profiler.disable()
    pstats.Stats(profiler).sort_stats("cumtime").print_stats(65)
finally:
    adapter.close()
    engine.dispose()
