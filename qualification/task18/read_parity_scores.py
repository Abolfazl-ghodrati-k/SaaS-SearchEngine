"""Read exact compiled query scores from the two owned physical generations."""

import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text

from search_platform.configuration.compiled_index_construction import _load_artifact
from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.profile import compile_query


def main():
    manifest = json.loads(Path("/evidence/finish-scale-manifest.json").read_text())
    tenant = manifest["tenants"][1]["tenant"]
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    adapter = OpenSearch(Settings())
    try:
        result = []
        with admin.connect() as c:
            rows = (
                c.execute(
                    text(
                        "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND generation_plan_id IN ('plan-1','plan-2') ORDER BY generation_plan_id"
                    ),
                    dict(t=tenant),
                )
                .mappings()
                .all()
            )
            for row in rows:
                artifact = _load_artifact(c, row)
                for query in ("shared", "loadbucket0000"):
                    body, _, _ = compile_query(
                        artifact, ProfileSearchRequest(q=query, size=4), tenant
                    )
                    response = adapter.request(
                        "POST", "/" + row["physical_index"] + "/_search", json=body
                    )
                    assert response.status_code == 200, response.text
                    hits = response.json()["hits"]
                    result.append(
                        dict(
                            plan=row["generation_plan_id"],
                            query=query,
                            total=hits["total"],
                            hits=[
                                dict(item=h["_source"]["item_id"], score=h["_score"])
                                for h in hits["hits"][:4]
                            ],
                        )
                    )
        path = Path("/evidence/finish-rebuild-physical-score-diagnostic.json")
        assert not path.exists()
        path.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result), flush=True)
    finally:
        admin.dispose()
        adapter.close()


if __name__ == "__main__":
    main()
