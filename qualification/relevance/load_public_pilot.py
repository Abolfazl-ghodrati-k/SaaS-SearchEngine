"""Run a bounded open-loop paid V2 pilot only against an owned loopback deployment."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import jwt

from qualification.relevance import pg_observe
from qualification.relevance.run_public_pilot import _filters, _scenarios, request_body
from scripts.run_diagnostic_load import distribution, safe_server_id
from search_platform.accounts.pricing import quote
from search_platform.configuration.settings import Settings

SEARCH = "/v2/search"
RELEASE = "/v2/search/contexts/release"
MAX_IDLE_CONNECTIONS = 48
MIX = ("ordinary", "strict", "phrase", "prefix", "fuzzy", "spelling", "protected")
TARGET_QPS = 50
MIN_DELIVERED_FRACTION = 0.99
MAX_FAILURE_FRACTION = 0.001
P95_LIMIT_MS = 400
P99_LIMIT_MS = 800
REQUIRED_WINDOWS = 2
MEASURE_SECONDS = 60
CONTRACT_FAILURES = {
    "billing_replay_or_duplicate",
    "billing_price_mismatch",
    "fixture_response_mismatch",
    "invalid_response",
}


@dataclass(frozen=True)
class Probe:
    kind: str
    body: dict
    exact_item: str | None = None
    expect_empty: bool = False

    @property
    def price(self) -> int:
        return quote(
            self.body["q"],
            self.body["size"],
            len(self.body.get("filters", [])),
            len(self.body["facet_groups"]),
        )["total_rial"]


def scenarios(products: dict, size: int) -> dict[str, list[Probe]]:
    values = {key: [] for key in MIX}
    for _, scene in _scenarios():
        if scene.protected:
            values["protected"].append(
                Probe(
                    "protected",
                    request_body(scene.query, _filters(scene, products), scene.mode, size=size),
                    scene.protected if scene.must_not_be_empty else None,
                    not scene.must_not_be_empty,
                )
            )
        else:
            for label, mode in (
                ("ordinary", "any_words"),
                ("strict", "all_words"),
                ("phrase", "phrase"),
            ):
                body = request_body(scene.query, {}, mode, size=size)
                if label in ("ordinary", "strict") and len(values[label]) % 4 == 0:
                    body["facet_groups"] = [{"id": "brand", "limit": 5}]
                values[label].append(Probe(label, body))
    for label, mode, queries in (
        ("prefix", "last_prefix", ("دفترچه یادداش", "شامپو لورآ", "اسپیکر مانیتو", "کوله پشتی")),
        ("fuzzy", "fuzzy", ("تبلط اپل", "شامبو بدن", "اسپیکز مانیتور", "دفترجه یادداشت")),
        ("spelling", "any_words", ("شامبو", "اسپیکز", "دفترجه", "ژغپطکژص", "اسپیکر", "شامپو")),
    ):
        for query in queries:
            body = request_body(query, {}, mode, size=size)
            if label == "spelling":
                body["suggest_corrections"] = True
            values[label].append(Probe(label, body))
    return values


def local_origin(value: str, *, https: bool = False) -> str:
    url = urlsplit(value)
    protocols = ("http", "https") if https else ("http",)
    if (
        url.scheme not in protocols
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.username
        or url.password
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("provider origin must be a credential-free explicit loopback port")
    return value.rstrip("/")


def measured_seconds(args: argparse.Namespace, rate: int) -> int:
    if rate < TARGET_QPS and args.ramp_seconds is not None:
        return int(args.ramp_seconds)
    return int(args.seconds)


def time_budget(args: argparse.Namespace) -> int:
    return math.ceil(
        sum(
            (args.warmup if needs_warmup(args, index) else 0)
            + measured_seconds(args, rate)
            + args.timeout * 2
            for index, rate in enumerate(args.rates)
        )
    )


def needs_warmup(args: argparse.Namespace, index: int) -> bool:
    return not args.shared_warmup or index == 0 or args.rates[index] != args.rates[index - 1]


def private_credential(path: Path) -> dict:
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("customer credential must be a mode-0600 local file")
    data = json.loads(path.read_bytes())
    if data.get("credential_kind") != "customer":
        raise ValueError("a disposable prepaid customer credential is required")
    return data


async def authenticate(client: httpx.AsyncClient, private: dict, seconds: int) -> str:
    token = private["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})
    if float(claims.get("exp", 0)) - time.time() > seconds + 30:
        return token
    # Keep Step 8's working refresh credentials untouched. Obtain a new access
    # token through the existing local mock account login route instead.
    result = await client.post(
        "/v1/auth/login", json={key: private[key] for key in ("email", "password")}
    )
    if result.status_code != 200:
        raise ValueError("isolated customer login failed")
    payload = result.json()
    if payload["account"]["tenant_id"] != private["tenant_id"]:
        raise ValueError("customer login changed tenant")
    return payload["access_token"]


async def owner_wallet(client: httpx.AsyncClient, private: dict, token: str) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    scope = await client.get("/v1/canonical/owned-item-scope", headers=headers)
    if scope.status_code != 200:
        raise ValueError("disposable fixture scope unavailable")
    authority = scope.json()
    if (
        authority.get("tenant_id") != private["tenant_id"]
        or authority.get("source_id") != private["source_id"]
    ):
        raise ValueError("loopback origin fixtures do not match the private credential")
    response = await client.get("/v1/wallet", headers=headers)
    if response.status_code != 200:
        raise ValueError("disposable customer wallet unavailable")
    return {key: int(response.json()[key]) for key in ("balance_rial", "reserved_rial")}


def cpu_pids(pids: list[int]) -> dict[int, tuple[int, float]]:
    result = {}
    for pid in pids:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        result[pid] = (
            int(fields[19]),
            (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
        )
    return result


async def engine_counters(engine: httpx.AsyncClient, pids: list[int]) -> dict:
    metrics = (
        "nodes.*.process.cpu.total_in_millis,nodes.*.indices.search.query_total,"
        "nodes.*.indices.search.query_time_in_millis,nodes.*.indices.search.fetch_total,"
        "nodes.*.indices.search.fetch_time_in_millis,nodes.*.indices.search.open_contexts,"
        "nodes.*.thread_pool.search.rejected,nodes.*.thread_pool.search.queue"
    )
    result = await engine.get(
        "/_nodes/stats/process,indices,thread_pool", params={"filter_path": metrics}
    )
    if result.status_code != 200:
        raise ValueError("isolated engine resource metrics unavailable")
    nodes = result.json()["nodes"]
    if len(nodes) != 1:
        raise ValueError("benchmark expects one owned OpenSearch node")
    node_identity, node = next(iter(nodes.items()))
    search = node["indices"]["search"]
    return {
        "timestamp_monotonic": time.perf_counter(),
        "node_identity": node_identity,
        "engine_cpu_ms": node["process"]["cpu"]["total_in_millis"],
        **{
            key: search[key]
            for key in (
                "query_total",
                "query_time_in_millis",
                "fetch_total",
                "fetch_time_in_millis",
                "open_contexts",
            )
        },
        "search_rejected": node["thread_pool"]["search"]["rejected"],
        "search_queue": node["thread_pool"]["search"]["queue"],
        "api_pids": cpu_pids(pids),
    }


def counter_delta(before: dict, after: dict) -> dict:
    if before["node_identity"] != after["node_identity"]:
        raise ValueError("OpenSearch node changed during the window")
    counts = {
        key: after[key] - before[key]
        for key in (
            "engine_cpu_ms",
            "query_total",
            "query_time_in_millis",
            "fetch_total",
            "fetch_time_in_millis",
            "search_rejected",
        )
    }
    if min(counts.values()) < 0:
        raise ValueError("OpenSearch counters reset during the window")
    elapsed = after["timestamp_monotonic"] - before["timestamp_monotonic"]
    first, last = before["api_pids"], after["api_pids"]
    if any(first[p][0] != last[p][0] or last[p][1] < first[p][1] for p in first):
        raise ValueError("API process identity changed during the window")
    api_cpu = sum(last[p][1] - first[p][1] for p in first) if first else None
    return counts | {
        "sample_seconds": elapsed,
        "engine_mean_cpu_cores": counts["engine_cpu_ms"] / (1000 * elapsed),
        "engine_open_contexts_before": before["open_contexts"],
        "engine_open_contexts_after": after["open_contexts"],
        "engine_search_queue_after": after["search_queue"],
        "api_cpu_seconds": api_cpu,
        "api_mean_cpu_cores": api_cpu / elapsed if api_cpu is not None else None,
        "observed_api_processes": len(first),
    }


async def sample_resources(
    engine: httpx.AsyncClient, args: argparse.Namespace
) -> tuple[dict, dict | None, dict | None]:
    async def postgres():
        if args.postgres_container:
            return await asyncio.to_thread(
                pg_observe.sample, args.postgres_container, args.postgres_owner
            )
        if args.postgres_pid:
            return await asyncio.to_thread(pg_observe.native_sample, args.postgres_pid)
        return None

    async def api_cpu():
        if args.api_container:
            return await asyncio.to_thread(
                pg_observe.container_cpu, args.api_container, args.postgres_owner
            )
        return None

    return tuple(await asyncio.gather(engine_counters(engine, args.api_pid), postgres(), api_cpu()))


async def execute(
    client: httpx.AsyncClient,
    token: str,
    probe: Probe,
    scheduled: float,
    generation: str,
    operations: set[UUID],
    window_start: float,
    slot: int,
    wallet_slot: int,
) -> dict:
    start = time.perf_counter()
    rid = uuid4().hex
    headers = {"Authorization": f"Bearer {token}"}
    record = {
        "kind": probe.kind,
        "slot": slot,
        "wallet_slot": wallet_slot,
        "request_id": rid,
        "status": None,
        "error": None,
        "scheduled_offset_ms": (scheduled - window_start) * 1000,
        "brand_facet_requested": bool(probe.body["facet_groups"]),
        "start_lateness_ms": (start - scheduled) * 1000,
        "charged_rial": 0,
        "released": None,
    }
    context = None
    try:
        response = await client.post(
            SEARCH,
            json=probe.body,
            headers=headers
            | {
                "Idempotency-Key": str(uuid4()),
                "X-Request-ID": rid,
            },
        )
        record.update(status=response.status_code, server_request_id=safe_server_id(response))
        record["http_ms"] = (time.perf_counter() - start) * 1000
        if response.status_code != 200:
            try:
                code = response.json()["error"]["code"]
            except (KeyError, TypeError, ValueError):
                code = None
            record["error"] = "http_error"
            record["code"] = (
                code if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code) else None
            )
            return record
        payload = response.json()
        context = (payload.get("context") or {}).get("token")
        amount = int(response.headers["x-search-cost-rial"])
        operation = UUID(response.headers["x-billing-operation-id"])
        record["charged_rial"] = amount
        if operation in operations or response.headers["x-idempotent-replay"] != "false":
            record["error"] = "billing_replay_or_duplicate"
        operations.add(operation)
        if amount != probe.price:
            record["error"] = "billing_price_mismatch"
        total = payload["item_total"]
        explanation = payload["search_explanation"]
        if (
            payload["generation_id"] != generation
            or explanation["version"] != "1.0"
            or explanation["text_mode"] != probe.body["text_mode"]
            or explanation["protected_identifiers"] != (probe.kind == "protected")
            or explanation["outcome"] != ("matches" if total else "empty")
            or (explanation["correction_reason"] != "not_requested") != (probe.kind == "spelling")
            or (
                probe.body["facet_groups"]
                and not any(facet["id"] == "brand" for facet in payload["facets"])
            )
            or (probe.expect_empty and total != 0)
            or (
                probe.exact_item
                and (total != 1 or [x["item_id"] for x in payload["items"]] != [probe.exact_item])
            )
        ):
            record["error"] = "fixture_response_mismatch"
        record["item_total"] = total
        record["correction_reason"] = explanation["correction_reason"]
    except httpx.TimeoutException:
        record["error"] = "http_timeout"
    except httpx.HTTPError:
        record["error"] = "http_transport"
    except (ValueError, KeyError, AttributeError, TypeError):
        record["error"] = "invalid_response"
    finally:
        record.setdefault("http_ms", (time.perf_counter() - start) * 1000)
        record["arrival_to_response_ms"] = record["http_ms"] + record["start_lateness_ms"]
        record["response_offset_ms"] = (
            record["scheduled_offset_ms"] + record["arrival_to_response_ms"]
        )
        if context:
            try:
                response = await client.post(RELEASE, json={"context": context}, headers=headers)
                record["released"] = response.status_code == 204
            except httpx.HTTPError:
                record["released"] = False
    return record


async def window(
    client: httpx.AsyncClient,
    targets: list[tuple[str, str]],
    workload: dict,
    operations: set[UUID],
    qps: int,
    seconds: int,
    offset: int,
) -> tuple[dict, list[dict]]:
    tasks = []
    planned = qps * seconds
    anchor = time.perf_counter() + 0.10
    pending = 0
    peak_pending = 0

    async def run_journey(
        token: str, generation: str, probe: Probe, scheduled: float, slot: int, wallet_slot: int
    ) -> dict:
        nonlocal pending
        try:
            return await execute(
                client, token, probe, scheduled, generation, operations, anchor, slot, wallet_slot
            )
        finally:
            pending -= 1

    for slot in range(planned):
        scheduled = anchor + slot / qps
        await asyncio.sleep(max(0, scheduled - time.perf_counter()))
        position = slot + offset
        wallet_slot = position % len(targets)
        token, generation = targets[wallet_slot]
        kind = MIX[position % len(MIX)]
        choices = workload[kind]
        probe = choices[(position // len(MIX)) % len(choices)]
        pending += 1
        peak_pending = max(peak_pending, pending)
        tasks.append(
            asyncio.create_task(run_journey(token, generation, probe, scheduled, slot, wallet_slot))
        )
    records = await asyncio.gather(*tasks)
    elapsed = time.perf_counter() - anchor
    by_kind = {k: summarize([row for row in records if row["kind"] == k], seconds) for k in MIX}
    return summarize(records, seconds) | {
        "scheduled_qps": qps,
        "scheduled_seconds": seconds,
        "planned": planned,
        "offered": len(records),
        "peak_pending_journeys": peak_pending,
        "elapsed_including_drain_seconds": elapsed,
        "stop_reason": None,
        "classes": by_kind,
    }, records


def summarize(records: list[dict], seconds: float) -> dict:
    errors = Counter(row["error"] for row in records if row["error"])
    statuses = Counter(str(row["status"]) for row in records)
    successes = sum(not row["error"] for row in records)
    within_window = sum(
        not row["error"] and row["response_offset_ms"] <= seconds * 1000 for row in records
    )
    return {
        "successes": successes,
        "errors": dict(errors),
        "statuses": dict(statuses),
        "error_rate": (len(records) - successes) / len(records) if records else None,
        "successes_per_scheduled_second": successes / seconds,
        "successes_within_window": within_window,
        "delivered_qps_within_window": within_window / seconds,
        "correctness_or_billing_violations": sum(errors[key] for key in CONTRACT_FAILURES),
        "brand_facet_searches": sum(bool(row.get("brand_facet_requested")) for row in records),
        "http": distribution([row["http_ms"] for row in records if "http_ms" in row]),
        "arrival_to_response": distribution(
            [row["arrival_to_response_ms"] for row in records if "arrival_to_response_ms" in row]
        ),
        "start_lateness": distribution(
            [row["start_lateness_ms"] for row in records if "start_lateness_ms" in row]
        ),
        "charges_rial": sum(row["charged_rial"] for row in records),
        "contexts_released": sum(row["released"] is True for row in records),
        "context_release_failures": sum(row["released"] is False for row in records),
        "correction_reasons": dict(
            Counter(row["correction_reason"] for row in records if "correction_reason" in row)
        ),
    }


async def main(args: argparse.Namespace) -> dict:
    credentials = [private_credential(path / "customer.json") for path in args.pilot]
    samples_by_wallet = [(path / "sample.json").read_bytes() for path in args.pilot]
    snapshots = [json.loads((path / "snapshot.json").read_bytes()) for path in args.pilot]
    sample = samples_by_wallet[0]
    products = {product["item_id"]: product for product in json.loads(sample)}
    if (
        len(products) < 100
        or any(value != sample for value in samples_by_wallet)
        or any(
            snapshot[key] != private[key]
            for snapshot, private in zip(snapshots, credentials, strict=True)
            for key in ("tenant_id", "source_id")
        )
        or len({private["tenant_id"] for private in credentials}) != len(credentials)
        or len({snapshot["generation_id"] for snapshot in snapshots}) != len(snapshots)
    ):
        raise ValueError("expected the same frozen Step 8 catalog on distinct disposable tenants")
    workload = scenarios(products, args.size)
    workload_hash = sha256(
        json.dumps(
            {kind: [probe.body for probe in workload[kind]] for kind in MIX},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    operations: set[UUID] = set()
    charges: Counter[int] = Counter()
    stage_results = []
    settings = Settings()
    search_origin = local_origin(args.api)
    engine_origin = local_origin(settings.opensearch_url, https=True)
    password = (
        settings.opensearch_password.get_secret_value() if settings.opensearch_password else ""
    )
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=MAX_IDLE_CONNECTIONS)
    async with (
        httpx.AsyncClient(
            base_url=search_origin, trust_env=False, timeout=args.timeout, limits=limits
        ) as client,
        httpx.AsyncClient(
            base_url=engine_origin,
            trust_env=False,
            timeout=5,
            verify=settings.opensearch_verify_certs,
            auth=(settings.opensearch_username, password),
        ) as engine,
    ):
        tokens = [await authenticate(client, private, time_budget(args)) for private in credentials]
        targets = [
            (token, snapshot["generation_id"])
            for token, snapshot in zip(tokens, snapshots, strict=True)
        ]
        before = [
            await owner_wallet(client, private, token)
            for private, token in zip(credentials, tokens, strict=True)
        ]
        offset = 0
        for index, qps in enumerate(args.rates):
            duration = measured_seconds(args, qps)
            start_at = datetime.now(timezone.utc).isoformat()
            stage = {"started_at_utc": start_at}
            if needs_warmup(args, index):
                warm, samples = await window(
                    client, targets, workload, operations, qps, args.warmup, offset
                )
                stage["warmup"] = warm
                for row in samples:
                    charges[row["wallet_slot"]] += row["charged_rial"]
                write_samples(args.output, index, qps, "warmup", samples)
                offset += qps * args.warmup
            else:
                stage["shared_warmup_from_stage"] = index - 1
            initial, initial_pg, initial_api = await sample_resources(engine, args)
            measured_start_at = datetime.now(timezone.utc).isoformat()
            measured, samples = await window(
                client,
                targets,
                workload,
                operations,
                qps,
                duration,
                offset,
            )
            measured_end_at = datetime.now(timezone.utc).isoformat()
            write_samples(args.output, index, qps, "measured", samples)
            final, final_pg, final_api = await sample_resources(engine, args)
            for row in samples:
                charges[row["wallet_slot"]] += row["charged_rial"]
            measured["resources"] = counter_delta(initial, final)
            if initial_pg is not None and final_pg is not None:
                measured["resources"]["postgres"] = pg_observe.delta(initial_pg, final_pg)
            if initial_api is not None and final_api is not None:
                measured["resources"]["api_container"] = pg_observe.container_delta(
                    initial_api, final_api
                )
            measured["bounded_local_pass"] = (
                measured["offered"] == measured["planned"]
                and measured["delivered_qps_within_window"] >= qps * MIN_DELIVERED_FRACTION
                and measured["error_rate"] <= MAX_FAILURE_FRACTION
                and (measured["arrival_to_response"]["p95_ms"] or math.inf) < P95_LIMIT_MS
                and (measured["arrival_to_response"]["p99_ms"] or math.inf) < P99_LIMIT_MS
                and measured["correctness_or_billing_violations"] == 0
                and measured["context_release_failures"] == 0
                and warm["correctness_or_billing_violations"] == 0
                and warm["context_release_failures"] == 0
            )
            stage_results.append(
                stage
                | {
                    "measured_start_at_utc": measured_start_at,
                    "measured_end_at_utc": measured_end_at,
                    "measured": measured,
                }
            )
            offset += qps * duration
        after = [
            await owner_wallet(client, private, token)
            for private, token in zip(credentials, tokens, strict=True)
        ]
    wallets = [
        {
            "wallet_slot": slot,
            "wallet_debit_rial": opening["balance_rial"] - closing["balance_rial"],
            "reported_search_cost_rial": charges[slot],
            "reservation_before_rial": opening["reserved_rial"],
            "reservation_after_rial": closing["reserved_rial"],
        }
        for slot, (opening, closing) in enumerate(zip(before, after, strict=True))
    ]
    fifty = [
        stage["measured"]
        for stage in stage_results
        if stage.get("measured", {}).get("scheduled_qps") == TARGET_QPS
    ]
    accounting = all(
        wallet["wallet_debit_rial"] == wallet["reported_search_cost_rial"]
        and wallet["reservation_before_rial"] == wallet["reservation_after_rial"] == 0
        for wallet in wallets
    )
    contract_and_release_clean = all(
        stage[phase]["correctness_or_billing_violations"] == 0
        and stage[phase]["context_release_failures"] == 0
        for stage in stage_results
        for phase in ("warmup", "measured")
        if phase in stage
    )
    return {
        "schema_version": 2,
        "catalog_products": len(products),
        "catalog_sha256": sha256(sample).hexdigest(),
        "workload_sha256": workload_hash,
        "runner_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "workload_template_counts": {kind: len(workload[kind]) for kind in MIX},
        "load_class_order": MIX,
        "size": args.size,
        "maximum_inflight_journeys": None,
        "client_max_connections": limits.max_connections,
        "client_max_keepalive_connections": limits.max_keepalive_connections,
        "request_timeout_seconds": args.timeout,
        "stages": stage_results,
        "all_scheduled_rates": args.rates,
        "exploratory": args.exploratory,
        "shared_warmup": args.shared_warmup,
        "local_gate": {
            "offered_qps": TARGET_QPS,
            "measured_windows": REQUIRED_WINDOWS,
            "seconds_per_window": MEASURE_SECONDS,
            "min_delivered_fraction": MIN_DELIVERED_FRACTION,
            "max_failure_fraction": MAX_FAILURE_FRACTION,
            "arrival_p95_ms_below": P95_LIMIT_MS,
            "arrival_p99_ms_below": P99_LIMIT_MS,
            "correctness_billing_release_violations": 0,
        },
        "wallet_count": len(wallets),
        "wallets": wallets,
        "wallet_debit_rial": sum(wallet["wallet_debit_rial"] for wallet in wallets),
        "reported_search_cost_rial": sum(charges.values()),
        "reservation_before_rial": sum(wallet["reservation_before_rial"] for wallet in wallets),
        "reservation_after_rial": sum(wallet["reservation_after_rial"] for wallet in wallets),
        "billing_operations_observed": len(operations),
        "paid_accounting_matched": accounting,
        "contract_and_release_clean": contract_and_release_clean,
        "local_50_qps_pass": (
            not args.exploratory
            and accounting
            and contract_and_release_clean
            and len(stage_results) == len(args.rates)
            and len(fifty) >= REQUIRED_WINDOWS
            and len(fifty) == args.rates.count(TARGET_QPS)
            and all(stage["bounded_local_pass"] for stage in fifty)
        ),
    }


def write_samples(output: Path, index: int, qps: int, label: str, records: list[dict]) -> None:
    with (output / f"{index:02d}-{qps}-{label}.jsonl").open("x") as stream:
        for row in records:
            stream.write(json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", required=True)
    parser.add_argument("--pilot", action="append", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rates", default="50,50")
    parser.add_argument("--seconds", type=int, default=MEASURE_SECONDS)
    parser.add_argument(
        "--ramp-seconds", type=int, help="measured duration at each rate below 50 QPS"
    )
    parser.add_argument("--exploratory", action="store_true")
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument(
        "--shared-warmup",
        action="store_true",
        help="warm up once for consecutive equal-rate windows",
    )
    parser.add_argument("--size", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--api-pid", action="append", type=int, default=[])
    parser.add_argument(
        "--postgres-pid",
        type=int,
        help="native postgres parent validated against the owned DB backend",
    )
    parser.add_argument(
        "--api-container", help="optional exact 64-character API ID with the same owner label"
    )
    parser.add_argument(
        "--postgres-container", help="optional exact 64-character owned container ID"
    )
    parser.add_argument(
        "--postgres-owner", help="required codex.phase2 label for optional container probe"
    )
    opts = parser.parse_args()
    try:
        opts.rates = tuple(int(value) for value in opts.rates.split(","))
        if (
            not 1 <= len(opts.rates) <= 8
            or not all(1 <= rate <= 50 for rate in opts.rates)
            or tuple(sorted(opts.rates)) != opts.rates
            or not 1 <= opts.seconds <= 60
            or (opts.ramp_seconds is not None and not 1 <= opts.ramp_seconds <= 60)
            or not 1 <= opts.warmup <= 20
            or not 1 <= opts.size <= 100
            or not math.isfinite(opts.timeout)
            or not 0 < opts.timeout <= 15
            or bool(opts.postgres_container or opts.api_container) != bool(opts.postgres_owner)
            or (
                opts.postgres_pid is not None
                and (opts.postgres_pid <= 1 or opts.postgres_container)
            )
            or len(set(opts.api_pid)) != len(opts.api_pid)
            or not all(pid > 1 for pid in opts.api_pid)
            or not 1 <= len(opts.pilot) <= 2
            or any(
                (path / "customer.json").resolve().is_relative_to(opts.output.resolve())
                for path in opts.pilot
            )
            or (
                not opts.exploratory
                and (
                    opts.rates.count(TARGET_QPS) < REQUIRED_WINDOWS
                    or opts.seconds != MEASURE_SECONDS
                )
            )
            or time_budget(opts) > 600
        ):
            raise ValueError("benchmark settings exceed its bounded local protocol")
        opts.output.mkdir(mode=0o700, exist_ok=False)
        report = asyncio.run(main(opts))
        with (opts.output / "summary.json").open("x") as stream:
            json.dump(report, stream, ensure_ascii=True, allow_nan=False, indent=2)
            stream.write("\n")
        print(
            json.dumps(
                {
                    key: report[key]
                    for key in (
                        "catalog_products",
                        "wallet_debit_rial",
                        "paid_accounting_matched",
                        "local_50_qps_pass",
                    )
                }
            )
        )
        exploratory_complete = (
            opts.exploratory
            and report["paid_accounting_matched"]
            and report["contract_and_release_clean"]
            and len(report["stages"]) == len(opts.rates)
            and all(
                stage["measured"]["offered"] == stage["measured"]["planned"]
                for stage in report["stages"]
            )
        )
        raise SystemExit(0 if report["local_50_qps_pass"] or exploratory_complete else 1)
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        print("pilot failed before completion: " + type(error).__name__)
        raise SystemExit(2) from None
