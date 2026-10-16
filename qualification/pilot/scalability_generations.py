"""Resumable public weight-change/rebuild/rollback qualification at each large stage."""

import argparse
import json
import time
from uuid import NAMESPACE_URL, uuid5

from common import API, ROOT, load_state, ranks, save
from journey import generation
from scalability_queries import canonical_oracle


def observe(customer):
    api = API(customer)
    try:
        ranking = api.search({"q": "آزمونرتبه", "size": 20})
        sentinel = api.search({"q": "Sentinel", "facets": ["source"]})
        assert ranks(sentinel) == ["PRD-0006"], sentinel
        assert len(ranking["items"]) == 4, ranking
        return {"ranking": ranking, "sentinel": sentinel}
    finally:
        api.client.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=(5000, 50000), required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    output = f"s{args.count}-generations-{args.label}.json"
    path = ROOT / output
    if path.exists():
        assert args.resume, "Choose a fresh label or explicitly resume the retained run"
        report = json.loads(path.read_text())
    else:
        report = {"catalog_count": args.count, "label": args.label, "tenants": {}}
    state = load_state()
    for customer in state["customers"]:
        tenant = customer["tenant"]
        result = report["tenants"].setdefault(tenant, {"attempts": []})
        if result.get("complete"):
            continue
        assert len(canonical_oracle(customer)) == args.count
        if "new_version" not in result:
            old_version = customer.get("serving_version", 2)
            weights = customer["generations"][str(old_version)]["weights"]
            result.update(
                old_version=old_version,
                new_version=max(map(int, customer["generations"])) + 1,
                weights=[weights[1], weights[2], weights[0]],
                before=observe(customer),
                other_tenants_before={
                    c["tenant"]: observe(c) for c in state["customers"] if c["tenant"] != tenant
                },
            )
            save(output, report)
        attempt = {"started_monotonic": time.perf_counter()}
        result["attempts"].append(attempt)
        api = API(customer)
        try:
            if "construction" not in result:
                constructed = generation(
                    customer,
                    result["new_version"],
                    tuple(result["weights"]),
                    baseline_version=result["old_version"],
                    deadline=21600,
                )
                customer["serving_version"] = result["new_version"]
                result["construction"] = constructed
                save("state.json", state)
                save(output, report)
            if not result.get("rollback_requested"):
                current = observe(customer)
                assert (
                    current["ranking"]["generation_id"]
                    == result["construction"]["construction"]["generation_id"]
                )
                assert ranks(current["ranking"]) != ranks(result["before"]["ranking"]), current
                result.update(ranking_moved=True, rollback_requested=True)
                save(output, report)
            old_generation = customer["generations"][str(result["old_version"])]["construction"][
                "generation_id"
            ]
            rollback_id = str(
                uuid5(NAMESPACE_URL, f"{tenant}/{args.count}/{args.label}/{result['new_version']}")
            )
            began = time.perf_counter()
            requested = api.post(
                "/v1/generation-rollbacks",
                {"rollback_id": rollback_id, "target_generation_id": old_generation},
            )
            rolled_back = api.poll(
                "/v1/generation-rollbacks/" + requested["rollback_id"],
                "rolled_back",
                deadline=21600,
            )
            result["rollback"] = {
                "seconds": time.perf_counter() - began,
                "result": rolled_back,
            }
            customer["serving_version"] = result["old_version"]
            save("state.json", state)
            restored = observe(customer)
            assert restored == result["before"], restored
            for other in state["customers"]:
                if other["tenant"] != tenant:
                    assert observe(other) == result["other_tenants_before"][other["tenant"]]
            assert len(canonical_oracle(customer)) == args.count
            result.update(complete=True, restored=restored, other_tenants_unchanged=True)
            attempt["success"] = True
        except Exception as exc:
            # Retain failed attempts and durable operation identities. Independent
            # tenants can still proceed; --resume reuses the exact construction.
            attempt.update(success=False, error=type(exc).__name__, detail=str(exc)[:2000])
        finally:
            attempt["elapsed_seconds"] = time.perf_counter() - attempt["started_monotonic"]
            api.client.close()
            save("state.json", state)
            save(output, report)
        print(
            {"tenant": tenant, "complete": result.get("complete", False), "attempt": attempt},
            flush=True,
        )
    if not all(r.get("complete") for r in report["tenants"].values()):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
