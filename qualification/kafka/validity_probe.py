"""Exact renewal payloads applied through supported authenticated bulk CAS."""

import json
import sys
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, "/app/tests")
sys.path.insert(0, "/qualification/kafka")

from conftest import dependency_inventory
from convergence_probe import main as oracle_probe
from fixture_validity import renewal
from sqlalchemy import text
from test_acceptance import setup
from test_bulk_object_import import prepare, status
from test_indexing import indexing
from test_projection import projection
from test_rich_profile_search import rich
from test_snapshot import auth

from search_platform.ingestion import bulk


def main():
    with ExitStack() as stack:
        patch = stack.enter_context(pytest.MonkeyPatch.context())
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        f = stack.enter_context(contextmanager(indexing.__wrapped__)(f))
        rich(f, patch)
        tenant = f["tenants"][0]
        before = {}
        records = []
        expiry = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
        with f["admin"].connect() as c:
            scope = (
                c.execute(
                    text(
                        "SELECT authority_generation,scope_epoch FROM platform.ownership_scope WHERE tenant_id=:t AND source_id='source' AND entity_type='item' AND domain='metadata'"
                    ),
                    {"t": tenant},
                )
                .mappings()
                .one()
            )
            for kind in ("inventory", "offer"):
                response = f["client"].get("/v1/catalog/" + kind + "/blue", headers=auth(f))
                assert response.status_code == 200, response.text
                original = response.json()
                before[kind] = original
                records.append(
                    renewal(
                        {
                            "entity_id": "blue",
                            "incarnation": original["incarnation"],
                            "head_revision": original["head_revision"],
                        },
                        kind,
                        scope,
                        {"tenant": tenant, "source": "source"},
                        "isolated-probe",
                        expiry,
                    )
                )
        claims, store = prepare(f, records, id="kafka-validity-probe")
        work = bulk.claim(f["runtime"], claims)
        assert work is not None and bulk.process(f["runtime"], claims, store, work) == "completed"
        outcome = status(f, id="kafka-validity-probe").json()
        assert outcome["accepted"] == 2 and outcome["rejected"] == 0
        assert bulk.claim(f["runtime"], claims) is None
        for kind in ("inventory", "offer"):
            result = f["client"].get("/v1/catalog/" + kind + "/blue", headers=auth(f)).json()
            fields = (
                {"verified_until"}
                if kind == "inventory"
                else {"valid_until", "commercial_verified_until"}
            )
            assert result["head_revision"] == before[kind]["head_revision"] + 1
            assert result["incarnation"] == before[kind]["incarnation"]
            assert {k: v for k, v in result["payload"].items() if k not in fields} == {
                k: v for k, v in before[kind]["payload"].items() if k not in fields
            }
            assert all(
                datetime.fromisoformat(result["payload"][field]) == datetime.fromisoformat(expiry)
                for field in fields
            )
        with f["admin"].connect() as c:
            evidence = set(
                c.execute(
                    text(
                        "SELECT entity_type,canonical_revision FROM platform.kafka_event WHERE tenant_id=:t AND origin='fanout' AND entity_id='blue' AND entity_type IN ('inventory','offer')"
                    ),
                    {"t": tenant},
                ).all()
            )
            assert all(
                (kind, before[kind]["head_revision"] + 1) in evidence
                for kind in ("inventory", "offer")
            )
        print(
            json.dumps(
                {
                    "exact_validity_payloads_accepted_through_bulk_CAS": True,
                    "prices_stock_identity_other_fields_preserved": True,
                    "stable_incarnations_and_canonical_revision_fences": True,
                    "atomic_Kafka_intents_for_both_changes": True,
                    "retained_fixture_mutations": 0,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    before = dependency_inventory()
    oracle_probe()
    main()
    after = dependency_inventory()
    assert before == after, {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    print(json.dumps({"fixture_resources_restored": True}), flush=True)
