"""Distinct export and authenticated authoritative REST/webhook adapters."""

import hashlib
import hmac
import json

import httpx
import pytest
from test_acceptance import setup as setup

from search_platform.connectors.catalog_connectors import (
    ConnectorFailure,
    ExportConnector,
    PlatformClient,
    RestWebhookConnector,
)


def test_export_and_rest_import_all_catalog_families_and_resolve_incarnations(setup, tmp_path):
    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    rows = [
        {"entity_type": "brand", "entity_id": "brand", "payload": {"name": "Brand"}},
        {
            "entity_type": "model",
            "entity_id": "model",
            "payload": {"name": "Model", "brand": {"id": "brand"}},
        },
        {"entity_type": "taxonomy", "entity_id": "taxonomy", "payload": {"name": "Taxonomy"}},
        {
            "entity_type": "category",
            "entity_id": "category",
            "payload": {"name": "Category", "taxonomy": {"id": "taxonomy"}},
        },
        {"entity_type": "group", "entity_id": "group", "payload": {"name": "Group"}},
        {
            "entity_type": "item",
            "entity_id": "sku",
            "payload": {
                "title": "Full shape",
                "catalog": {
                    "brand": {"id": "brand"},
                    "model": {"id": "model"},
                    "group": {"id": "group"},
                    "categories": [{"id": "category"}],
                },
            },
        },
        {
            "entity_type": "inventory",
            "entity_id": "inventory",
            "payload": {
                "seller_id": "seller",
                "stock_state": "in_stock",
                "quantity": "5",
                "unit": "each",
                "verified_until": "2099-01-01T00:00:00Z",
            },
        },
        {
            "entity_type": "offer",
            "entity_id": "offer",
            "payload": {
                "item": {"id": "sku"},
                "inventory": {"id": "inventory"},
                "seller_id": "seller",
                "market": "US",
                "price_amount": 1200,
                "currency": "USD",
                "amount_scale": 2,
                "valid_until": "2099-01-01T00:00:00Z",
            },
        },
    ]
    export = tmp_path / "catalog.ndjson"
    export.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    assert ExportConnector(platform).import_ndjson(export, "first-export") == 8
    assert platform.lookup("offer", "offer")["payload"]["price_amount"] == 1200

    def remote(request):
        assert request.headers["Authorization"] == "Bearer remote-secret"
        cursor = request.url.params.get("cursor")
        return httpx.Response(
            200,
            json={
                "records": rows[:4] if cursor is None else rows[4:],
                "next_cursor": "next" if cursor is None else None,
            },
        )

    with httpx.Client(
        base_url="https://fixture.invalid",
        headers={"Authorization": "Bearer remote-secret"},
        transport=httpx.MockTransport(remote),
    ) as client:
        connector = RestWebhookConnector(
            platform, client, tmp_path / "checkpoint.sqlite", b"s" * 32
        )
        try:
            assert connector.import_page("rest-run")
            assert not connector.import_page("rest-run")
            assert platform.lookup("offer", "offer")["head_revision"] == 2
        finally:
            connector.close()


def test_webhook_duplicate_out_of_order_refresh_signature_and_restart(setup, tmp_path):
    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    current = {
        "entity_type": "brand",
        "entity_id": "brand",
        "payload": {"name": "newest authoritative state"},
    }
    client = httpx.Client(
        base_url="https://fixture.invalid",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=current)),
    )
    state = tmp_path / "webhooks.sqlite"
    body = json.dumps({"entity_type": "brand", "entity_id": "brand"}).encode()
    signature = hmac.new(b"k" * 32, body, hashlib.sha256).hexdigest()
    connector = RestWebhookConnector(platform, client, state, b"k" * 32)
    with pytest.raises(ConnectorFailure):
        connector.webhook("delivery", body, "bad")
    assert not connector.webhook("newer", body, signature)
    assert connector.webhook("newer", body, signature)
    connector.close()
    connector = RestWebhookConnector(platform, client, state, b"k" * 32)
    assert connector.refresh_one()
    assert not connector.webhook("older", body, signature)
    assert connector.refresh_one()
    assert platform.lookup("brand", "brand")["payload"]["name"] == "newest authoritative state"
    assert not connector.refresh_one()
    connector.close()
    client.close()


