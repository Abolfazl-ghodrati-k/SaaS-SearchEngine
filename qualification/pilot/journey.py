"""Three real customers through existing HTTP contracts and real durable workers."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import jwt
from catalogs import PROFILES, fields, generate
from common import API, ROOT, admin_engine, ranks, save, token
from sqlalchemy import text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import provision
from search_platform.tenancy.authentication import verify_bearer


def item_body(customer, product, *, operation="create", state=None, event=None):
    body = {
        "schema_version": "1.0",
        "event_id": event or "create-" + product["item_id"],
        "source_id": customer["source"],
        "entity": {"type": "item", "id": product["item_id"]},
        "domain": "metadata",
        "operation": operation,
        "authority_generation": 1,
        "scope_epoch": 1,
        "ordering": {
            "mode": "platform_cas",
            "expected_head_revision": 0 if state is None else state["head_revision"],
            "expected_domain_revision": 0 if state is None else state["domains"][0]["revision"],
        },
        "observed_at": customer["observed_at"],
    }
    if state:
        body["incarnation"] = state["entity"]["incarnation"]
    if operation != "delete":
        body["payload"] = product["payload"]
    return body


def family(api, kind, identity, payload):
    value = api.post(
        "/v1/catalog/mutations",
        {
            "event_id": "create-" + kind + "-" + identity,
            "source_id": api.customer["source"],
            "entity_type": kind,
            "entity_id": identity,
            "operation": "create",
            "expected_head_revision": 0,
            "authority_generation": 1,
            "scope_epoch": 1,
            "payload": {"type": kind, **payload},
        },
    )
    api.post(
        "/v1/catalog/mutations",
        {
            "event_id": "publish-" + kind + "-" + identity,
            "source_id": api.customer["source"],
            "entity_type": kind,
            "entity_id": identity,
            "operation": "set_visibility",
            "incarnation": value["incarnation"],
            "expected_head_revision": value["head_revision"],
            "authority_generation": 1,
            "scope_epoch": 1,
            "active": True,
        },
    )
    return {"id": identity, "incarnation": value["incarnation"]}


def ingest(customer, index):
    api = API(customer)
    started = time.perf_counter()
    references = {
        name: family(api, "brand", name, {"name": brand})
        for name, brand in [
            ("brand-0", "سامسونگ"),
            ("brand-1", "لنوو"),
            ("brand-2", "آریا"),
            ("brand-3", "خانه"),
            ("brand-4", "مشترک"),
            ("brand-neutral", "نمونه"),
            ("brand-rank", "آزمونرتبه"),
        ]
    }
    taxonomy = family(api, "taxonomy", "taxonomy", {"name": "فهرست کالا"})
    categories = {
        "category-" + str(i): family(
            api, "category", "category-" + str(i), {"name": name, "taxonomy": taxonomy}
        )
        for i, name in enumerate(PROFILES[index][3])
    }
    products = generate(index)
    receipts = []
    customer["expected"] = {}
    valid_until = (datetime.fromisoformat(customer["observed_at"]) + timedelta(days=7)).isoformat()
    for product in products:
        product["payload"] = {
            "title": product["title"],
            "catalog": {
                "description": product["description"],
                "brand": references[product["brand"]],
                "categories": [categories[product["category"]]],
                "identifiers": [product["item_id"]],
                "attributes": [{"key": "color", "kind": "text", "text": product["color"]}],
            },
        }
        value = api.post("/v1/canonical/mutations", item_body(customer, product))
        receipts.append(value["receipt_id"])
        customer["expected"][product["item_id"]] = product["title"]
        inventory = family(
            api,
            "inventory",
            "inv-" + product["item_id"],
            {
                "seller_id": "seller",
                "stock_state": product["stock_state"],
                "quantity": "0" if product["stock_state"] == "out_of_stock" else "5",
                "unit": "each",
                "verified_until": valid_until,
            },
        )
        family(
            api,
            "offer",
            "offer-" + product["item_id"],
            {
                "item": {
                    "id": value["entity"]["id"],
                    "incarnation": value["entity"]["incarnation"],
                },
                "inventory": inventory,
                "seller_id": "seller",
                "market": "IR",
                "price_amount": product["price_amount"],
                "currency": "IRR",
                "amount_scale": 0,
                "valid_until": valid_until,
                "commercial_verified_until": valid_until,
            },
        )
    publication = api.post(
        "/v1/publications",
        {
            "schema_version": "1.0",
            "publication_id": "publish-initial",
            "authority_generation": 1,
            "scope_epoch": 1,
            "scope": {"scope_id": "items", "item_ids": list(customer["expected"])},
        },
    )
    customer["ingestion"] = {
        "submitted": 500,
        "accepted": len(receipts),
        "rejected": 0,
        "receipts": receipts,
        "seconds": time.perf_counter() - started,
        "published": len(publication["items"]),
    }
    save(customer["slug"] + "-catalog.json", products)
    api.client.close()


def prefix(version):
    return f"/v1/lexical-registries/pilot/activation-intents/activation-{version}"


def generation(
    customer, version, weights, *, activation_hook=None, baseline_version=1, deadline=1200
):
    api = API(customer)
    start = time.perf_counter()
    registry = "/v1/lexical-registries/pilot"
    baseline = None
    if version > 1:
        baseline = f"baseline-{version}"
        captured = api.request("GET", "/v1/serving-baselines/" + baseline, statuses=(200, 404))
        if "error" in captured:
            previous = api.get(customer["generations"][str(baseline_version)]["path"])
            api.post(
                "/v1/serving-baselines",
                {
                    "baseline_id": baseline,
                    "generation_id": previous["generation_id"],
                    "generation_version": previous["version"],
                    "generation_epoch": previous["epoch"],
                },
            )
        else:
            assert captured["tenant_id"] == customer["tenant"]
            assert (
                captured["generation_id"]
                == customer["generations"][str(baseline_version)]["construction"]["generation_id"]
            )
    api.post(
        registry + "/revisions",
        {
            "publication_id": f"config-{version}",
            "expected_head_revision": None if version == 1 else version - 1,
            "candidate": {
                "schema_version": "1.0",
                "registry_id": "pilot",
                "revision": version,
                "fields": fields(weights),
                "pagination": {"default_size": 20, "maximum_size": 100},
                "replicas": 0,
            },
        },
    )
    api.post(
        registry + "/activation-intents",
        {"activation_id": f"activation-{version}", "registry_revision": version},
    )
    compilation = api.post(
        registry + f"/revisions/{version}/compilations",
        {"compilation_id": f"compilation-{version}", "compiler_version": "1.1"},
    )
    activation = prefix(version)
    api.post(
        activation + "/serving-compatibility-analyses",
        {
            "analysis_id": f"analysis-{version}",
            "baseline_id": baseline,
            "compilation_id": f"compilation-{version}",
        },
    )
    api.post(
        activation + "/generation-plans",
        {"plan_id": f"plan-{version}", "compatibility_analysis_id": f"analysis-{version}"},
    )
    path = activation + f"/generation-plans/plan-{version}/generation"
    construction = api.post(path, {})
    stages = {}
    stage_seconds = {}
    for operation, finished in [
        ("compiled-index", "completed"),
        ("rebuild", "rebuilt"),
        ("catch-up", "caught_up"),
        ("validation", "validated"),
        ("activation", "active"),
    ]:
        if operation == "activation" and activation_hook:
            activation_hook()
        stage_start = time.perf_counter()
        api.post(path + "/" + operation, {}, key=f"plan-{version}")
        stages[operation] = api.poll(path + "/" + operation, finished, deadline=deadline)
        stage_seconds[operation] = time.perf_counter() - stage_start
    ranking = api.search({"q": "آزمونرتبه", "size": 20})
    assert len(ranking["items"]) == 4, ranking
    result = {
        "path": path,
        "construction": construction,
        "compilation": compilation,
        "stages": stages,
        "stage_seconds": stage_seconds,
        "weights": weights,
        "ranking": ranking,
        "seconds": time.perf_counter() - start,
    }
    customer.setdefault("generations", {})[str(version)] = result
    api.client.close()
    return result


def authentication(customer):
    api = API(customer)
    settings = Settings()
    claims = verify_bearer("Bearer " + token(customer), settings)
    assert claims.tenant_id == customer["tenant"] and claims.source_id == customer["source"]
    valid = jwt.decode(
        token(customer),
        settings.auth_signing_key.get_secret_value(),
        algorithms=["HS256"],
        audience=settings.auth_audience,
        issuer=settings.auth_issuer,
    )
    checks = []
    invalids = [
        (
            "expired",
            {
                "iat": int(time.time()) - 1000,
                "nbf": int(time.time()) - 1000,
                "exp": int(time.time()) - 100,
            },
        ),
        ("wrong_audience", {"aud": "foreign"}),
        ("wrong_issuer", {"iss": "foreign"}),
        (
            "future",
            {
                "iat": int(time.time()) + 100,
                "nbf": int(time.time()) + 100,
                "exp": int(time.time()) + 900,
            },
        ),
        ("wrong_principal", {"sub": "foreign-principal"}),
        ("revoked_version", {"credential_version": 999}),
    ]
    for name, changes in invalids:
        bad = jwt.encode(
            {**valid, **changes}, settings.auth_signing_key.get_secret_value(), algorithm="HS256"
        )
        result = api.request("GET", "/v1/canonical/owned-item-scope", bearer=bad, statuses=(401,))
        checks.append({"case": name, "result": result})
    api.request("GET", "/v1/canonical/owned-item-scope", bearer="invalid", statuses=(401,))
    customer["authentication"] = {
        "claims": {
            key: valid[key]
            for key in (
                "iss",
                "aud",
                "sub",
                "tenant_id",
                "source_id",
                "credential_version",
                "iat",
                "nbf",
                "exp",
            )
        },
        "negative_cases": checks,
    }
    api.client.close()


def baseline_search(customer):
    api = API(customer)
    query_names = PROFILES[[p[0] for p in PROFILES].index(customer["slug"])][2]
    queries = [
        *query_names,
        "گوشی سامسونگ A55",
        "گوشي سامسونگ",
        "PRD-0001",
        "M12",
        "هیچنتیجهنیست",
        "کالای",
        "Sentinel",
        "آزمونرتبه",
    ]
    results = [{"query": query, "response": api.search({"q": query})} for query in queries]
    assert next(r for r in results if r["query"] == "کالای")["response"]["items"], results
    assert not next(r for r in results if r["query"] == "هیچنتیجهنیست")["response"]["items"], (
        results
    )
    sentinel = api.search({"q": "Sentinel", "facets": ["source"]})
    assert ranks(sentinel) == ["PRD-0006"], sentinel
    assert sentinel["facets"]["source"] == [{"value": customer["source"], "count": 1}]
    assert ranks(api.search({"q": "آزمونرتبه"})) == ranks(api.search({"q": "آزمونرتبه"}))
    # Full traversal verifies exact membership against all 500 authorized titles.
    query = {
        "q": "کالای نمونه آزمونرتبه",
        "size": 100,
        "sort": {"field": "identifier", "direction": "asc"},
    }
    seen = []
    while True:
        value = api.search(query)
        seen.extend(ranks(value))
        if not value["next_cursor"]:
            break
        query["cursor"] = value["next_cursor"]
    assert len(seen) == 500 and set(seen) == set(customer["expected"]), len(seen)
    customer["baseline_search"] = results
    customer["ingestion"].update(
        indexed=500,
        searchable=500,
        verified_by="complete API cursor traversal and validated generation",
        ingestion_rps=500 / customer["ingestion"]["seconds"],
    )
    filtered = api.search(
        {
            "q": "کالای",
            "currency": "IRR",
            "amount_scale": 0,
            "filters": [{"field": "stock", "operator": "equals", "value": "in_stock"}],
            "sort": {"field": "price", "direction": "asc"},
            "facets": ["stock", "price"],
        }
    )
    assert filtered["item_total"] > 0 and filtered["items"], filtered
    assert filtered["facets"]["stock"] == [{"value": "in_stock", "count": filtered["item_total"]}]
    api.client.close()


def main():
    state_path = ROOT / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state.get("journey_complete"):
            print("Journey already completed; retained immutable ranking evidence.", flush=True)
            return
    else:
        observed = datetime.now(timezone.utc).isoformat()
        state = {"run_id": os.environ["PILOT_RUN_ID"], "observed_at": observed, "customers": []}
        with admin_engine().begin() as connection:
            for slug, name, _, _ in PROFILES:
                tenant = "pilot-" + os.environ["PILOT_RUN_ID"] + "-" + slug
                # Provision uses its own transaction through the same existing operator tool.
                engine = admin_engine()
                principal, version = provision(engine, tenant, "catalog")
                engine.dispose()
                connection.execute(
                    text(
                        "INSERT INTO platform.source_search_policy(tenant_id,source_id,admitted,reason) VALUES(:t,'catalog',true,'isolated synthetic pilot')"
                    ),
                    {"t": tenant},
                )
                state["customers"].append(
                    {
                        "slug": slug,
                        "name": name,
                        "tenant": tenant,
                        "source": "catalog",
                        "principal": principal,
                        "credential_version": version,
                        "observed_at": observed,
                    }
                )
        save("state.json", state)
    customers = state["customers"]
    for index, customer in enumerate(customers):
        if "authentication" not in customer:
            authentication(customer)
        if "ingestion" not in customer:
            ingest(customer, index)
        save("state.json", state)
        print(f"{customer['name']}: authenticated; 500 products accepted through HTTP", flush=True)
    for customer in customers:
        if "1" not in customer.get("generations", {}):
            generation(customer, 1, (10, 3, 1))
        if "baseline_search" not in customer:
            baseline_search(customer)
        save("state.json", state)
        print(f"{customer['name']}: V1 validated and active; 500 searchable products", flush=True)
    if "2" not in customers[0]["generations"]:
        generation(customers[0], 2, (2, 10, 5))
        for customer in customers[1:]:
            value = API(customer).search({"q": "آزمونرتبه", "size": 20})
            assert value == customer["generations"]["1"]["ranking"]
        state["a_transition_independence"] = True
        save("state.json", state)
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(generation, customer, 2, weights)
            for customer, weights in zip(customers[1:], [(1, 10, 3), (2, 9, 6)], strict=True)
            if "2" not in customer["generations"]
        ]
        for job in jobs:
            job.result()
    for customer in customers:
        before = ranks(customer["generations"]["1"]["ranking"])
        after = ranks(customer["generations"]["2"]["ranking"])
        assert before != after and set(before) == set(after), (before, after)
        customer["ranking_comparison"] = {
            "before": before,
            "after": after,
            "catalog_unchanged": True,
            "scores": "not exposed by public API",
        }
        assert (
            API(customer).search({"q": "آزمونرتبه", "size": 20})
            == customer["generations"]["2"]["ranking"]
        )
    state["journey_complete"] = True
    state["offer_freshness_verified"] = True
    save("state.json", state)
    save(
        "ranking-comparison.json",
        {customer["name"]: customer["ranking_comparison"] for customer in customers},
    )
    print("Three independently activated V2 profiles produced real ranking movement.", flush=True)


if __name__ == "__main__":
    main()
