"""Exercise exact-profile shadow construction against isolated real dependencies."""

import json
import sqlite3
import sys
from contextlib import ExitStack, contextmanager
from uuid import UUID

sys.path.insert(0, "/app/tests")
sys.path.insert(0, "/qualification/kafka")

from conftest import dependency_inventory
from convergence import audit
from shadow_generation import active, binding, build_candidate
from sqlalchemy import text
from test_acceptance import setup
from test_indexing import delete_fixture_indexes, indexing
from test_lexical_registry import headers
from test_plan_generation_activation import pass_validation, request_activation, take_activation
from test_projection import projection

from search_platform.configuration import compiled_index_construction
from search_platform.indexing import catchup, plan_activation, rebuild, validation
from search_platform.indexing.store import claim as claim_index
from search_platform.indexing.store import process as process_index


class API:
    def __init__(self, fixture):
        self.f = fixture

    def post(self, path, body, *, key=None):
        response = self.f["client"].post(
            path,
            json=body,
            headers={**headers(self.f), **({"Idempotency-Key": key} if key else {})},
        )
        assert response.status_code in (200, 201, 202), (
            path,
            response.status_code,
            response.json(),
        )
        return response.json()

    def poll(self, path, status, *, deadline):
        for _ in range(40):
            response = self.f["client"].get(path, headers=headers(self.f))
            assert response.status_code == 200, response.json()
            result = response.json()
            if result["status"] == status:
                return result
            assert result["status"] not in ("failed", "invalidated", "cancelled"), result
            self.tick()
        raise AssertionError((path, result))

    def tick(self):
        f, tenant = self.f, self.f["tenants"][0]
        for module in (compiled_index_construction, rebuild, catchup, validation, plan_activation):
            if work := module.claim(f["worker"], tenant, "shadow-probe", 30):
                if module in (rebuild, catchup):
                    module.process(f["worker"], work, adapter=f["adapter"])
                else:
                    module.process(f["worker"], f["adapter"], work)
        while work := claim_index(f["worker"], tenant, "shadow-probe", 30):
            assert process_index(f["worker"], f["adapter"], work)
        # Test scheduler only: accelerate persisted backoff, never lifecycle state.
        with f["admin"].begin() as c:
            for table in (
                "generation_rebuild",
                "generation_catchup",
                "generation_validation",
                "plan_generation_activation",
            ):
                c.execute(
                    text(
                        f"UPDATE platform.{table} SET next_attempt_at=clock_timestamp() "
                        "WHERE tenant_id=:t AND status='retry_wait'"
                    ),
                    {"t": tenant},
                )


def checked(f, generation):
    with f["admin"].begin() as c:
        count = c.execute(
            text(
                "SELECT count(*) FROM platform.canonical_item WHERE tenant_id=:t "
                "AND lifecycle='active'"
            ),
            {"t": f["tenants"][0]},
        ).scalar_one()
    with sqlite3.connect(":memory:") as ledger:
        ledger.execute(
            "CREATE TABLE expected(item TEXT PRIMARY KEY,hash TEXT,revision INTEGER,lifecycle TEXT,seen INTEGER)"
        )
        return audit(
            f["admin"], f["adapter"], f["tenants"][0], ledger, count, generation_id=UUID(generation)
        )


def cleanup_candidate(f, candidate):
    """Remove only this isolated candidate, in reverse provenance order.

    The ordinary fixture cleanup predates a second managed generation whose
    baseline references the first. Production provenance is never changed here.
    """
    target = candidate.get("generation", {}).get("generation_id")
    params = {
        "t": f["tenants"][0],
        "g": target,
        "plan": candidate["plan_id"],
        "analysis": candidate["analysis_id"],
        "baseline": candidate["baseline_id"],
    }
    if target and "adapter" in f:
        delete_fixture_indexes(f["adapter"], [UUID(target)])
    with f["admin"].begin() as c:
        if target:
            for table in (
                "plan_generation_activation_attempt",
                "generation_activation",
                "generation_validation_attempt",
                "generation_catchup_attempt",
                "visibility_transition",
                "visibility_progress",
                "visibility_work",
                "index_transition",
                "index_progress",
                "index_work",
                "generation_rebuild_item",
                "generation_rebuild",
                "generation_index_construction",
                "generation_transition",
                "search_generation",
            ):
                c.execute(
                    text(f"DELETE FROM platform.{table} WHERE tenant_id=:t AND generation_id=:g"),
                    params,
                )
        c.execute(
            text("DELETE FROM platform.generation_plan WHERE tenant_id=:t AND plan_id=:plan"),
            params,
        )
        c.execute(
            text(
                "DELETE FROM platform.serving_compatibility_analysis WHERE tenant_id=:t AND analysis_id=:analysis"
            ),
            params,
        )
        c.execute(
            text(
                "DELETE FROM platform.serving_baseline WHERE tenant_id=:t AND baseline_id=:baseline"
            ),
            params,
        )


def main():
    with ExitStack() as stack:
        f = stack.enter_context(contextmanager(setup.__wrapped__)())
        f = stack.enter_context(contextmanager(projection.__wrapped__)(f))
        f = stack.enter_context(contextmanager(indexing.__wrapped__)(f))
        original, _ = pass_validation(f)
        assert request_activation(f).status_code == 202
        assert plan_activation.process(f["worker"], f["adapter"], take_activation(f)) == "active"
        source = active(f["admin"], f["tenants"][0])
        candidate = {
            "baseline_id": "shadow-probe-baseline",
            "activation_id": "shadow-probe-activation",
            "analysis_id": "shadow-probe-analysis",
            "plan_id": "shadow-probe-plan",
            "stages": {},
        }
        stack.callback(cleanup_candidate, f, candidate)
        api = API(f)
        path = build_candidate(api, source, candidate, 60)
        assert candidate["generation"]["generation_id"] != original["generation_id"]
        assert binding(active(f["admin"], f["tenants"][0])) == binding(source)
        for operation, finished in (
            ("rebuild", "rebuilt"),
            ("catch-up", "caught_up"),
            ("validation", "validated"),
        ):
            api.post(path + "/" + operation, {}, key=candidate["plan_id"])
            candidate["stages"][operation] = api.poll(path + "/" + operation, finished, deadline=60)
        proof = checked(f, candidate["generation"]["generation_id"])
        assert proof["converged"], proof
        api.post(path + "/activation", {}, key=candidate["plan_id"])
        activated = api.poll(path + "/activation", "active", deadline=60)
        selected = active(f["admin"], f["tenants"][0])
        assert selected["generation_id"] == activated["generation_id"]
        assert selected["compiled_semantic_digest"] == source["compiled_semantic_digest"]
        print(
            json.dumps(
                {
                    "same_profile_public_shadow_lifecycle": True,
                    "explicit_shadow_fresh_convergence": True,
                    "source_preserved_until_managed_activation": True,
                    "retained_dataset_qualification": False,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    before = dependency_inventory()
    main()
    after = dependency_inventory()
    assert before == after, {
        key: (before[key], after[key]) for key in before if before[key] != after[key]
    }
    print(json.dumps({"fixture_resources_restored": True}), flush=True)
