"""Adversarial HTTP operations, real RLS pool reuse, concurrent CAS and rollback."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import jwt
from common import API, ROOT, admin_engine, load_state, ranks, save, token
from journey import item_body
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.database import build_engine
from search_platform.projection.store import worker_transaction
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def isolation(state):
    customers = state["customers"]
    records = []
    for index, customer in enumerate(customers):
        foreign = customers[(index + 1) % 3]
        api, other = API(customer), API(foreign)
        foreign_generation = foreign["generations"]["2"]["construction"]["generation_id"]
        for method, path, body, expected in [
            ("GET", "/v1/receipts/" + foreign["ingestion"]["receipts"][0], None, (404,)),
            ("GET", f"/v1/generations/{foreign_generation}/validation", None, (404,)),
            ("POST", f"/v1/generations/{foreign_generation}/activate", {}, (404,)),
            (
                "POST",
                "/v1/generation-rollbacks",
                {"rollback_id": str(uuid4()), "target_generation_id": foreign_generation},
                (404,),
            ),
        ]:
            # Legacy activation endpoint requires a UUID request header.
            result = api.request(
                method,
                path,
                body,
                statuses=expected,
                key=body.get("rollback_id", str(uuid4())) if body else str(uuid4()),
            )
            records.append({"tenant": customer["tenant"], "case": path, "result": result})
        product = {"item_id": "FOREIGN", "payload": {"title": "forbidden"}}
        body = item_body(customer, product)
        for change in ({"tenant_id": foreign["tenant"]}, {"source_id": "foreign-source"}):
            value = api.request(
                "POST", "/v1/canonical/mutations", {**body, **change}, statuses=(403,)
            )
            records.append({"case": "body_identifier_authority", "result": value})
        # Same item ID exists in both tenants. Foreign incarnation cannot overwrite it.
        other_state = other.get("/v1/canonical/entities/item/PRD-0001")
        body = item_body(
            customer,
            {"item_id": "PRD-0001", "payload": {"title": "forbidden"}},
            operation="replace",
            state=other_state,
            event="foreign-incarnation",
        )
        api.request("POST", "/v1/canonical/mutations", body, statuses=(409,))
        # Valid issuer signature with mismatched source principal is denied by PostgreSQL.
        settings = Settings()
        claims = jwt.decode(
            token(customer),
            settings.auth_signing_key.get_secret_value(),
            algorithms=["HS256"],
            audience=settings.auth_audience,
        )
        claims["tenant_id"] = foreign["tenant"]
        forged_authority = jwt.encode(
            claims, settings.auth_signing_key.get_secret_value(), algorithm="HS256"
        )
        api.request(
            "GET", "/v1/canonical/owned-item-scope", bearer=forged_authority, statuses=(401,)
        )
        page = other.search({"q": "آزمونرتبه", "size": 1})
        api.request(
            "POST",
            "/v1/search",
            {"q": "آزمونرتبه", "size": 1, "cursor": page["next_cursor"]},
            statuses=(400,),
        )
        denied = api.request(
            "POST", "/v1/search/cursors/release", {"cursor": page["next_cursor"]}, statuses=(404,)
        )
        records.append({"case": "foreign_cursor_release", "result": denied})
        other.post("/v1/search/cursors/release", {"cursor": page["next_cursor"]}, statuses=(204,))
        api.request(
            "POST", "/v1/search", {"q": "Sentinel", "tenant_id": foreign["tenant"]}, statuses=(400,)
        )
        empty = api.request(
            "POST",
            "/v1/search",
            {
                "q": "Sentinel",
                "filters": [{"field": "source", "operator": "equals", "value": "foreign-source"}],
            },
            statuses=(200,),
        )
        assert not empty["items"]
        # Identical registry ID means reads resolve to the authorized tenant, not the foreign one.
        config = api.get("/v1/lexical-registries/pilot/revisions/2")
        assert config["tenant_id"] == customer["tenant"]
        configured = {
            field["path"]: field["weight"]
            for field in config["normalized_configuration"]["fields"]
            if field["searchable"] and field["path"] in ("title", "brand_name", "description")
        }
        assert [configured[path] for path in ("title", "brand_name", "description")] == customer[
            "generations"
        ]["2"]["weights"]
        canonical = api.get("/v1/canonical/entities/item/PRD-0001")
        assert canonical["tenant_id"] == customer["tenant"]
        assert canonical["entity"]["incarnation"] != other_state["entity"]["incarnation"]
        api.client.close()
        other.client.close()
    return records


def rls(customers):
    admin = admin_engine()
    with admin.connect() as connection:
        tables = [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity,has_table_privilege('search_app',c.oid,'SELECT') AS runtime_read FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='platform' AND c.relkind IN ('r','p') AND NOT c.relispartition ORDER BY c.relname"
                )
            ).mappings()
        ]
        roles = [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT rolname,rolsuper,rolbypassrls FROM pg_roles WHERE rolname IN ('search_app','search_worker')"
                )
            ).mappings()
        ]
    assert all(not row["rolsuper"] and not row["rolbypassrls"] for row in roles)
    assert all(row["relrowsecurity"] and row["relforcerowsecurity"] for row in tables), tables
    engine = build_engine(Settings(database_pool_size=1))
    checked = []
    for attempt in range(12):
        customer = customers[attempt % 3]
        foreign = customers[(attempt + 1) % 3]
        claims = verify_bearer("Bearer " + token(customer), Settings())
        try:
            with authenticated_transaction(engine, claims) as (connection, _):
                for table in tables:
                    if not table["runtime_read"] or table["relname"] == "search_budget_policy":
                        continue
                    exists = connection.execute(
                        text(
                            "SELECT 1 FROM information_schema.columns WHERE table_schema='platform' AND table_name=:name AND column_name='tenant_id'"
                        ),
                        {"name": table["relname"]},
                    ).scalar_one_or_none()
                    if exists:
                        count = connection.execute(
                            text(
                                f"SELECT count(*) FROM platform.{table['relname']} WHERE tenant_id=:foreign"
                            ),
                            {"foreign": foreign["tenant"]},
                        ).scalar_one()
                        assert count == 0, (table, count)
                        checked.append(table["relname"])
                own = (
                    connection.execute(
                        text("SELECT DISTINCT tenant_id FROM platform.canonical_item")
                    )
                    .scalars()
                    .all()
                )
                assert own == [customer["tenant"]], own
                if attempt % 2 == 0:
                    raise RuntimeError("deliberate rollback")
        except RuntimeError as exc:
            assert str(exc) == "deliberate rollback"
        with engine.connect() as connection:
            context = connection.execute(
                text(
                    "SELECT current_setting('app.tenant_id',true),current_setting('app.source_id',true)"
                )
            ).one()
            assert all(value in (None, "") for value in context), context
    engine.dispose()
    worker = build_engine(
        Settings(database_url=os.environ["TEST_WORKER_URL"], database_pool_size=1)
    )
    for index, customer in enumerate(customers):
        with worker_transaction(worker, customer["tenant"]) as connection:
            foreign = customers[(index + 1) % 3]["tenant"]
            assert (
                connection.execute(
                    text("SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:foreign"),
                    {"foreign": foreign},
                ).scalar_one()
                == 0
            )
            assert connection.execute(
                text("SELECT DISTINCT tenant_id FROM platform.canonical_item")
            ).scalars().all() == [customer["tenant"]]
        with worker.connect() as connection:
            assert connection.execute(
                text("SELECT current_setting('app.tenant_id',true)")
            ).scalar_one() in (None, "")
    worker.dispose()
    admin.dispose()
    return {
        "tables": tables,
        "roles": roles,
        "runtime_read_tables_tested": sorted(set(checked)),
        "pooled_transactions": 12,
        "pool_size": 1,
        "deliberate_rollbacks": 6,
        "worker_scoped_transactions": 3,
    }


def wait_search(api, query, check):
    until = time.monotonic() + 120
    while time.monotonic() < until:
        value = api.search(query)
        if check(value):
            return value
        time.sleep(0.5)
    raise TimeoutError((query, value))


def mutations(customer):
    api = API(customer)
    workflow_file = ROOT / ("mutation-checkpoints-" + customer["slug"] + ".json")
    import json

    checkpoint = json.loads(workflow_file.read_text()) if workflow_file.exists() else {}

    def frozen(name, make):
        if name not in checkpoint:
            checkpoint[name] = make()
            save(workflow_file.name, checkpoint)
        return checkpoint[name]

    new = {"item_id": "PRD-NEW", "payload": {"title": "افزوده " + customer["slug"]}}
    created = api.post("/v1/canonical/mutations", item_body(customer, new))
    customer["expected"]["PRD-NEW"] = new["payload"]["title"]
    duplicate = api.post("/v1/canonical/mutations", item_body(customer, new))
    assert duplicate["duplicate"] and duplicate["receipt_id"] == created["receipt_id"]
    api.post(
        "/v1/publications",
        {
            "schema_version": "1.0",
            "publication_id": "publish-new",
            "authority_generation": 1,
            "scope_epoch": 1,
            "scope": {"scope_id": "items", "item_ids": ["PRD-NEW"]},
        },
    )
    wait_search(api, {"q": "افزوده"}, lambda r: ranks(r) == ["PRD-NEW"])
    original = frozen("update-original", lambda: api.get("/v1/canonical/entities/item/PRD-0007"))
    updated = {
        "item_id": "PRD-0007",
        "payload": {**original["domains"][0]["payload"], "title": "ویرایش " + customer["slug"]},
    }
    body = item_body(
        customer, updated, operation="replace", state=original, event="replace-shared-id"
    )
    result = api.post("/v1/canonical/mutations", body)
    customer["expected"]["PRD-0007"] = updated["payload"]["title"]
    assert api.post("/v1/canonical/mutations", body)["duplicate"]
    api.request("POST", "/v1/canonical/mutations", {**body, "event_id": "stale"}, statuses=(409,))
    wait_search(api, {"q": "ویرایش"}, lambda r: ranks(r) == ["PRD-0007"])
    deleted = frozen("delete-original", lambda: api.get("/v1/canonical/entities/item/PRD-0008"))
    delete = item_body(
        customer, {"item_id": "PRD-0008"}, operation="delete", state=deleted, event="delete"
    )
    api.post("/v1/canonical/mutations", delete)
    api.post("/v1/canonical/mutations", delete)
    customer["expected"].pop("PRD-0008")
    assert api.get("/v1/canonical/entities/item/PRD-0008")["lifecycle"] == "tombstoned"
    assert not api.search(
        {
            "q": "کالا",
            "filters": [{"field": "identifier", "operator": "equals", "value": "PRD-0008"}],
        }
    )["items"]
    original = frozen("race-original", lambda: api.get("/v1/canonical/entities/item/PRD-0009"))

    def compete(i):
        writer = API(customer)
        body = item_body(
            customer,
            {
                "item_id": "PRD-0009",
                "payload": {
                    **original["domains"][0]["payload"],
                    "title": f"رقابت {customer['slug']} {i}",
                },
            },
            operation="replace",
            state=original,
            event="race-" + str(i),
        )
        value = writer.request("POST", "/v1/canonical/mutations", body, statuses=(200, 202, 409))
        writer.client.close()
        return value

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(compete, (0, 1)))
    assert sum(value.get("status") == "accepted" for value in results) == 1, results
    final = api.get("/v1/canonical/entities/item/PRD-0009")
    assert final["head_revision"] == original["head_revision"] + 1
    customer["expected"]["PRD-0009"] = final["domains"][0]["payload"]["title"]
    wait_search(api, {"q": "رقابت"}, lambda r: ranks(r) == ["PRD-0009"])
    api.client.close()
    return {
        "added": created,
        "updated": result,
        "deleted": "PRD-0008",
        "race": results,
        "final": final,
    }


def rollback(customers, *, key="correctness"):
    customer = customers[0]
    api = API(customer)
    others = [API(c).search({"q": "آزمونرتبه"}) for c in customers[1:]]
    import json

    request_file = ROOT / ("rollback-request-" + key + ".json")
    if request_file.exists():
        request = json.loads(request_file.read_text())
    else:
        request = {
            "rollback_id": str(uuid4()),
            "target_generation_id": customer["generations"]["1"]["construction"]["generation_id"],
        }
        save(request_file.name, request)
    value = api.post("/v1/generation-rollbacks", request)
    result = api.poll("/v1/generation-rollbacks/" + value["rollback_id"], "rolled_back")
    actual = api.search({"q": "آزمونرتبه", "size": 20})
    assert ranks(actual) == ranks(customer["generations"]["1"]["ranking"]), actual
    for c, before in zip(customers[1:], others, strict=True):
        assert API(c).search({"q": "آزمونرتبه"}) == before
    customer["serving_version"] = 1
    return {"result": result, "ranking": actual, "other_tenants_unchanged": True}


def main():
    state = load_state()
    assert state["journey_complete"]
    if state.get("correctness_complete"):
        print("Correctness already completed; retained immutable evidence.")
        return
    result = {"isolation": isolation(state), "rls": rls(state["customers"])}
    with ThreadPoolExecutor(3) as pool:
        result["mutations"] = list(pool.map(mutations, state["customers"]))
    result["rollback"] = rollback(state["customers"])
    state["correctness_complete"] = True
    save("state.json", state)
    save("correctness.json", result)
    print(
        "Cross-tenant denials, forced RLS, pooled rollback/reuse, concurrent CAS, mutations and tenant-specific rollback passed.",
        flush=True,
    )


if __name__ == "__main__":
    main()