def test_duplicate_webhook_delivery_and_refresh_workers_commit_one_event(setup, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import text

    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    state = tmp_path / "duplicate.sqlite"
    record = {
        "entity_type": "brand",
        "entity_id": "brand",
        "payload": {"name": "one durable event"},
    }
    payload = json.dumps({"entity_type": "brand", "entity_id": "brand"}).encode()
    signature = hmac.new(b"k" * 32, payload, hashlib.sha256).hexdigest()
    barrier = Barrier(2)

    def worker(deliver):
        with httpx.Client(
            base_url="https://fixture.invalid",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=record)),
        ) as remote:
            connector = RestWebhookConnector(platform, remote, state, b"k" * 32)
            try:
                barrier.wait(timeout=10)
                return (
                    connector.webhook("delivery", payload, signature)
                    if deliver
                    else connector.refresh_one()
                )
            finally:
                connector.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(worker, (True, True))) == [False, True]
    with ThreadPoolExecutor(2) as pool:
        assert any(pool.map(worker, (False, False)))
    assert platform.lookup("brand", "brand")["head_revision"] == 1
    with f["admin"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM platform.catalog_receipt WHERE tenant_id=:t"),
                {"t": f["tenants"][0]},
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("workflow", ["export", "rest", "webhook"])
@pytest.mark.parametrize("phase", ["before", "after"])
def test_real_process_kill_connector_canonical_checkpoint_restart(setup, tmp_path, workflow, phase):
    from rich_crash_support import kill_at

    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    record = {"entity_type": "brand", "entity_id": "brand", "payload": {"name": "durable"}}
    path = tmp_path / ("export.ndjson" if workflow == "export" else "connector.sqlite")
    if workflow == "export":
        path.write_text(json.dumps(record) + "\n")
    elif workflow == "webhook":
        remote = httpx.Client(
            base_url="https://fixture.invalid",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=record)),
        )
        connector = RestWebhookConnector(platform, remote, path, b"k" * 32)
        body = json.dumps({"entity_type": "brand", "entity_id": "brand"}).encode()
        connector.webhook("delivery", body, hmac.new(b"k" * 32, body, hashlib.sha256).hexdigest())
        connector.close()
        remote.close()
    kill_at(f, workflow, phase + "_" + workflow + "_checkpoint", path=str(path), record=record)
    assert platform.lookup("brand", "brand")["head_revision"] == 1
    if workflow == "export":
        assert ExportConnector(platform).import_ndjson(path, "crash") == 1
    else:
        remote = httpx.Client(
            base_url="https://fixture.invalid",
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={"records": [record], "next_cursor": None}
                    if workflow == "rest"
                    else record,
                )
            ),
        )
        connector = RestWebhookConnector(platform, remote, path, b"k" * 32)
        if workflow == "rest":
            assert not connector.import_page("crash")
        else:
            assert connector.refresh_one() == (phase == "before")
        connector.close()
        remote.close()
    assert platform.lookup("brand", "brand")["head_revision"] == 1


def test_export_manifest_change_and_remote_retry_malformed_routing_are_rejected(setup, tmp_path):
    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    path = tmp_path / "source.ndjson"
    path.write_text(
        json.dumps({"entity_type": "brand", "entity_id": "brand", "payload": {"name": "first"}})
        + "\n"
    )
    export = ExportConnector(platform)
    assert export.import_ndjson(path, "stable") == 1
    path.write_text(
        json.dumps({"entity_type": "brand", "entity_id": "brand", "payload": {"name": "changed"}})
        + "\n"
    )
    with pytest.raises(ConnectorFailure, match="MANIFEST_CONFLICT"):
        export.import_ndjson(path, "stable")
    calls = []

    def remote(_):
        calls.append(1)
        return httpx.Response(
            503 if len(calls) < 3 else 200, json={"records": [], "next_cursor": None}
        )

    with httpx.Client(
        base_url="https://fixture.invalid", transport=httpx.MockTransport(remote)
    ) as client:
        connector = RestWebhookConnector(platform, client, tmp_path / "retry.sqlite", b"k" * 32)
        assert not connector.import_page("retry")
        assert len(calls) == 3
        connector.close()
    with httpx.Client(base_url="https://fixture.invalid") as client:
        with pytest.raises(ConnectorFailure, match="ROUTING_CONFLICT"):
            RestWebhookConnector(
                PlatformClient(f["client"], "source", f["tokens"][1]),
                client,
                tmp_path / "retry.sqlite",
                b"k" * 32,
            )


