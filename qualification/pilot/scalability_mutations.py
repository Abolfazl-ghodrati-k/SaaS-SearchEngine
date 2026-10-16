"""Stage-owned public mutation/CAS probes, restoring the active catalog size."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor

from common import API, ROOT, load_state, save
from correctness import isolation, rls
from journey import item_body
from scalability_queries import canonical_oracle


def check_catalog(customer, count, *, allow_probe=False):
    rows = canonical_oracle(customer)
    actual = {r["item_id"]: r["title"] for r in rows}
    expected = customer["expected"]
    assert len(expected) == count
    assert all(actual.get(key) == value for key, value in expected.items())
    extra = set(actual) - set(expected)
    assert not extra or (
        allow_probe
        and extra == {f"QUAL-S{count}"}
        and (ROOT / f"s{count}-probe-{customer['slug']}.json").exists()
    ), extra
    return rows


def probe(customer, count):
    name = f"s{count}-probe-{customer['slug']}.json"
    path = ROOT / name
    state = json.loads(path.read_text()) if path.exists() else {}
    identifier = f"QUAL-S{count}"
    query = {
        "q": f"QualProbeS{count}",
        "size": 50,
        "filters": [{"field": "identifier", "operator": "equals", "value": identifier}],
    }
    api = API(customer)

    def frozen(key, make):
        if key not in state:
            state[key] = make()
            save(name, state)
        return state[key]

    def wait(title):
        began = time.monotonic()
        observations = []
        try:
            while time.monotonic() - began < 120:
                # The dedicated probe intentionally is not part of the original
                # catalog oracle. Check its exact owned identity here rather
                # than API.search's unchanged original-catalog assertion.
                response = api.request("POST", "/v1/search", query, statuses=(200,))
                assert all(item["item_id"] == identifier for item in response["items"])
                generation = customer["generations"][str(customer.get("serving_version", 2))]
                assert response["generation_id"] == generation["construction"]["generation_id"]
                assert (
                    response["compiled_semantic_digest"]
                    == generation["ranking"]["compiled_semantic_digest"]
                )
                observations.append({"seconds": time.monotonic() - began, "response": response})
                expected = [] if title is None else [{"item_id": identifier, "title": title}]
                if response["items"] == expected and response["item_total"] == len(expected):
                    assert response["total_relation"] == "exact"
                    assert response["next_cursor"] is None
                    return {"seconds": time.monotonic() - began, "observations": observations}
                time.sleep(0.5)
            raise TimeoutError("Probe did not reach its exact canonical search state within120s")
        finally:
            save(name + ".last-wait.json", observations)

    try:
        if state.get("complete"):
            check_catalog(customer, count)
            return state
        create = frozen(
            "create_body",
            lambda: item_body(
                customer,
                {
                    "item_id": identifier,
                    "payload": {"title": f"QualProbeS{count} {customer['slug']}"},
                },
                event=f"qualification-s{count}-create",
            ),
        )
        accepted = frozen("created", lambda: api.post("/v1/canonical/mutations", create))
        duplicate = api.post("/v1/canonical/mutations", create)
        assert duplicate["duplicate"] and duplicate["receipt_id"] == accepted["receipt_id"]
        frozen(
            "published",
            lambda: api.post(
                "/v1/publications",
                {
                    "schema_version": "1.0",
                    "publication_id": f"qualification-s{count}-publish",
                    "authority_generation": 1,
                    "scope_epoch": 1,
                    "scope": {"scope_id": "items", "item_ids": [identifier]},
                },
            ),
        )
        frozen("created_search", lambda: wait(create["payload"]["title"]))
        before = frozen("before_race", lambda: api.get(f"/v1/canonical/entities/item/{identifier}"))

        def compete(index):
            writer = API(customer)
            try:
                body = item_body(
                    customer,
                    {
                        "item_id": identifier,
                        "payload": {"title": f"QualProbeS{count} {customer['slug']} race{index}"},
                    },
                    operation="replace",
                    state=before,
                    event=f"qualification-s{count}-race-{index}",
                )
                return writer.request(
                    "POST", "/v1/canonical/mutations", body, statuses=(200, 202, 409)
                )
            finally:
                writer.client.close()

        def race():
            with ThreadPoolExecutor(2) as pool:
                return list(pool.map(compete, (0, 1)))

        results = frozen("race", race)
        assert sum(r.get("status") == "accepted" for r in results) == 1, results
        final = frozen("after_race", lambda: api.get(f"/v1/canonical/entities/item/{identifier}"))
        assert final["head_revision"] == before["head_revision"] + 1
        frozen("race_search", lambda: wait(final["domains"][0]["payload"]["title"]))
        stale = item_body(
            customer,
            {"item_id": identifier, "payload": create["payload"]},
            operation="replace",
            state=before,
            event=f"qualification-s{count}-stale",
        )
        frozen(
            "stale_rejected",
            lambda: api.request("POST", "/v1/canonical/mutations", stale, statuses=(409,)),
        )
        delete = frozen(
            "delete_body",
            lambda: item_body(
                customer,
                {"item_id": identifier},
                operation="delete",
                state=final,
                event=f"qualification-s{count}-delete",
            ),
        )
        deleted = frozen("deleted", lambda: api.post("/v1/canonical/mutations", delete))
        replay = api.post("/v1/canonical/mutations", delete)
        assert replay["duplicate"] and replay["receipt_id"] == deleted["receipt_id"]
        assert api.get(f"/v1/canonical/entities/item/{identifier}")["lifecycle"] == "tombstoned"
        frozen("deleted_search", lambda: wait(None))
        check_catalog(customer, count)
        state["complete"] = True
        save(name, state)
        return state
    finally:
        api.client.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, choices=(5000, 50000), required=True)
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    output = f"s{args.count}-correctness-{args.label}.json"
    assert not (ROOT / output).exists()
    state = load_state()
    report = {"count": args.count, "probes": [], "complete": False}
    for customer in state["customers"]:
        check_catalog(customer, args.count, allow_probe=True)
        try:
            value = {"tenant": customer["tenant"], "result": probe(customer, args.count)}
        except Exception as exc:
            value = {
                "tenant": customer["tenant"],
                "failure": type(exc).__name__,
                "detail": str(exc)[:2000],
            }
        report["probes"].append(value)
        save(output, report)
        print({k: v for k, v in value.items() if k != "result"}, flush=True)
    try:
        report["isolation"] = isolation(state)
        report["rls"] = rls(state["customers"])
        report["complete"] = all("failure" not in value for value in report["probes"])
    except Exception as exc:
        report["security_failure"] = {"type": type(exc).__name__, "detail": str(exc)[:2000]}
    finally:
        save(output, report)
    if not report["complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
