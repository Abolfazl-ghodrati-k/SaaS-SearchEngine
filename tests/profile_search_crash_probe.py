"""Real process death before/after durable result-session commit."""

import os
import signal

from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search import profile
from search_platform.search.profile import execute
from search_platform.tenancy.authentication import verify_bearer

settings = Settings()
engine = build_engine(settings)
adapter = OpenSearch(settings)
claims = verify_bearer("Bearer " + os.environ["PROFILE_TOKEN"], settings)
profile.secrets.token_urlsafe = lambda _: os.environ["PROFILE_NONCE"]


def checkpoint(stage):
    if stage == os.environ["PROFILE_CRASH_STAGE"]:
        os.kill(os.getpid(), signal.SIGKILL)


execute(
    engine,
    adapter,
    settings,
    claims,
    ProfileSearchRequest(q="shared", size=1),
    checkpoint=checkpoint,
)
raise AssertionError("Expected process termination did not happen")
