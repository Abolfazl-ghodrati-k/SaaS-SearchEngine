"""Bounded real HTTP load with per-response semantics and generator lateness."""

import argparse
import asyncio
import json
import math
import os
import random
import threading
import time
from collections import Counter

import httpx
from catalogs import PROFILES
from common import API, ROOT, load_state, save, token
from metrics import record

STAGES = {
    "baseline": (1, 1),
    "light": (1, 5),
    "moderate": (2, 10),
    "target": (3, 15),
    "elevated": (3, 30),
    "stress": (3, 50),
    "mixed": (3, 15),
    "noisy": (3, 30),
}
TARGETS = json.loads((ROOT / "targets.json").read_text())


def percentile(values, fraction):
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] if values else None


def semantic(customer, value, sentinel=False):
    identifiers = [item["item_id"] for item in value["items"]]
    assert len(identifiers) == len(set(identifiers)), "duplicate identifier"
    generation_ids = {
        v["construction"]["generation_id"]: v["ranking"]["compiled_semantic_digest"]
        for v in customer["generations"].values()
    }
    serving_version = str(customer.get("serving_version", 2))
    assert (
        value["generation_id"]
        == customer["generations"][serving_version]["construction"]["generation_id"]
    ), "incorrect serving generation"
    assert value["generation_id"] in generation_ids, "foreign generation"
    assert value["compiled_semantic_digest"] == generation_ids[value["generation_id"]], (
        "foreign configuration"
    )
    for item in value["items"]:
        assert customer["expected"].get(item["item_id"]) == item["title"], (
            "foreign/stale title or identity"
        )
    if sentinel:
        assert identifiers == ["PRD-0006"] and value["item_total"] == 1, "sentinel absent"
        assert value["facets"]["source"] == [{"value": customer["source"], "count": 1}], (
            "foreign source"
        )


def summary(name, samples, seconds, users, tenants, elapsed, **extra):
    successes = [s for s in samples if s["status"] == 200 and not s.get("violation")]
    latencies = [s["latency_ms"] for s in samples]
    violations = [s for s in samples if s.get("violation")]
    result = {
        "stage": name,
        "users": users,
        "tenants": tenants,
        "scheduled_seconds": seconds,
        "elapsed_seconds": elapsed,
        "requests": len(samples),
        "rps": len(samples) / elapsed,
        "success_fraction": len(successes) / len(samples) if samples else 0,
        "statuses": dict(Counter(str(s["status"]) for s in samples)),
        "correctness_violations": len(violations),
        "violations": violations,
        "p50_ms": percentile(latencies, 0.5),
        "p95_ms": percentile(latencies, 0.95),
        "p99_ms": percentile(latencies, 0.99),
        "max_ms": max(latencies, default=0),
        "per_tenant": {},
        **extra,
    }
    for tenant in set(s["tenant"] for s in samples):
        subset = [s for s in samples if s["tenant"] == tenant]
        result["per_tenant"][tenant] = {
            "requests": len(subset),
            "rps": len(subset) / elapsed,
            "p50_ms": percentile([s["latency_ms"] for s in subset], 0.5),
            "p95_ms": percentile([s["latency_ms"] for s in subset], 0.95),
            "p99_ms": percentile([s["latency_ms"] for s in subset], 0.99),
            "errors": sum(s["status"] != 200 or bool(s.get("violation")) for s in subset),
        }
        per_tenant = result["per_tenant"][tenant]
        per_tenant["passed"] = (
            1 - per_tenant["errors"] / len(subset) >= TARGETS["expected_success_fraction"]
            and per_tenant["p95_ms"] < TARGETS["search_p95_ms_strictly_below"]
            and per_tenant["p99_ms"] < TARGETS["search_p99_ms_strictly_below"]
        )
    result["passed"] = (
        bool(samples)
        and result["success_fraction"] >= TARGETS["expected_success_fraction"]
        and not violations
        and result["p95_ms"] < TARGETS["search_p95_ms_strictly_below"]
        and result["p99_ms"] < TARGETS["search_p99_ms_strictly_below"]
        and all(value["passed"] for value in result["per_tenant"].values())
    )
    save(name + "-summary.json", result)
    save(name + "-samples.json", samples)
    return result


