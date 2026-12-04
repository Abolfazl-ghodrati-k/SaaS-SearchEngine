"""Real authenticated intake, paid search, late joins, and privacy fences."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import text
from test_acceptance import setup as setup
from test_customer_accounts import customer_env as customer_env
from test_customer_accounts import headers
from test_protected_customer_billing import _financial_state
from test_protected_customer_billing import protected_customer as protected_customer

from search_platform.measurement.receipts import ReceiptQueue
from search_platform.measurement.references import sign, verify
from search_platform.tenancy.authentication import verify_bearer

KEY = "measurement-test-signing-key-with-at-least-32-bytes"
PREFIX = "/v1/measurements"


def enroll(client, scopes):
    settings = client.app.state.settings
    settings.measurement_enabled = True
    settings.measurement_sources = scopes
    settings.measurement_signing_keys = SecretStr(json.dumps({"v1": KEY}))
    settings.measurement_active_key_id = "v1"
    return settings


def register(client, authorization, body=None, session=None):
    payload = {
        "search_id": str(uuid4()),
        "session_id": str(session or uuid4()),
        "search": body or {"q": "shared", "size": 1},
    }
    response = client.post(PREFIX + "/searches", json=payload, headers=authorization)
    assert response.status_code == 201, response.text
    return payload, response.json()["search_reference"]


def fact(reference, kind="impression", occurred_at=None, **changes):
    values = {
        "event_id": str(uuid4()),
        "event_type": kind,
        "occurred_at": (occurred_at or datetime.now(timezone.utc)).isoformat(),
        "reference": reference,
        "item_id": "a",
        "position": 1,
    }
    return values | changes


def intake(client, authorization, *events):
    return client.post(PREFIX + "/events", json={"events": events}, headers=authorization)


def snapshot(client, authorization, as_of=None, pilot=None):
    cutoff = as_of or datetime.now(timezone.utc)
    params = {
        "since": (cutoff - timedelta(hours=1)).isoformat(),
        "until": cutoff.isoformat(),
        "as_of": cutoff.isoformat(),
    }
    if pilot is not None:
        params["pilot"] = pilot
    response = client.get(
        PREFIX + "/report",
        headers=authorization,
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


def eligible(client, authorization, settings, search_reference):
    claims = verify_bearer(authorization["Authorization"], settings)
    reference = verify(search_reference, "search", claims, settings)
    values = reference.model_dump(mode="json")
    values.update(
        kind="eligible",
        generation_id=str(uuid4()),
        compiled_semantic_digest="sha256:" + "a" * 64,
        policy_digest="sha256:" + "b" * 64,
        expires_at=reference.retention_expires_at,
        items=[{"item_id": "a", "position": 1}],
    )
    return sign(values, settings)


def test_paid_search_replay_render_and_commerce_join_then_delete(protected_customer):
    env = protected_customer
    client, account = env["client"], env["account"]
    tenant = account["account"]["tenant_id"]
    source = account["account"]["source_id"]
    authorization = headers(account)
    settings = enroll(client, [tenant + "/" + source])
    queue = ReceiptQueue(settings)
    client.app.state.measurement_receipts = queue
    try:
        query = {"q": "decoy ordinary title", "size": 1}
        registration, reference = register(client, authorization, query)
        key = str(uuid4())
        opening = _financial_state(env, account)
        measured_headers = headers(account, key) | {"X-Search-Measurement": reference}
        first = client.post("/v2/search", json=query, headers=measured_headers)
        assert first.status_code == 200, first.text
        if first.json().get("context"):
            env["contexts"].add(first.json()["context"]["token"])
        ref = first.headers["X-Search-Results-Reference"]
        signed = verify(
            ref, "eligible", verify_bearer(authorization["Authorization"], settings), settings
        )
        assert str(signed.generation_id) == first.json()["generation_id"]
        assert signed.compiled_semantic_digest == first.json()["compiled_semantic_digest"]
        assert signed.policy_digest == first.json()["policy"]["digest"]
        item = first.json()["items"][0]["item_id"]
        amount = int(first.headers["X-Search-Cost-Rial"])
        assert _financial_state(env, account) == opening - amount
        replay = client.post("/v2/search", json=query, headers=measured_headers)
        assert replay.status_code == 200 and replay.content == first.content
        assert replay.headers["X-Idempotent-Replay"] == "true"
        assert _financial_state(env, account) == opening - amount
        queue.pending.join()
        assert snapshot(client, authorization)["totals"].get("impression_events", 0) == 0

        occurred = datetime.now(timezone.utc)
        events = [
            fact(ref, kind, occurred_at=occurred, item_id=item)
            for kind in ("impression", "click", "cart_add")
        ]
        purchase = fact(
            ref, "purchase", occurred_at=occurred, item_id=item, business_key=str(uuid4())
        )
        result = intake(client, authorization, *events, purchase)
        assert result.status_code == 202, result.text
        duplicate = intake(client, authorization, purchase)
        assert duplicate.status_code == 202 and duplicate.json()["events"][0]["duplicate"]
        business_retry = intake(client, authorization, purchase | {"event_id": str(uuid4())})
        assert business_retry.status_code == 202 and business_retry.json()["events"][0]["duplicate"]
        report = snapshot(client, authorization)
        assert report["totals"]["registered_searches"] == 1
        assert report["totals"]["rendered_searches"] == 1
        assert report["totals"]["joined_clicks"] == 1
        assert report["totals"]["attributed_cart_add"] == 1
        assert report["totals"]["attributed_purchase"] == 1
        assert report["totals"]["duplicate_submissions"] == 2
        assert report["totals"]["immature_purchases"] == 1
        assert _financial_state(env, account) == opening - amount

        deleted = client.delete(
            PREFIX + "/sessions/" + registration["session_id"], headers=authorization
        )
        assert deleted.status_code == 200 and deleted.json()["deleted_searches"] == 1
        assert intake(client, authorization, events[0]).status_code == 410
        assert (
            client.get(
                PREFIX + "/events/" + purchase["event_id"], headers=authorization
            ).status_code
            == 404
        )
        assert snapshot(client, authorization)["totals"].get("registered_searches", 0) == 0
    finally:
        queue.close()
        client.app.state.measurement_receipts = None
        settings.measurement_enabled = False


def test_late_impression_recomputes_join_with_stable_receipt_cutoff(setup):
    client = setup["client"]
    tenant = setup["tenants"][0]
    auth = {"Authorization": "Bearer " + setup["tokens"][0]}
    settings = enroll(client, [tenant + "/source"])
    _, search_ref = register(client, auth)
    ref = eligible(client, auth, settings, search_ref)
    occurred = datetime.now(timezone.utc)
    click = fact(ref, "click", occurred_at=occurred)
    assert intake(client, auth, click).status_code == 202
    cutoff = datetime.now(timezone.utc)
    initial = snapshot(client, auth, cutoff)
    assert initial["totals"]["unjoined_clicks"] == 1
    impression = fact(ref, occurred_at=occurred)
    assert intake(client, auth, impression).status_code == 202
    assert snapshot(client, auth, cutoff) == initial
    assert snapshot(client, auth)["totals"]["joined_clicks"] == 1


def test_scope_conflicts_retention_and_disabled_deletion(setup):
    client = setup["client"]
    first, other = setup["tenants"]
    auth = {"Authorization": "Bearer " + setup["tokens"][0]}
    foreign = {"Authorization": "Bearer " + setup["tokens"][1]}
    settings = enroll(client, [first + "/source", other + "/source"])
    registration, search_ref = register(client, auth)
    ref = eligible(client, auth, settings, search_ref)
    event = fact(ref)
    assert intake(client, foreign, event).status_code == 400
    assert intake(client, auth, event | {"position": 2}).status_code == 400
    assert intake(client, auth, event).status_code == 202
    assert intake(client, auth, event | {"event_type": "click"}).status_code == 409
    assert client.get(PREFIX + "/events/" + event["event_id"], headers=foreign).status_code == 404
    settings.measurement_enabled = False
    assert client.get(PREFIX + "/events/" + event["event_id"], headers=auth).status_code == 200
    assert snapshot(client, auth)["totals"]["impression_events"] == 1
    settings.measurement_enabled = True

    # Move the retained parent to a genuine past lifetime, then purge through HTTP.
    with setup["admin"].begin() as connection:
        connection.execute(
            text("DELETE FROM platform.measurement_event WHERE tenant_id=:tenant"),
            {"tenant": first},
        )
        connection.execute(
            text("""UPDATE platform.measurement_search SET
          registered_at=statement_timestamp()-interval '2 days',
          expires_at=statement_timestamp()-interval '1 day',
          reference_expires_at=statement_timestamp()-interval '1 day'
          WHERE tenant_id=:tenant"""),
            {"tenant": first},
        )
    settings.measurement_enabled = False
    purged = client.post(PREFIX + "/retention/purge", headers=auth)
    assert purged.status_code == 200 and purged.json()["measurement_search"] == 1
    deleted = client.delete(PREFIX + "/sessions/" + registration["session_id"], headers=auth)
    assert deleted.status_code == 200
    settings.measurement_enabled = True
    retry = client.post(PREFIX + "/searches", json=registration, headers=auth)
    assert retry.status_code == 410

    # Renew an expired retained fence when this session is deleted again.
    with setup["admin"].begin() as connection:
        connection.execute(
            text("""UPDATE platform.measurement_deleted_session
          SET deleted_at=clock_timestamp()-interval '32 days',
              expires_at=clock_timestamp()-interval '1 day'
          WHERE tenant_id=:tenant"""),
            {"tenant": first},
        )
    renewed, _ = register(client, auth, session=registration["session_id"])
    deleted_again = client.delete(PREFIX + "/sessions/" + renewed["session_id"], headers=auth)
    assert deleted_again.status_code == 200 and deleted_again.json()["deleted_searches"] == 1
    resurrected = client.post(PREFIX + "/searches", json=renewed, headers=auth)
    assert resurrected.status_code == 410


def test_result_versions_and_previous_pilot_remain_distinct(setup):
    client = setup["client"]
    tenant = setup["tenants"][0]
    auth = {"Authorization": "Bearer " + setup["tokens"][0]}
    settings = enroll(client, [tenant + "/source"])
    _, search_ref = register(client, auth)
    first = eligible(client, auth, settings, search_ref)
    second = eligible(client, auth, settings, search_ref)
    occurred = datetime.now(timezone.utc)
    impression = fact(first, occurred_at=occurred)
    click = fact(second, "click", occurred_at=occurred)
    assert intake(client, auth, impression, click).status_code == 202
    assert snapshot(client, auth)["totals"]["unjoined_clicks"] == 1
    assert intake(client, auth, fact(second, occurred_at=occurred)).status_code == 202
    assert snapshot(client, auth)["totals"]["joined_clicks"] == 1

    purchase = fact(first, "purchase", occurred_at=occurred, business_key=str(uuid4()))
    assert intake(client, auth, purchase).status_code == 202
    changed = purchase | {"event_id": str(uuid4()), "reference": second}
    assert intake(client, auth, changed).status_code == 409
    assert snapshot(client, auth)["totals"]["purchase_events"] == 1

    original_pilot = settings.measurement_pilot_id
    settings.measurement_pilot_id = "next-pilot"
    assert snapshot(client, auth)["totals"].get("registered_searches", 0) == 0
    previous = snapshot(client, auth, pilot=original_pilot)
    assert previous["pilot_id"] == original_pilot
    assert previous["totals"]["registered_searches"] == 1
    assert previous["totals"]["joined_clicks"] == 1


def test_event_key_scopes_are_separate_from_search_and_owner_maintenance(customer_env):
    env = customer_env
    client, account = env["client"], env["register"]()
    owner = headers(account)
    settings = enroll(
        client, [account["account"]["tenant_id"] + "/" + account["account"]["source_id"]]
    )
    keys = {}
    for scope in ("events:read", "events:write", "catalog:read"):
        response = client.post(
            "/v1/api-keys", json={"name": scope, "scopes": [scope]}, headers=owner
        )
        assert response.status_code == 201, response.text
        keys[scope] = {"Authorization": "Bearer " + response.json()["secret"]}
    writer, reader = keys["events:write"], keys["events:read"]
    registration, search_ref = register(client, writer)
    ref = eligible(client, owner, settings, search_ref)
    event = fact(ref)
    assert intake(client, writer, event).status_code == 202
    assert intake(client, reader, event).status_code == 403
    url = PREFIX + "/events/" + event["event_id"]
    assert client.get(url, headers=reader).status_code == 200
    assert client.get(url, headers=writer).status_code == 403
    assert client.get(url, headers=keys["catalog:read"]).status_code == 403
    assert client.post(PREFIX + "/retention/purge", headers=writer).status_code == 403
    assert client.post("/v2/search", headers=writer, json={"q": "shared"}).status_code == 403
    deletion = PREFIX + "/sessions/" + registration["session_id"]
    assert client.delete(deletion, headers=reader).status_code == 403
    assert client.delete(deletion, headers=writer).status_code == 200
