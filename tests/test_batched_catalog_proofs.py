"""Batch proof equivalence, stale dependencies, admission bounds and source fences."""

import json
from uuid import uuid4

import pytest
from psycopg.types.json import set_json_loads
from pydantic_core import from_json
from sqlalchemy import event, text
from test_acceptance import setup as setup
from test_indexing import indexing as indexing
from test_projection import projection as projection
from test_rich_profile_search import rich

from search_platform.configuration import compiled_index_construction
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.performance import measuring
from search_platform.search.exact_snapshot import compact, restore
from search_platform.search.profile import _candidate_proofs, _scan, _verified, compile_query
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def proofs(f, tenant=None, items=None, token=None):
    claims = verify_bearer("Bearer " + (token or f["tokens"][0]), f["settings"])
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        parameters = {"tenant": tenant or f["tenants"][0], "items": items or ["a", "b", "c"]}
        actual = {
            r["item_id"]: dict(r)
            for r in c.execute(
                text(
                    "SELECT * FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))"
                ),
                parameters,
            ).mappings()
        }
        expected = {}
        for item, row in actual.items():
            catalog = row["catalog"] or {}
            valid = c.execute(
                text("""SELECT platform.catalog_dependency_proofs(:tenant,CAST(:dependencies AS jsonb))
                  AND platform.catalog_offer_set_proof(:tenant,:item,:revision)"""),
                {
                    "tenant": parameters["tenant"],
                    "item": item,
                    "dependencies": json.dumps(catalog.get("dependencies", [])),
                    "revision": catalog.get("catalog_offer_set_revision", 0),
                },
            ).scalar_one()
            expected[item] = {**row, "dependencies_current": valid}
        return actual, expected


@pytest.mark.parametrize("change", ["current", "head", "incarnation", "lifecycle", "offer_set"])
def test_batched_proofs_equal_individual_proofs(indexing, monkeypatch, change):
    f = indexing
    rich(f, monkeypatch)
    with f["admin"].begin() as c:
        if change in ("head", "incarnation", "lifecycle"):
            expression = {
                "head": "head_revision=head_revision+1",
                "incarnation": "incarnation=:incarnation",
                "lifecycle": "lifecycle='tombstoned'",
            }[change]
            c.execute(
                text(
                    f"UPDATE platform.catalog_identity SET {expression} WHERE tenant_id=:tenant AND entity_type='brand' AND entity_id='brand'"
                ),
                {"tenant": f["tenants"][0], "incarnation": uuid4()},
            )
        elif change == "offer_set":
            c.execute(
                text(
                    "UPDATE platform.catalog_offer_set SET revision=revision+1 WHERE tenant_id=:tenant AND item_id='a'"
                ),
                {"tenant": f["tenants"][0]},
            )
    actual, expected = proofs(f)
    assert actual == expected and set(actual) == {"a", "b"}
    assert actual["a"]["dependencies_current"] is (change == "current")
    assert actual["b"]["dependencies_current"] is (change in ("current", "offer_set"))


def test_batched_proofs_enforce_tenant_bounds_and_revocation(indexing, monkeypatch):
    f = indexing
    rich(f, monkeypatch)
    assert proofs(f, tenant=f["tenants"][1])[0] == {}
    assert proofs(f, token=f["tokens"][1])[0] == {}
    assert proofs(f, items=["a"] * 101)[0] == {}
    assert proofs(f, items=["a"] * 100)[0].keys() == {"a"}
    empty_catalog, reference = proofs(f, items=["shared"])
    assert empty_catalog == reference and set(empty_catalog) == {"shared"}
    assert empty_catalog["shared"]["catalog"] is None
    assert empty_catalog["shared"]["dependencies_current"]
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        c.execute(text("SELECT set_config('app.credential_version','999',true)"))
        assert (
            c.execute(
                text("SELECT * FROM platform.catalog_candidate_payloads(:tenant,ARRAY['a'])"),
                {"tenant": f["tenants"][0]},
            ).all()
            == []
        )


@pytest.mark.parametrize("batch_size", [1, 2, 100])
def test_combined_proof_statement_equals_individual_bounded_calls(
    indexing, monkeypatch, batch_size
):
    f = indexing
    target, _ = rich(f, monkeypatch)
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    hits = [
        {"item_id": identifier, "rich_digest": "diagnostic"} for identifier in ("a", "b", "shared")
    ]
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        statements = []

        def capture(connection, cursor, statement, parameters, context, many):
            statements.append(statement)

        event.listen(c, "before_cursor_execute", capture)
        try:
            actual = _candidate_proofs(
                c, f["tenants"][0], target["generation_id"], hits, batch_size
            )
        finally:
            event.remove(c, "before_cursor_execute", capture)
        assert len(statements) == 1
        expected = {}
        for hit in hits:
            expected.update(
                _candidate_proofs(c, f["tenants"][0], target["generation_id"], [hit], 1)
            )
        assert actual == expected and set(actual) == {"a", "b", "shared"}
        assert (
            _candidate_proofs(c, f["tenants"][1], target["generation_id"], hits, batch_size) == {}
        )