def test_rest_cas_conflict_refreshes_remote_then_persists_new_attempt(setup, tmp_path, monkeypatch):
    from test_rich_catalog import send

    f = setup
    platform = PlatformClient(f["client"], "source", f["tokens"][0])
    created = send(f).json()
    fresh = {"entity_type": "brand", "entity_id": "brand", "payload": {"name": "fresh remote"}}
    remote = httpx.Client(
        base_url="https://fixture.invalid",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=fresh)),
    )
    connector = RestWebhookConnector(platform, remote, tmp_path / "cas.sqlite", b"k" * 32)
    payload = json.dumps({"entity_type": "brand", "entity_id": "brand"}).encode()
    connector.webhook("refresh", payload, hmac.new(b"k" * 32, payload, hashlib.sha256).hexdigest())
    original = platform.request
    competed = [False]

    def request(method, path, **kwargs):
        if method == "POST" and not competed[0]:
            competed[0] = True
            changed = send(
                f,
                operation="replace",
                incarnation=created["incarnation"],
                expected_head_revision=1,
                payload={"type": "brand", "name": "competing accepted source write"},
            )
            assert changed.status_code == 202, changed.text
        return original(method, path, **kwargs)

    monkeypatch.setattr(platform, "request", request)
    try:
        assert connector.refresh_one()
        assert platform.lookup("brand", "brand")["payload"]["name"] == "fresh remote"
        assert connector.db.execute("SELECT count(*) FROM transport_attempt").fetchone()[0] == 1
        assert not connector.refresh_one()
    finally:
        connector.close()
        remote.close()


def test_connector_checkpoint_binding_allows_fresh_token_for_same_registered_source(
    setup, tmp_path
):
    import jwt

    from search_platform.tenancy.authentication import verify_bearer

    f = setup
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    payload = jwt.decode(f["tokens"][0], options={"verify_signature": False})
    payload["iat"] -= 1
    payload["nbf"] -= 1
    payload["exp"] -= 1
    renewed = jwt.encode(
        payload, f["settings"].auth_signing_key.get_secret_value(), algorithm="HS256"
    )
    assert renewed != f["tokens"][0]
    refreshed = verify_bearer("Bearer " + renewed, f["settings"])
    assert (
        refreshed.tenant_id,
        refreshed.source_id,
        refreshed.sub,
        refreshed.credential_version,
    ) == (claims.tenant_id, claims.source_id, claims.sub, claims.credential_version)
    record = {"entity_type": "brand", "entity_id": "brand", "payload": {"name": "token refresh"}}
    path = tmp_path / "refresh.ndjson"
    path.write_text(json.dumps(record) + "\n")
    first = PlatformClient(f["client"], "source", f["tokens"][0])
    assert ExportConnector(first).import_ndjson(path, "refresh") == 1
    second = PlatformClient(f["client"], "source", renewed)
    assert ExportConnector(second).import_ndjson(path, "refresh") == 1
    remote = httpx.Client(
        base_url="https://fixture.invalid",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"records": [], "next_cursor": None})
        ),
    )
    connector = RestWebhookConnector(first, remote, tmp_path / "refresh.sqlite", b"k" * 32)
    assert not connector.import_page("refresh")
    connector.close()
    connector = RestWebhookConnector(second, remote, tmp_path / "refresh.sqlite", b"k" * 32)
    assert not connector.import_page("refresh")
    connector.close()
    remote.close()
