"""Search continuously during independent generation transitions."""

import os
import time
from concurrent.futures import ThreadPoolExecutor

from common import API, ROOT, load_state, ranks, save


def main():
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        if not (ROOT / "state.json").exists():
            time.sleep(0.5)
            continue
        state = load_state()
        if all("1" in c.get("generations", {}) for c in state["customers"]):
            break
        time.sleep(0.5)
    else:
        raise TimeoutError("Initial three generations not ready")
    initial = state["customers"]
    records = []

    def watch(index):
        customer = initial[index]
        api = API(customer)
        observations = []
        while time.monotonic() < deadline:
            value = api.search({"q": "آزمونرتبه", "size": 20})
            if (
                value["generation_id"]
                == customer["generations"]["1"]["construction"]["generation_id"]
            ):
                assert value == customer["generations"]["1"]["ranking"]
                version = 1
            else:
                path = "/v1/lexical-registries/pilot/activation-intents/activation-2/generation-plans/plan-2/generation"
                generation = api.get(path)
                assert generation["tenant_id"] == customer["tenant"]
                assert value["generation_id"] == generation["generation_id"]
                assert generation["state"] == "active"
                version = 2
            other = api.search({"q": "Sentinel", "facets": ["source"]})
            assert ranks(other) == ["PRD-0006"]
            assert other["facets"]["source"] == [{"value": customer["source"], "count": 1}]
            observations.append(
                {
                    "at_monotonic": time.monotonic(),
                    "version": version,
                    "generation_id": value["generation_id"],
                    "ranking": ranks(value),
                }
            )
            current = load_state()
            if current.get("journey_complete") or (
                index == 0
                and "2" in current["customers"][1].get("generations", {})
                and "2" in current["customers"][2].get("generations", {})
            ):
                break
            # The old harness saves B/C only after both activations; observe their
            # serving state directly to finish if the parent stops at an assertion.
            if all(c.get("generations", {}).get("2") for c in current["customers"]):
                break
            time.sleep(0.5)
        api.client.close()
        assert observations
        return {"tenant": customer["tenant"], "observations": observations}

    with ThreadPoolExecutor(3) as pool:
        records = list(pool.map(watch, range(3)))
    save(os.environ.get("PILOT_WATCH_OUTPUT", "transition-searches.json"), records)
    print(
        "Concurrent searches preserved sentinel and configuration ownership through generation transitions.",
        flush=True,
    )


if __name__ == "__main__":
    main()
