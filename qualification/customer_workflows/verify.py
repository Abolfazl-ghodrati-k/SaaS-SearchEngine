"""API-only functional verification; retained synthetic data, no direct database writes."""

import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx

URL = os.environ.get("WORKFLOW_API_URL", "http://127.0.0.1:8003")
PRIVATE = Path(os.environ.get("WORKFLOW_PRIVATE_DIR", "/home/babi/.local/share/jooya/customer-workflows-20261115"))
client = httpx.Client(base_url=URL, timeout=30)
checks = []


def call(method, path, code=200, token=None, **kwargs):
    headers = {"Authorization": "Bearer " + token} if token else {}
    if path.startswith("/v2/search") and not path.endswith("/release"):
        headers["Idempotency-Key"] = str(uuid4())
    r = client.request(method, path, headers=headers, **kwargs)
    assert r.status_code == code, (method, path, r.status_code, r.text[:800])
    return r.json() if r.content else None


def register():
    password = "Workflow!" + uuid4().hex + "9"
    email = "workflow-" + uuid4().hex + "@example.test"
    a = call(
        "POST",
        "/v1/auth/signup",
        201,
        json={"email": email, "password": password, "display_name": "Workflow verification"},
    )
    call("POST", "/v1/auth/email/verify", json={"token": a["verification"]["mock_token"]})
    account = call("POST", "/v1/auth/login", json={"email": email, "password": password})
    token = account["access_token"]
    agreement = call("GET", "/v1/agreements/current")
    call(
        "POST",
        "/v1/contracts",
        201,
        token=token,
        json={
            **{k: agreement[k] for k in ["version", "digest"]},
            "legal_name": "Synthetic QA Customer",
            "accepted": True,
        },
    )
    payment = call(
        "POST",
        "/v1/payments",
        201,
        token=token,
        json={"amount_rial": 500000, "idempotency_key": str(uuid4())},
    )
    call("POST", f"/v1/payments/{payment['payment_id']}/mock-confirm", token=token, json={})
    return {"email": email, "password": password, "token": token}


def catalog(token, kind, identifier, payload):
    scope = call("GET", "/v1/canonical/owned-item-scope", token=token)
    body = {
        "event_id": str(uuid4()),
        "source_id": "primary",
        "entity_type": kind,
        "entity_id": identifier,
        "operation": "create",
        "expected_head_revision": 0,
        "authority_generation": scope["authority_generation"],
        "scope_epoch": scope["scope_epoch"],
        "payload": {"type": kind, **payload},
    }
    r = call("POST", "/v1/catalog/mutations", 202, token=token, json=body)
    body = {k: v for k, v in body.items() if k != "payload"}
    body.update(
        event_id=str(uuid4()),
        operation="set_visibility",
        expected_head_revision=r["head_revision"],
        incarnation=r["incarnation"],
        active=True,
    )
    call("POST", "/v1/catalog/mutations", 202, token=token, json=body)
    return {"id": identifier, "incarnation": r["incarnation"]}


def wait_rollout(token):
    end = time.monotonic() + 180
    last = None
    while time.monotonic() < end:
        r = call("GET", "/v1/search-configuration/rollouts/latest", token=token)["rollout"]
        if r["phase"] != last:
            print("Deployment:", r["phase"], flush=True)
            last = r["phase"]
        assert r["phase"] != "needs_attention", r
        if r["phase"] == "ready":
            return r
        time.sleep(1)
    raise AssertionError("Deployment deadline exceeded")