def test_canonical_payload_budget_is_enforced_before_driver_json_decoding(indexing, monkeypatch):
    f = indexing
    target, _ = rich(f, monkeypatch)
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    hits = [{"item_id": identifier, "rich_digest": "proof"} for identifier in ("a", "b", "shared")]
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        expected = _candidate_proofs(c, f["tenants"][0], target["generation_id"], hits)
        actual = _candidate_proofs(
            c, f["tenants"][0], target["generation_id"], hits, max_payload_bytes=1048576
        )
        assert {
            key: {k: v for k, v in row.items() if k != "payload_budget_exceeded"}
            for key, row in actual.items()
        } == expected
        decoded = []
        driver = c.connection.driver_connection

        def capture(value):
            decoded.append(len(value))
            return from_json(value)

        set_json_loads(capture, driver)
        try:
            with pytest.raises(AcceptanceError) as failure:
                _candidate_proofs(
                    c, f["tenants"][0], target["generation_id"], hits, max_payload_bytes=1
                )
            assert failure.value.error.code == "SEARCH_MEMORY_LIMIT"
            assert decoded == [], "Oversized canonical JSON must never reach the client decoder"
            assert (
                _candidate_proofs(
                    c, f["tenants"][1], target["generation_id"], hits, max_payload_bytes=1
                )
                == {}
            )
        finally:
            set_json_loads(from_json, driver)


def test_oversized_proof_groups_shrink_without_changing_candidate_order(indexing, monkeypatch):
    f = indexing
    target, _ = rich(f, monkeypatch)
    tenant = f["tenants"][0]
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(
        f["runtime"].execution_options(isolation_level="REPEATABLE READ"), claims, compact=True
    ) as (c, _):
        generation = (
            c.execute(
                text("SELECT * FROM platform.search_generation WHERE generation_id=:generation"),
                {"generation": target["generation_id"]},
            )
            .mappings()
            .one()
        )
        artifact = compiled_index_construction._load_artifact(c, generation)
        grouping = artifact.grouping.model_dump(mode="json") if artifact.grouping else None
        body, _, _ = compile_query(artifact, ProfileSearchRequest(q="shared"), tenant)
        hits = _scan(f["adapter"], target["physical_index"], body, tenant, rich=True)
        single_payload = c.execute(
            text("""SELECT max(octet_length(catalog::text)) FROM
              platform.catalog_candidate_payloads(:tenant,ARRAY['a','b','shared'])"""),
            {"tenant": tenant},
        ).scalar_one()
        expected = _verified(c, tenant, target["generation_id"], hits, grouping=grouping)
        assert len(expected) >= 2
        with measuring(True) as phases:
            actual = _verified(
                c,
                tenant,
                target["generation_id"],
                hits,
                grouping=grouping,
                max_payload_bytes=single_payload,
            )
        assert actual == expected
        assert phases["proof_byte_retries"] >= 1
        assert phases["proof_input_count"] > len(hits)
        assert phases["verification_input_count"] == len(hits)

        compact_rows = [compact(hit) for hit in expected]
        with measuring(True) as cursor_phases:
            restored = restore(
                c,
                tenant,
                target["generation_id"],
                compact_rows,
                artifact.index_contract.schema_version,
                grouping,
                100,
                max_payload_bytes=single_payload,
            )
        assert restored == expected
        assert cursor_phases["proof_byte_retries"] >= 1
        assert cursor_phases["proof_input_count"] > len(compact_rows)


