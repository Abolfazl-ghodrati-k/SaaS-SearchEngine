"""Additional real generation publication while another tenant mutates."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

from common import API, load_state, ranks, save
from correctness import rollback, wait_search
from journey import generation, item_body


def main():
    state = load_state()
    assert state["correctness_complete"]
    if state.get("concurrent_transition_complete"):
        return
    a, b, c = state["customers"]
    begin_writes = threading.Event()
    stop = threading.Event()
    stop_writes = threading.Event()
    writes = []
    searches = []
    a_searches = []

    def write_b():
        api = API(b)
        begin_writes.wait(timeout=1200)
        while not stop_writes.is_set():
            original = api.get("/v1/canonical/entities/item/PRD-0010")
            payload = {
                **original["domains"][0]["payload"],
                "title": f"همزمان {b['slug']} {len(writes) % 2}",
            }
            body = item_body(
                b,
                {"item_id": "PRD-0010", "payload": payload},
                operation="replace",
                state=original,
                event="during-activation-" + str(uuid4()),
            )
            accepted = api.post("/v1/canonical/mutations", body)
            b["expected"]["PRD-0010"] = payload["title"]
            writes.append({"at": datetime.now(timezone.utc).isoformat(), "response": accepted})
            stop_writes.wait(0.25)
        api.client.close()

    def search_c():
        api = API(c)
        while not stop.is_set():
            value = api.search({"q": "Sentinel", "facets": ["source"]})
            assert ranks(value) == ["PRD-0006"]
            assert value["generation_id"] == c["generations"]["2"]["construction"]["generation_id"]
            searches.append(value)
            stop.wait(1)
        api.client.close()

    def search_a():
        api = API(a)
        while not stop.is_set():
            value = api.search({"q": "آزمونرتبه", "size": 20})
            if value["generation_id"] == a["generations"]["1"]["construction"]["generation_id"]:
                assert ranks(value) == ranks(a["generations"]["1"]["ranking"])
            else:
                current = api.get(
                    "/v1/lexical-registries/pilot/activation-intents/activation-3/generation-plans/plan-3/generation"
                )
                assert current["tenant_id"] == a["tenant"]
                assert current["generation_id"] == value["generation_id"]
                assert current["state"] in ("active", "retained")
            a_searches.append({"at": datetime.now(timezone.utc).isoformat(), "response": value})
            stop.wait(1)
        api.client.close()

    with ThreadPoolExecutor(3) as pool:
        writer = pool.submit(write_b)
        reader = pool.submit(search_c)
        a_reader = pool.submit(search_a)
        try:
            result = generation(a, 3, (5, 5, 2), activation_hook=begin_writes.set)
            a["serving_version"] = 3
            stop_writes.set()
            writer.result()
            assert writes and searches and a_searches
            api = API(b)
            wait_search(
                api,
                {"q": "PRD-0010"},
                lambda value: (
                    len(value["items"]) == 1
                    and value["items"][0]["title"] == b["expected"]["PRD-0010"]
                ),
            )
            api.client.close()
            activation = result["stages"]["activation"]
            restored = rollback(state["customers"], key="concurrent")
        finally:
            stop_writes.set()
            stop.set()
            begin_writes.set()
            writer.result()
            reader.result()
            a_reader.result()
            save("state.json", state)
    state["concurrent_transition_complete"] = True
    save("state.json", state)
    save(
        "concurrent-transition.json",
        {
            "a_activation": activation,
            "b_mutations": writes,
            "c_searches": searches,
            "a_searches_during_rebuild_activation_rollback": a_searches,
            "rollback": restored,
            "measured_at_monotonic": time.monotonic(),
        },
    )
    print(
        "A activated a new generation while B committed catalog mutations and C searched; A rolled back independently.",
        flush=True,
    )


if __name__ == "__main__":
    main()
