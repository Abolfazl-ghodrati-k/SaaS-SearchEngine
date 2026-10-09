"""Crash a separate API-equivalent process on either side of retirement commit."""

import os
from uuid import UUID

from search_platform.configuration.settings import Settings
from search_platform.indexing.retirement import request
from search_platform.infrastructure.database import build_engine
from search_platform.tenancy.authentication import verify_bearer


def checkpoint(stage: str) -> None:
    if stage == os.environ["RETIREMENT_CRASH_STAGE"]:
        os._exit(23)


if __name__ == "__main__":
    settings = Settings()
    engine = build_engine(settings)
    request(
        engine,
        verify_bearer("Bearer " + os.environ["RETIREMENT_TOKEN"], settings),
        UUID(os.environ["RETIREMENT_GENERATION"]),
        UUID(os.environ["RETIREMENT_ID"]),
        "retirement-crash-probe",
        checkpoint=checkpoint,
    )
    checkpoint("after_commit")
