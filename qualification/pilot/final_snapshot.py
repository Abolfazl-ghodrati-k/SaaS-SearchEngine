"""Verify complete current catalogs through HTTP and capture operator-only settings."""

from common import API, admin_engine, load_state, ranks, save
from load import semantic
from sqlalchemy import text


def main():
    state = load_state()
    result = {"customers": []}
    for customer in state["customers"]:
        api = API(customer)
        query = {
            "q": "کالای نمونه آزمونرتبه افزوده بازیابی",
            "size": 100,
            "sort": {"field": "identifier", "direction": "asc"},
        }
        seen = []
        release = None
        while True:
            response = api.search(query)
            semantic(customer, response)
            seen.extend(ranks(response))
            release = release or response["next_cursor"]
            if not response["next_cursor"]:
                break
            query["cursor"] = response["next_cursor"]
        assert len(seen) == len(set(seen)) == len(customer["expected"])
        assert set(seen) == set(customer["expected"])
        if release:
            api.post("/v1/search/cursors/release", {"cursor": release}, statuses=(204,))
        result["customers"].append(
            {
                "tenant": customer["tenant"],
                "live_items": len(seen),
                "ids": seen,
                "generation_id": response["generation_id"],
                "compiled_semantic_digest": response["compiled_semantic_digest"],
                "membership_and_all_titles_verified": True,
            }
        )
        api.client.close()
    engine = admin_engine()
    try:
        with engine.connect() as connection:
            result["database"] = {
                "schema_head": connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one(),
                "search_budget": dict(
                    connection.execute(
                        text(
                            "SELECT global_rate,tenant_rate,global_capacity,tenant_capacity "
                            "FROM platform.search_budget_policy WHERE singleton"
                        )
                    )
                    .mappings()
                    .one()
                ),
                "canonical_counts": [
                    dict(row)
                    for row in connection.execute(
                        text(
                            "SELECT tenant_id,lifecycle,count(*) AS count FROM platform.canonical_item "
                            "GROUP BY tenant_id,lifecycle ORDER BY tenant_id,lifecycle"
                        )
                    ).mappings()
                ],
            }
    finally:
        engine.dispose()
    save("final-catalog-snapshot.json", result)
    print([(row["tenant"], row["live_items"]) for row in result["customers"]])


if __name__ == "__main__":
    main()