def main():
    a, b = register(), register()
    handover = PRIVATE / "verification-accounts.json"
    handover.write_text(json.dumps({"a": a, "b": b}))
    handover.chmod(0o600)
    token = a["token"]
    taxonomy = catalog(token, "taxonomy", "shop", {"name": "Shop"})
    category = catalog(token, "category", "phones", {"name": "Phones", "taxonomy": taxonomy})
    brand = catalog(token, "brand", "nova", {"name": "Nova"})
    inventory = catalog(
        token,
        "inventory",
        "available",
        {
            "seller_id": "seller",
            "stock_state": "in_stock",
            "verified_until": "2027-12-01T00:00:00Z",
        },
    )
    fields = [
        {"name": "title", "path": "title", "type": "text", "searchable": True, "weight": 2},
        {
            "name": "identifier",
            "path": "item_id",
            "type": "keyword",
            "searchable": True,
            "weight": 1,
            "filterable": True,
            "sortable": True,
        },
        {
            "name": "category",
            "path": "category_direct_ids",
            "type": "keyword",
            "filterable": True,
            "facetable": True,
        },
        {
            "name": "storage",
            "path": "attributes.value_ids",
            "type": "keyword",
            "attribute_key": "capacity_" + uuid4().hex[:8],
            "filterable": True,
            "facetable": True,
            "facet_bucket_limit": 20,
        },
    ]
    registry = {
        "schema_version": "1.0",
        "registry_id": "customer-test",
        "revision": 1,
        "surface": "catalog",
        "replicas": 0,
        "fields": fields,
    }
    call(
        "POST",
        "/v1/lexical-registries/customer-test/revisions",
        201,
        token=token,
        json={
            "publication_id": str(uuid4()),
            "expected_head_revision": None,
            "candidate": registry,
        },
    )
    facets = {
        "schema_version": "1.0",
        "category_field": "category",
        "taxonomy": {
            "id": "shop",
            "revision": "1",
            "nodes": [{"id": "phones", "parent": None, "priority": 0}],
        },
        "global_facets": [],
        "default_global_facets": [],
        "scopes": [
            {
                "id": "phones",
                "root_category_id": "phones",
                "include_descendants": True,
                "profile_id": "phones-profile",
                "attribute_filter_fields": ["storage"],
                "facets": [
                    {
                        "id": "capacity",
                        "field": "storage",
                        "priority": 0,
                        "domain": {"kind": "open_keyword"},
                        "initial_limit": 2,
                        "browse_size": 2,
                    }
                ],
                "default_facets": ["capacity"],
            }
        ],
    }
    request = {
        "rollout_id": str(uuid4()),
        "registry_id": "customer-test",
        "registry_revision": 1,
        "facets": facets,
    }
    first = call("POST", "/v1/search-configuration/rollouts", 202, token=token, json=request)
    again = call("POST", "/v1/search-configuration/rollouts", 202, token=token, json=request)
    assert first["rollout_id"] == again["rollout_id"]
    checks.append("deployment exact retry")
    call(
        "POST",
        "/v1/search-configuration/rollouts",
        409,
        token=token,
        json={**request, "registry_revision": 2},
    )
    checks.append("deployment conflict")
    wait_rollout(token)
    assert call("GET", "/v1/search-configuration", token=b["token"])["active"] is None
    assert call("GET", "/v1/catalog-collections/category", token=b["token"])["items"] == []
    checks.append("tenant isolation")
    for i, storage in enumerate(["64gb", "128gb", "256gb"]):
        item = "p" + str(i)
        scope = call("GET", "/v1/canonical/owned-item-scope", token=token)
        body = {
            "schema_version": "1.0",
            "source_id": "primary",
            "event_id": str(uuid4()),
            "entity": {"type": "item", "id": item},
            "domain": "metadata",
            "operation": "create",
            "authority_generation": scope["authority_generation"],
            "scope_epoch": scope["scope_epoch"],
            "ordering": {
                "mode": "platform_cas",
                "expected_head_revision": 0,
                "expected_domain_revision": 0,
            },
            "observed_at": "2026-11-15T00:00:00Z",
            "payload": {
                "title": "workflowprobe phone " + storage,
                "catalog": {
                    "brand": brand,
                    "categories": [category],
                    "attributes": [
                        {
                            "key": fields[-1]["attribute_key"],
                            "kind": "categorical",
                            "value_ids": [storage],
                        }
                    ],
                },
            },
        }
        created = call("POST", "/v1/canonical/mutations", 202, token=token, json=body)
        body.update(
            event_id=str(uuid4()),
            domain="lifecycle",
            operation="set_visibility",
            incarnation=created["entity"]["incarnation"],
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": created["result"]["head_revision"],
                "expected_domain_revision": created["result"]["domain_revision"],
            },
            payload={"active": True},
        )
        call("POST", "/v1/canonical/mutations", 202, token=token, json=body)
        catalog(
            token,
            "offer",
            item + "-offer",
            {
                "item": {"id": item, "incarnation": created["entity"]["incarnation"]},
                "inventory": inventory,
                "seller_id": "seller",
                "market": "default",
                "price_amount": 100 + i,
                "currency": "IRR",
                "amount_scale": 0,
                "valid_until": "2027-12-01T00:00:00Z",
            },
        )
    query = {"q": "workflowprobe", "category_scopes": ["phones"], "explore_facets": True, "size": 2}
    end = time.monotonic() + 180
    while time.monotonic() < end:
        result = call("POST", "/v2/search", token=token, json=query)
        if result["item_total"] == 3:
            break
        if result.get("context"):
            call(
                "POST",
                "/v2/search/contexts/release",
                204,
                token=token,
                json={"context": result["context"]["token"]},
            )
        time.sleep(2)
    assert result["item_total"] == 3, result
    assert len(result["facets"][0]["buckets"]) == 2
    facet = result["facets"][0]
    values = {b["value"] for b in facet["buckets"]}
    for _ in range(5):
        if facet["complete"]:
            break
        facet = call(
            "POST", "/v2/search/facets/more", token=token, json={"cursor": facet["more_cursor"]}
        )["facet"]
        values.update(b["value"] for b in facet["buckets"])
    assert facet["complete"] and values == {"64gb", "128gb", "256gb"}
    checks.append("generic facet and facet-more")
    page = call("POST", "/v2/search", token=token, json={"cursor": result["next_cursor"]})
    assert len(page["items"]) == 1
    checks.append("result pagination")
    call(
        "POST",
        "/v2/search/contexts/release",
        204,
        token=token,
        json={"context": result["context"]["token"]},
    )
    filtered = call(
        "POST",
        "/v2/search",
        token=token,
        json={**query, "filters": [{"field": "storage", "operator": "equals", "value": "128gb"}]},
    )
    assert [i["item_id"] for i in filtered["items"]] == ["p1"]
    checks.append("custom attribute filter")
    call(
        "POST",
        "/v2/search/contexts/release",
        204,
        token=token,
        json={"context": filtered["context"]["token"]},
    )
    # A second configuration must deploy while the first generation continues serving.
    old = call("GET", "/v1/search-configuration", token=token)["active"]
    registry["revision"] = 2
    registry["fields"][0]["weight"] = 3
    call(
        "POST",
        "/v1/lexical-registries/customer-test/revisions",
        201,
        token=token,
        json={"publication_id": str(uuid4()), "expected_head_revision": 1, "candidate": registry},
    )
    assert (
        call("GET", "/v1/search-configuration", token=token)["active"]["generation_id"]
        == old["generation_id"]
    )
    call(
        "POST",
        "/v1/search-configuration/rollouts",
        202,
        token=token,
        json={**request, "rollout_id": str(uuid4()), "registry_revision": 2},
    )
    wait_rollout(token)
    active = call("GET", "/v1/search-configuration", token=token)["active"]
    assert (
        active["configuration"]["revision"] == 2 and active["generation_id"] != old["generation_id"]
    )
    checks.append("reconfiguration preserves serving until activation")
    (PRIVATE / "verification-results.json").write_text(
        json.dumps({"passed": True, "checks": checks}, indent=2)
    )
    print("PASS:", ", ".join(checks), flush=True)


if __name__ == "__main__":
    main()
