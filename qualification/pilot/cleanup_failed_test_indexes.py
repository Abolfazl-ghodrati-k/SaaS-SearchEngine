"""Remove only exact orphan indexes proven added by this failed test run."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--proof", default="test-owned-orphans.json")
    parser.add_argument("--result", default="test-owned-orphan-cleanup.json")
    args = parser.parse_args()
    assert Path(args.proof).name == args.proof and Path(args.result).name == args.result
    root = Path("/evidence")
    proof = json.loads((root / args.proof).read_text())
    assert hashlib.sha256((root / proof["log"]).read_bytes()).hexdigest() == proof["log_sha256"]
    # This helper is deliberately limited to the test stack, never the pilot
    # or any configured production endpoint.
    assert "test-postgres:" in os.environ["TEST_ADMIN_URL"]
    settings = Settings()
    assert "test-opensearch:" in settings.opensearch_url
    engine = create_engine(os.environ["TEST_ADMIN_URL"])
    adapter = OpenSearch(settings)
    results = []
    try:
        actual = {
            row["index"]: row["uuid"]
            for row in adapter.request("GET", "/_cat/indices?format=json&h=index,uuid").json()
        }
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT current_database()")).scalar_one() == "search_test"
            )
            for index in proof["indexes"]:
                name = index["name"]
                assert re.fullmatch(r"sp-title-v1-[0-9a-f]{32}", name)
                generation = UUID(name.removeprefix("sp-title-v1-"))
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM platform.search_generation WHERE generation_id=:generation"
                        ),
                        {"generation": generation},
                    ).scalar_one()
                    == 0
                )
                if name not in actual:
                    results.append({**index, "result": "already_absent"})
                    continue
                assert actual[name] == index["uuid"], "Identity changed; do not delete"
                response = adapter.request("DELETE", "/" + name)
                assert response.status_code == 200 and response.json()["acknowledged"]
                results.append({**index, "result": "deleted_exact_orphan"})
        remaining = {
            row["index"]
            for row in adapter.request("GET", "/_cat/indices?format=json&h=index,uuid").json()
        }
        assert not remaining.intersection(index["name"] for index in proof["indexes"])
        (root / args.result).write_text(json.dumps(results, indent=2))
        print(json.dumps(results))
    finally:
        engine.dispose()
        adapter.close()


if __name__ == "__main__":
    main()