@pytest.mark.parametrize(
    "change",
    [
        "current",
        "off_page_dependency",
        "catalog_without_revision",
        "ignored_catalog_field",
        "source",
        "fields",
    ],
)
@pytest.mark.parametrize("packed", [False, True, "mixed", "raw", "mixed_raw"])
def test_cursor_catalog_witness_is_reverified_without_payload_decoding(
    indexing, monkeypatch, change, packed
):
    f = indexing
    target, _ = rich(f, monkeypatch)
    tenant = f["tenants"][0]
    claims = verify_bearer("Bearer " + f["tokens"][0], f["settings"])
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        generation = (
            c.execute(
                text("SELECT * FROM platform.search_generation WHERE generation_id=:g"),
                {"g": target["generation_id"]},
            )
            .mappings()
            .one()
        )
        artifact = compiled_index_construction._load_artifact(c, generation)
        grouping = artifact.grouping.model_dump(mode="json") if artifact.grouping else None
        body, _, _ = compile_query(artifact, ProfileSearchRequest(q="shared"), tenant)
        hits = _scan(f["adapter"], target["physical_index"], body, tenant, rich=True)
        expected = _verified(
            c, tenant, target["generation_id"], hits, grouping=grouping, retain_catalog_witness=True
        )
        rows = [
            compact(hit, pack_fields=packed, compress_fields=packed not in ("raw", "mixed_raw"))
            for hit in expected
        ]
        if packed in ("mixed", "mixed_raw"):
            rows[0] = compact(expected[0], retain_witness=False)
            expected[0] = {
                key: value for key, value in expected[0].items() if key != "_catalog_witness"
            }
        assert rows and any("catalog_witness" in row for row in rows)
    with f["admin"].begin() as c:
        if change == "off_page_dependency":
            c.execute(
                text(
                    "UPDATE platform.catalog_identity SET head_revision=head_revision+1 WHERE tenant_id=:t AND entity_type='brand' AND entity_id='brand'"
                ),
                {"t": tenant},
            )
        elif change == "catalog_without_revision":
            c.execute(
                text(
                    "UPDATE platform.item_materialization SET document=jsonb_set(document,'{catalog,source_priority}', '7'::jsonb) WHERE tenant_id=:t AND item_id=:item"
                ),
                {"t": tenant, "item": rows[-1]["item_id"]},
            )
        elif change == "ignored_catalog_field":
            c.execute(
                text(
                    "UPDATE platform.item_materialization SET document=jsonb_set(document,'{catalog,unindexed_marker}', '\"not indexed\"'::jsonb) WHERE tenant_id=:t AND item_id=:item"
                ),
                {"t": tenant, "item": rows[-1]["item_id"]},
            )
        elif change == "source":
            rows[-1]["catalog_witness"]["source"] = "foreign-source"
        elif change == "fields":
            if packed:
                import base64
                import zlib

                from search_platform.indexing.document import canonical_json
                from search_platform.search.exact_snapshot import unpack_fields

                fields = unpack_fields(rows[-1])
                fields["description"] = "forged fields"
                if "rich_fields_json" in rows[-1]:
                    rows[-1]["rich_fields_json"] = canonical_json(fields)
                else:
                    rows[-1]["rich_fields_zlib"] = base64.b64encode(
                        zlib.compress(canonical_json(fields).encode())
                    ).decode()
            else:
                rows[-1]["rich_fields"]["description"] = "forged fields"
    with authenticated_transaction(f["runtime"], claims, compact=True) as (c, _):
        decoded = []
        driver = c.connection.driver_connection

        def capture(value):
            decoded.append(len(value))
            return from_json(value)

        set_json_loads(capture, driver)
        try:
            with measuring(True) as phases:
                if change in ("current", "ignored_catalog_field"):
                    actual = restore(
                        c,
                        tenant,
                        target["generation_id"],
                        rows,
                        artifact.index_contract.schema_version,
                        grouping,
                        100,
                        max_payload_bytes=1048576,
                    )
                    assert actual == expected
                    assert (
                        restore(
                            c,
                            tenant,
                            target["generation_id"],
                            rows,
                            artifact.index_contract.schema_version,
                            grouping,
                            100,
                        )
                        == expected
                    )
                    if packed in ("mixed", "mixed_raw"):
                        assert phases["cursor_reconstructed_rows"] == len(rows) * 2
                    elif change == "current":
                        assert phases["cursor_witness_rows"] == len(rows) * 2
                    else:
                        assert phases["cursor_witness_fallback_rows"] == len(rows) * 2
                        assert phases["cursor_reconstructed_rows"] == len(rows) * 2
                else:
                    with pytest.raises(AcceptanceError) as failure:
                        restore(
                            c,
                            tenant,
                            target["generation_id"],
                            rows,
                            artifact.index_contract.schema_version,
                            grouping,
                            100,
                            max_payload_bytes=1048576,
                        )
                    assert failure.value.error.code == "SEARCH_CURSOR_STALE"
            if change in ("ignored_catalog_field", "catalog_without_revision"):
                assert decoded, "Changed raw data must use the original canonical reconstruction"
            elif packed not in ("mixed", "mixed_raw"):
                assert decoded == [], "Full canonical payloads must stay on the server"
        finally:
            set_json_loads(from_json, driver)
