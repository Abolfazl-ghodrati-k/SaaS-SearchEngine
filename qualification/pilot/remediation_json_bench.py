"""Compare decoders on actual canonical JSON without changing persisted hashes."""

import json
import time

from common import ROOT, load_state, token
from pydantic_core import from_json
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    customer = load_state()["customers"][0]
    settings = Settings()
    engine = build_engine(settings)
    try:
        claims = verify_bearer("Bearer " + token(customer), settings)
        with authenticated_transaction(engine, claims, compact=True) as (c, _):
            values = (
                c.execute(
                    text(
                        "SELECT catalog::text FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))"
                    ),
                    {
                        "tenant": customer["tenant"],
                        "items": [f"PRD-{i:04d}" for i in range(1, 101)],
                    },
                )
                .scalars()
                .all()
            )
        values = [v for v in values if v is not None]
        assert 1 <= len(values) <= 100
        for value in values:
            assert json.loads(value) == from_json(value)
        timings = {}
        for label, decoder in [("stdlib", json.loads), ("pydantic_core", from_json)]:
            samples = []
            for _ in range(7):
                start = time.perf_counter()
                for _ in range(25):
                    for value in values:
                        decoder(value)
                samples.append(time.perf_counter() - start)
            timings[label] = samples
        (ROOT / "json-decoder-bench.json").write_text(
            json.dumps(
                {
                    "rows": len(values),
                    "total_bytes": sum(len(v.encode()) for v in values),
                    "timings": timings,
                },
                indent=2,
            )
        )
        print(timings, flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