async def stage(name, customers, seconds, operation=None, suffix=""):
    tenant_count, users = STAGES.get(name, (3, 128))
    samples = []
    stop = threading.Event()
    label = name + ("-" + operation if operation else "") + suffix
    # Keep failed capacity measurements even when the same workload is rerun.
    original = label
    attempt = 1
    while (ROOT / (label + "-summary.json")).exists():
        label = original + "-attempt-" + str(attempt)
        attempt += 1
    monitor = threading.Thread(target=record, args=(stop, label), daemon=True)
    monitor.start()
    sample_log = (ROOT / (label + "-samples.jsonl")).open("w")
    start = time.perf_counter()
    end = start + seconds
    tokens = {c["tenant"]: token(c) for c in customers}
    queries = {slug: names + ["M12", "آزمونرتبه", "هیچنتیجهنیست"] for slug, _, names, _ in PROFILES}
    semaphore = asyncio.Semaphore(128)
    page_streams = {}
    release_samples = []
    traversals = 0
    inflight = 0
    maximum_inflight = 0
    tenant_inflight = Counter()
    maximum_tenant_inflight = Counter()

    async def release(client, customer, cursor):
        began = time.perf_counter()
        try:
            response = await client.post(
                "/v1/search/cursors/release",
                json={"cursor": cursor},
                headers={"Authorization": "Bearer " + tokens[customer["tenant"]]},
            )
        except httpx.RequestError as exc:
            release_samples.append(
                {
                    "tenant": customer["tenant"],
                    "status": type(exc).__name__,
                    "latency_ms": (time.perf_counter() - began) * 1000,
                }
            )
            raise
        release_samples.append(
            {
                "tenant": customer["tenant"],
                "status": response.status_code,
                "latency_ms": (time.perf_counter() - began) * 1000,
            }
        )
        response.raise_for_status()
        if response.status_code != 204:
            raise RuntimeError("cursor release did not return 204")

    async def one(client, customer, sequence, scheduled=None):
        nonlocal traversals, inflight, maximum_inflight
        begin = time.perf_counter()
        sentinel = sequence % 10 == 0
        query = (
            {"q": "Sentinel", "facets": ["source"]}
            if sentinel
            else {"q": queries[customer["slug"]][sequence % 8], "size": 20}
        )
        if (
            not sentinel
            and operation != "pagination"
            and (operation == "filtered" or sequence % 7 == 0)
        ):
            query.update(currency="IRR", amount_scale=0)
            query["filters"] = [
                {"field": "stock", "operator": "equals", "value": "in_stock"},
                {"field": "price", "operator": "range", "value": {"gte": 5000000}},
            ]
            if operation == "filtered":
                query["q"] = "کالای"
        if operation == "facets":
            query["facets"] = ["source", "category", "identifier"]
        if operation == "sort":
            query["sort"] = {"field": "identifier", "direction": "asc"}
        if operation == "pagination":
            # Every page of a snapshot must retain the original query shape.
            # Do not inherit the ordinary workload's occasional source facet.
            query = {"q": "آزمونرتبه", "size": 1}
            sentinel = False
        stream = None
        stream_owned = False
        entered = False
        value = None
        if operation == "pagination":
            # Twelve bounded independent browser traversals per tenant; each arrival
            # measures exactly one search page, including any wait for its stream.
            stream = page_streams.setdefault(
                (customer["tenant"], (sequence // 3) % 12),
                {"lock": asyncio.Lock(), "cursor": None, "release": None, "seen": set()},
            )
        sample = {
            "tenant": customer["tenant"],
            "latency_ms": 0,
            "status": "unavailable",
            "sequence": sequence,
            "query": query,
        }
        if scheduled is not None:
            sample["start_lateness_ms"] = max(0, (begin - scheduled) * 1000)
        try:
            if stream is not None:
                await stream["lock"].acquire()
                stream_owned = True
                if stream["cursor"]:
                    query["cursor"] = stream["cursor"]
            async with semaphore:
                entered = True
                inflight += 1
                maximum_inflight = max(maximum_inflight, inflight)
                tenant_inflight[customer["tenant"]] += 1
                maximum_tenant_inflight[customer["tenant"]] = max(
                    maximum_tenant_inflight[customer["tenant"]], tenant_inflight[customer["tenant"]]
                )
                sample["generator_queue_wait_ms"] = (time.perf_counter() - begin) * 1000
                http_started = time.perf_counter()
                response = await client.post(
                    "/v1/search",
                    json=query,
                    headers={"Authorization": "Bearer " + tokens[customer["tenant"]]},
                )
                sample["search_http_ms"] = (time.perf_counter() - http_started) * 1000
                sample["status"] = response.status_code
                if response.status_code == 200:
                    value = response.json()
                    semantic(customer, value, sentinel)
                    sample["generation_id"] = value["generation_id"]
                    sample["item_total"] = value["item_total"]
                    sample["top_ids"] = [i["item_id"] for i in value["items"]]
                    if stream is not None:
                        assert stream["seen"].isdisjoint(sample["top_ids"]), "cursor duplicate"
                        stream["seen"].update(sample["top_ids"])
                        stream["cursor"] = value["next_cursor"]
                        stream["release"] = stream["release"] or value["next_cursor"]
                        if not value["next_cursor"]:
                            assert len(stream["seen"]) == value["item_total"] == 4, (
                                "incomplete traversal"
                            )
                            traversals += 1
                            completed_cursor = stream["release"]
                            # This traversal is complete even if the separate
                            # cleanup request fails. Its IDs must never carry
                            # into the next fresh snapshot's duplicate check.
                            stream.update(cursor=None, release=None, seen=set())
                            if completed_cursor:
                                await release(client, customer, completed_cursor)
                    elif value["next_cursor"]:
                        # An ordinary browser that reads just page one explicitly
                        # closes its snapshot through the public authenticated API.
                        await release(client, customer, value["next_cursor"])
                else:
                    try:
                        sample["error_response"] = response.json()
                        sample["error_code"] = (
                            response.json().get("error", {}).get("code", "unavailable")
                        )
                    except ValueError:
                        sample["error_code"] = "NON_JSON_ERROR"
                    if stream is not None and response.status_code in (400, 409):
                        # Preserve this failed operation, then start a fresh
                        # traversal on the next arrival after an invalid/stale
                        # cursor. Never count the failed page as a success.
                        stream.update(cursor=None, release=None, seen=set())
        except httpx.HTTPStatusError as exc:
            sample["status"] = "cursor_release_" + str(exc.response.status_code)
            sample["cleanup_error_status"] = exc.response.status_code
        except AssertionError as exc:
            sample["violation"] = str(exc)
            sample["offending_response"] = value
        except Exception as exc:
            sample["status"] = type(exc).__name__
        finally:
            if entered:
                inflight -= 1
                tenant_inflight[customer["tenant"]] -= 1
            if stream_owned:
                stream["lock"].release()
        sample["latency_ms"] = (time.perf_counter() - begin) * 1000
        samples.append(sample)
        sample_log.write(json.dumps(sample, ensure_ascii=False) + "\n")
        sample_log.flush()

    async def virtual_user(client, user):
        rng = random.Random(TARGETS["seed"] + user)
        sequence = user
        await asyncio.sleep(rng.random())
        while time.perf_counter() < end:
            index = (
                rng.choices(range(3), weights=(85, 10, 5))[0]
                if name == "noisy"
                else user % tenant_count
            )
            await one(client, customers[index], sequence)
            sequence += users
            await asyncio.sleep(TARGETS["think_seconds"])

    async def foreign_requests(client):
        sequence = 0
        statuses = Counter()
        violations = []
        while time.perf_counter() < end:
            customer, foreign = customers[sequence % 3], customers[(sequence + 1) % 3]
            try:
                response = await client.get(
                    "/v1/receipts/" + foreign["ingestion"]["receipts"][0],
                    headers={"Authorization": "Bearer " + tokens[customer["tenant"]]},
                )
                statuses[str(response.status_code)] += 1
                if 200 <= response.status_code < 300:
                    violations.append(
                        {
                            "sequence": sequence,
                            "status": response.status_code,
                            "violation": "unauthorized success during load",
                            "response": response.text,
                        }
                    )
                elif response.status_code not in (404, 429, 503):
                    violations.append(
                        {
                            "sequence": sequence,
                            "status": response.status_code,
                            "violation": "unexpected foreign access response",
                        }
                    )
            except httpx.RequestError as exc:
                # A failed probe proves no denial. Keep the failure, finish the
                # measurement and fail its qualification instead of losing it.
                statuses[type(exc).__name__] += 1
            sequence += 1
            await asyncio.sleep(1)
        return {
            "requests": sequence,
            "statuses": dict(statuses),
            "confirmed_denials": statuses["404"],
            "violations": violations,
            "passed": sequence > 0 and statuses["404"] == sequence and not violations,
        }

    async def mixed_write(client):
        # Vary an item outside ranking/sentinel queries; real canonical CAS and
        # real projected content changes under search load.
        api = API(customers[0])
        count = attempts = 0
        failures = []
        try:
            while time.perf_counter() < end:
                try:
                    canonical = await asyncio.to_thread(
                        api.get, "/v1/canonical/entities/item/PRD-NEW"
                    )
                    from journey import item_body

                    payload = {
                        **canonical["domains"][0]["payload"],
                        "title": f"افزوده {customers[0]['slug']} بار {count % 2}",
                    }
                    body = item_body(
                        customers[0],
                        {"item_id": "PRD-NEW", "payload": payload},
                        operation="replace",
                        state=canonical,
                        event=f"mixed-{label}-{attempts}",
                    )
                    response = await client.post(
                        "/v1/canonical/mutations",
                        json=body,
                        headers={"Authorization": "Bearer " + tokens[customers[0]["tenant"]]},
                    )
                    if response.status_code == 202:
                        customers[0]["expected"]["PRD-NEW"] = payload["title"]
                        count += 1
                    else:
                        failures.append(
                            {
                                "attempt": attempts,
                                "status": response.status_code,
                                "response": response.text,
                            }
                        )
                except Exception as exc:
                    failures.append(
                        {"attempt": attempts, "status": type(exc).__name__, "error": str(exc)}
                    )
                attempts += 1
                await asyncio.sleep(1)
        finally:
            api.client.close()
        return {"accepted": count, "attempts": attempts, "failures": failures}

    try:
        async with httpx.AsyncClient(
            base_url=os.environ["PILOT_BASE_URL"],
            timeout=15,
            trust_env=False,
            limits=httpx.Limits(max_connections=128, max_keepalive_connections=128),
        ) as client:
            foreign = asyncio.create_task(foreign_requests(client))
            writes = asyncio.create_task(mixed_write(client)) if name == "mixed" else None
            if name == "open-loop":
                jobs = []
                for sequence in range(50 * seconds):
                    scheduled = start + sequence / 50
                    await asyncio.sleep(max(0, scheduled - time.perf_counter()))
                    jobs.append(
                        asyncio.create_task(
                            one(client, customers[sequence % 3], sequence, scheduled)
                        )
                    )
                await asyncio.gather(*jobs)
            else:
                await asyncio.gather(*(virtual_user(client, user) for user in range(users)))
            denied = await foreign
            mutations = await writes if writes else {"accepted": 0, "attempts": 0, "failures": []}
            for (tenant, _), stream in page_streams.items():
                if stream["release"]:
                    try:
                        await release(
                            client,
                            next(c for c in customers if c["tenant"] == tenant),
                            stream["release"],
                        )
                    except (httpx.HTTPError, RuntimeError):
                        # Retain expired/unavailable shutdown cleanup, finalize
                        # the failed measurement, and run the remaining profiles.
                        pass
    finally:
        stop.set()
        await asyncio.to_thread(monitor.join, 10)
        sample_log.close()
    elapsed = time.perf_counter() - start
    result = summary(
        label,
        samples,
        seconds,
        users,
        tenant_count,
        elapsed,
        think_seconds=0 if name == "open-loop" else TARGETS["think_seconds"],
        denied_foreign_requests=denied,
        concurrent_mutations=mutations["accepted"],
        concurrent_mutation_attempts=mutations["attempts"],
        concurrent_mutation_failures=mutations["failures"],
        maximum_inflight_search_operations=maximum_inflight,
        maximum_inflight_per_tenant=dict(maximum_tenant_inflight),
        search_http_p50_ms=percentile(
            [s.get("search_http_ms", s["latency_ms"]) for s in samples], 0.5
        ),
        search_http_p95_ms=percentile(
            [s.get("search_http_ms", s["latency_ms"]) for s in samples], 0.95
        ),
        search_http_p99_ms=percentile(
            [s.get("search_http_ms", s["latency_ms"]) for s in samples], 0.99
        ),
        cursor_release_requests=len(release_samples),
        cursor_release_statuses=dict(Counter(str(s["status"]) for s in release_samples)),
        complete_cursor_traversals=traversals,
        latency_scope="one search page plus explicit release when finishing or abandoning a snapshot",
        seed=TARGETS["seed"],
        arrival_model="open-loop 50 requests/s"
        if name == "open-loop"
        else "closed-loop virtual users",
    )
    if name == "open-loop":
        result["offered_rps"] = 50
        result["p95_start_lateness_ms"] = percentile(
            [s["start_lateness_ms"] for s in samples], 0.95
        )
        result["passed"] = (
            result["passed"] and result["rps"] >= 47.5 and result["success_fraction"] == 1
        )
        save(label + "-summary.json", result)
    result["passed"] = (
        result["passed"]
        and denied["passed"]
        and not mutations["failures"]
        and all(sample["status"] == 204 for sample in release_samples)
    )
    result["correctness_violations"] += len(denied["violations"])
    result["violations"].extend(denied["violations"])
    save(label + "-summary.json", result)
    save(label + "-cursor-releases.json", release_samples)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=["all", "open-loop", *STAGES], default="all")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--suffix", default="")
    parser.add_argument(
        "--operation", choices=("lexical", "filtered", "facets", "sort", "pagination")
    )
    args = parser.parse_args()
    if not 10 <= args.seconds <= 1800:
        parser.error("bounded stage duration must be 10..1800 seconds")
    state = load_state()
    assert state.get("correctness_complete")
    assert state.get("offer_freshness_verified"), (
        "Verify real commercial/stock filter membership first"
    )
    stages = [*STAGES, "open-loop"] if args.stage == "all" else [args.stage]
    completed = []
    for name in stages:
        operations = (
            (
                [args.operation]
                if args.operation
                else ["lexical", "filtered", "facets", "sort", "pagination"]
            )
            if name == "open-loop"
            else [None]
        )
        for operation in operations:
            completed.append(
                asyncio.run(stage(name, state["customers"], args.seconds, operation, args.suffix))
            )
            save("state.json", state)
            time.sleep(TARGETS["cooldown_seconds"])
    if any(result["correctness_violations"] for result in completed):
        raise SystemExit(1)
    if any(not result["passed"] for result in completed):
        # All requested profiles execute; failed acceptance is machine-visible.
        raise SystemExit(2)


if __name__ == "__main__":
    main()
