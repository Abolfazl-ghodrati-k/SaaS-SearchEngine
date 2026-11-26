"""Real catalog spelling mutation, receipt compatibility and scoped candidate evidence."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_acceptance import setup as setup
from test_catalog_brand_alias_contract import LEGACY_HASH
from test_rich_catalog import send, visible
from test_snapshot import auth

from search_platform.configuration.catalog_alias_candidates import load_brand_candidates
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def read_brand(f):
    response = f["client"].get("/v1/catalog/brand/brand", headers=auth(f))
    assert response.status_code == 200, response.text
    return response.json()["payload"]


def test_brand_alias_create_replace_patch_clear_and_receipt_compatibility(setup):
    f = setup
    legacy = send(f, payload={"type": "brand", "name": "Brand"}, event_id="legacy-brand")
    assert legacy.status_code == 202, legacy.text
    incarnation = legacy.json()["incarnation"]
    with f["admin"].connect() as connection:
        stored = connection.execute(
            text("""SELECT request_hash FROM platform.catalog_receipt
              WHERE tenant_id=:tenant AND event_id='legacy-brand'"""),
            {"tenant": f["tenants"][0]},
        ).scalar_one()
    assert stored == LEGACY_HASH
    replay = send(
        f, payload={"type": "brand", "name": "Brand", "aliases": []}, event_id="legacy-brand"
    )
    assert replay.status_code == 202 and replay.json()["duplicate"], replay.text
    changed_event = send(
        f,
        payload={"type": "brand", "name": "Brand", "aliases": ["برند"]},
        event_id="legacy-brand",
    )
    assert changed_event.status_code == 409, changed_event.text
    assert changed_event.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    for revision, operation, fields, expected in (
        (
            1,
            "replace",
            {"payload": {"type": "brand", "name": "Acme", "aliases": ["اکمه"]}},
            ["اکمه"],
        ),
        (2, "patch", {"changes": {"name": "Acme renamed"}, "field_mask": ["name"]}, ["اکمه"]),
        (3, "patch", {"changes": {"aliases": []}, "field_mask": ["aliases"]}, []),
        (
            4,
            "patch",
            {"changes": {"aliases": ["Acme brand"]}, "field_mask": ["aliases"]},
            ["Acme brand"],
        ),
        (5, "replace", {"payload": {"type": "brand", "name": "Acme"}}, []),
    ):
        value = send(
            f,
            operation=operation,
            incarnation=incarnation,
            expected_head_revision=revision,
            **fields,
        )
        assert value.status_code == 202, value.text
        assert read_brand(f).get("aliases", []) == expected


def test_nonempty_brand_aliases_create_and_replay_are_scoped_explicit_evidence(setup):
    f = setup
    payload = {"type": "brand", "name": "Acme", "aliases": ["اکمه", "Acme brand"]}
    response = send(f, payload=payload, event_id="explicit-create")
    assert response.status_code == 202, response.text
    assert send(f, payload=payload, event_id="explicit-create").json()["duplicate"]
    assert read_brand(f) == payload
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(f["runtime"], claims) as (connection, _):
        assert load_brand_candidates(connection, f["tenants"][0]) == []
    visible(f, "brand", "brand", response.json())
    with authenticated_transaction(f["runtime"], claims) as (connection, _):
        assert load_brand_candidates(connection, f["tenants"][0]) == [
            {"id": "brand", "name": "Acme", "aliases": payload["aliases"]}
        ]
        assert load_brand_candidates(connection, f["tenants"][1]) == []
    other = verify_bearer("Bearer " + f["other"], f["settings"])
    with authenticated_transaction(f["runtime"], other) as (connection, _):
        assert load_brand_candidates(connection, f["tenants"][0]) == []
    for invalid in ([None], [""], ["x" * 129], ["x"] * 17, [["nested"]]):
        with pytest.raises(DBAPIError), f["admin"].begin() as connection:
            connection.execute(
                text("UPDATE platform.catalog_brand SET aliases=:aliases WHERE tenant_id=:tenant"),
                {"aliases": invalid, "tenant": f["tenants"][0]},
            )
