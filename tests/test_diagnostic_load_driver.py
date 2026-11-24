"""Exercise benchmark lifecycle and accounting against deterministic HTTP peers."""

import asyncio
import importlib.util
import json
import os
import sys
from pathlib import Path

import httpx
import jwt
import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/run_diagnostic_load.py"
SPEC = importlib.util.spec_from_file_location("diagnostic_load_driver", SCRIPT)
assert SPEC and SPEC.loader
driver = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = driver
SPEC.loader.exec_module(driver)


class FakeTime:
    def __init__(self):
        self.now = 100.0

    def wall(self):
        return 2_000_000_000.0 + self.now

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)

    def clock(self):
        return driver.Clock(lambda: self.now, self.wall, self.sleep)


def token(expiry, **claims):
    return jwt.encode(
        {"exp": expiry, **claims}, "unit-test-key-only-32-characters-long", algorithm="HS256"
    )


def config(**values):
    return driver.Config(
        base_url="http://search",
        auth_base_url="http://auth",
        run_id="unit",
        **(
            {
                "vus": (1,),
                "pairs": 1,
                "warm_seconds": 0.1,
                "measure_seconds": 0.1,
                "deadline_seconds": 10,
                "think_seconds": 0,
                "expected_workers": 1,
            }
            | values
        ),
    )


def manifest(fake):
    return {
        "schema_version": 1,
        "cohorts": {
            kind: [
                {
                    "tenant_id": f"tenant-{kind}",
                    "source_id": "source",
                    "credential_kind": kind,
                    "protected_identifier": "PRIVATE-MODEL",
                    "principal_id": "principal",
                    "credential_version": 4,
                    "access_token": token(fake.wall() + 900),
                    "email": "private@example.invalid",
                    "password": "PRIVATE-PASSWORD",
                    "refresh_token": "PRIVATE-REFRESH",
                }
            ]
            for kind in ("operator", "customer")
        },
    }


def success_response(request, fake):
    fake.now += 0.01
    if request.url.path == "/health/ready":
        return httpx.Response(200)
    if request.url.path.endswith("/release"):
        return httpx.Response(204, headers={"X-Request-ID": request.headers["X-Request-ID"]})
    body = json.loads(request.content)
    result = (
        {}
        if "cursor" in body
        else {
            "context": {"token": "PRIVATE-CONTEXT"},
            "next_cursor": "PRIVATE-HIT-CURSOR",
            "facets": [{"more_cursor": "PRIVATE-FACET-CURSOR"}],
        }
    )
    return httpx.Response(
        200, json=result, headers={"X-Request-ID": request.headers["X-Request-ID"]}
    )


def test_request_and_journey_accounting_reconciles_raw_redacted_evidence(tmp_path):
    async def scenario():
        fake = FakeTime()
        cfg, source = config(), manifest(fake)
        entries = driver.cohort_entries(source)
        writer = driver.ArtifactWriter(tmp_path / "new-run")
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: success_response(r, fake))
        ) as client:
            tokens = driver.TokenManager(source, cfg, client, clock=fake.clock())
            window = driver.Window("sample", "measured", "customer", 1, cfg, fake.clock(), writer)
            await driver.run_journey(client, tokens, window, entries["customer"][0], False)
            await driver.run_journey(client, tokens, window, entries["customer"][0], True)
            window.ended = window.started + 2
            summary = window.summary()
        writer.close()
        raw = [
            json.loads(line)
            for line in (writer.directory / "requests.jsonl").read_text().splitlines()
        ]
        assert summary["requests"] == len(raw) == 8
        assert summary["search_requests"] == summary["successful_search_requests"] == 6
        assert summary["release_requests"] == 2
        assert summary["all_request_rps"] == 4
        assert summary["search_rps"] == 3
        assert summary["release_rps"] == 1
        assert summary["journeys_succeeded"] == 2
        assert summary["journey_rps"] == 1
        assert summary["inflight_peak"] == 1
        assert summary["unfinished_requests"] == 0
        assert all(row["server_request_id"] == row["request_id"] for row in raw)
        assert summary["latency"]["all"]["mean_ms"] == pytest.approx(10)
        assert {r["protected"] for r in raw} == {False, True}
        output = "".join(p.read_text() for p in writer.directory.iterdir())
        assert "PRIVATE-" not in output
        assert "private@example" not in output
        assert source["cohorts"]["customer"][0]["access_token"] not in output
        assert writer.directory.stat().st_mode & 0o777 == 0o700
        assert all(p.stat().st_mode & 0o777 == 0o600 for p in writer.directory.iterdir())
        with pytest.raises(FileExistsError):
            driver.ArtifactWriter(writer.directory)

    asyncio.run(scenario())


def test_percentiles_use_raw_samples_and_do_not_exclude_failures():
    values = [100, 0, 30, 10]
    summary = driver.distribution(values)
    assert summary["samples"] == 4
    assert summary["mean_ms"] == 35
    assert summary["p50_ms"] == 20
    assert summary["p95_ms"] == 89.5
    assert summary["p99_ms"] == 97.9
    assert values == [100, 0, 30, 10]
    assert driver.distribution([])["p50_ms"] is None


def test_customer_refresh_is_serialized_rotated_and_preserves_private_fixture(tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = source["cohorts"]["customer"][0]
        entry["access_token"] = token(fake.wall() + 1)
        credential_path = tmp_path / "credentials.json"
        driver.persist_private(credential_path, source)
        calls = []
        renewed = token(fake.wall() + 900, tenant_id=entry["tenant_id"])

        async def handler(request):
            calls.append((request.url.path, json.loads(request.content)))
            await asyncio.sleep(0)
            return httpx.Response(
                200, json={"access_token": renewed, "refresh_token": "NEW-PRIVATE-REFRESH"}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tokens = driver.TokenManager(
                source, cfg, client, clock=fake.clock(), credential_path=credential_path
            )
            actual = await asyncio.gather(tokens.get(entry), tokens.get(entry), tokens.get(entry))
        assert actual == [renewed] * 3
        assert calls == [("/v1/auth/refresh", {"refresh_token": "PRIVATE-REFRESH"})]
        saved = driver.read_private(credential_path)["cohorts"]["customer"][0]
        assert saved["refresh_token"] == "NEW-PRIVATE-REFRESH"
        assert saved["password"] == "PRIVATE-PASSWORD"
        assert saved["tenant_id"] == entry["tenant_id"]
        assert saved["credential_version"] == 4
        assert tokens.renewals == {"customer": 1}
        assert credential_path.stat().st_mode & 0o777 == 0o600
        os.chmod(credential_path, 0o644)
        with pytest.raises(driver.DiagnosticFailure, match="credentials_require_0600"):
            driver.read_private(credential_path)

    asyncio.run(scenario())


def test_operator_rotation_calls_supported_issuer_with_unchanged_identity():
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = source["cohorts"]["operator"][0]
        entry["access_token"] = token(fake.wall() - 1)
        observed = []

        async def issuer(value):
            observed.append(
                (
                    value["tenant_id"],
                    value["source_id"],
                    value["principal_id"],
                    value["credential_version"],
                )
            )
            return token(fake.wall() + 900)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(500))
        ) as client:
            tokens = driver.TokenManager(
                source, cfg, client, clock=fake.clock(), operator_issuer=issuer
            )
            renewed = await tokens.get(entry)
        assert driver.token_expiry(renewed) == fake.wall() + 900
        assert observed == [("tenant-operator", "source", "principal", 4)]
        assert entry["credential_version"] == 4

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["http", "timeout"])
def test_continuation_failure_always_releases_owned_context_and_records_reason(failure):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = driver.cohort_entries(source)["operator"][0]
        called = []

        def handler(request):
            called.append(request.url.path)
            if json.loads(request.content).get("cursor") == "PRIVATE-HIT-CURSOR":
                fake.now += 0.02
                if failure == "timeout":
                    raise httpx.ReadTimeout(
                        "do not log PRIVATE-CONTEXT or Authorization", request=request
                    )
                return httpx.Response(500, json={"private": "do not copy"})
            return success_response(request, fake)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tokens = driver.TokenManager(source, cfg, client, clock=fake.clock())
            window = driver.Window("failed", "measured", "operator", 1, cfg, fake.clock())
            await driver.run_journey(client, tokens, window, entry, True)
        assert called[-1] == "/v2/search/contexts/release"
        assert len(called) == 3
        assert window.journeys[0]["success"] is False
        assert window.requests[-1]["success"] is True
        assert window.stop.is_set()
        assert window.requests[1]["error_reason"] == (
            "transport_timeout" if failure == "timeout" else "http_500"
        )
        assert window.summary()["latency"]["all"]["samples"] == 3
        assert window.summary()["latency"]["success"]["samples"] == 2
        assert "PRIVATE" not in json.dumps(window.requests)

    asyncio.run(scenario())


def test_cancellation_releases_context_and_keeps_cancelled_request_in_metrics():
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = driver.cohort_entries(source)["operator"][0]
        entered = asyncio.Event()
        released = []

        async def handler(request):
            if json.loads(request.content).get("cursor"):
                entered.set()
                await asyncio.Event().wait()
            if request.url.path.endswith("/release"):
                released.append(True)
            return success_response(request, fake)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tokens = driver.TokenManager(source, cfg, client, clock=fake.clock())
            window = driver.Window("cancelled", "measured", "operator", 1, cfg, fake.clock())
            task = asyncio.create_task(driver.run_journey(client, tokens, window, entry, False))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert released == [True]
        assert [sample["error_reason"] for sample in window.requests] == [None, "cancelled", None]
        assert window.journeys[0]["cancelled"] is True
        assert window.inflight == 0

    asyncio.run(scenario())


def test_campaign_preflight_then_failure_stops_before_next_cohort_and_escalation(tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config(vus=(1, 5))
        source = manifest(fake)
        first_pages = 0

        def handler(request):
            nonlocal first_pages
            if request.url.path == "/v2/search" and "cursor" not in json.loads(request.content):
                first_pages += 1
                if (
                    first_pages == 5
                ):  # Four preflight journeys succeeded, first warm operation fails.
                    return httpx.Response(401, json={"error": "PRIVATE-AUTH"})
            return success_response(request, fake)

        writer = driver.ArtifactWriter(tmp_path / "failed-run")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert result["status"] == "failed"
        assert result["stop_reason"] == "unexpected_request_failure_threshold"
        assert [window["kind"] for window in result["windows"]] == [
            "preflight",
            "preflight",
            "warm",
        ]
        assert all(window["vu_count"] == 1 for window in result["windows"])
        assert first_pages == 5  # No 401 retry and no subsequent window.
        assert result["windows"][-1]["successful_search_requests"] == 0
        assert result["windows"][-1]["status_codes"] == {"401": 1}
        saved = json.loads((writer.directory / "summary.json").read_text())
        assert saved["status"] == "failed"

    asyncio.run(scenario())


def test_missing_continuation_fails_preflight_and_releases_before_load(tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        releases = []

        def handler(request):
            response = success_response(request, fake)
            if request.url.path == "/v2/search" and "cursor" not in json.loads(request.content):
                body = response.json()
                body.pop("next_cursor")
                return httpx.Response(200, json=body)
            if request.url.path.endswith("/release"):
                releases.append(True)
            return response

        writer = driver.ArtifactWriter(tmp_path / "preflight-failed")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert result["stop_reason"] == "preflight_journey_failed"
        assert len(result["windows"]) == 1
        assert releases == [True]
        assert result["windows"][0]["journeys_failed"] == 1

    asyncio.run(scenario())


def test_live_instrumentation_requires_all_workers_v2_capture_and_counter_advance():
    async def scenario():
        cfg = config(
            instrumentation="ON",
            expected_workers=2,
            boundary={"source_sha256": "a" * 64, "pod_config_sha256": "b" * 64, "worker_count": 2},
        )
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            assert request.headers["Connection"] == "close"
            return httpx.Response(
                200,
                json={
                    "pid": calls % 2 + 1,
                    "diagnostics": {
                        "enabled": True,
                        "schema_version": 1,
                        "capture_routes": list(driver.V2_ROUTES),
                        "captured_requests": 0,
                        "sql_count": 0,
                        "events_dropped": 0,
                    },
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            proof = await driver.BoundaryVerifier(cfg, client, "PRIVATE-METRICS").snapshot()
        assert len(proof["workers"]) == 2
        with pytest.raises(driver.DiagnosticFailure, match="capture_did_not_observe"):
            driver.BoundaryVerifier.confirm_probe(proof, proof, "ON")
        after = json.loads(json.dumps(proof))
        before = json.loads(json.dumps(proof))
        after["workers"]["1"]["captured_requests"] = 4
        after["workers"]["1"]["sql_count"] = 28
        driver.BoundaryVerifier.confirm_probe(before, after, "ON")
        with pytest.raises(driver.DiagnosticFailure, match="off_capture_observed"):
            driver.BoundaryVerifier.confirm_probe(before, after, "OFF")
        assert "PRIVATE" not in json.dumps(proof)

    asyncio.run(scenario())


def test_off_comparison_rejects_unhealthy_baseline_or_changed_pod():
    cfg = config(
        phase="comparison",
        instrumentation="OFF",
        comparison_vu=1,
        boundary={"source_sha256": "a" * 64, "pod_config_sha256": "b" * 64, "worker_count": 1},
    )
    baseline = {
        "status": "complete",
        "metadata": {
            "instrumentation": "ON",
            "boundary": cfg.boundary,
            "think_seconds": cfg.think_seconds,
            "measure_seconds": cfg.measure_seconds,
        },
        "windows": [
            {
                "kind": "measured",
                "vu_count": 1,
                "cohort": kind,
                "stop_reason": None,
                "errors": 0,
                "journeys_succeeded": 4,
            }
            for kind in ("operator", "customer")
        ],
    }
    driver.check_comparison(cfg, baseline)
    baseline["windows"][1]["errors"] = 1
    with pytest.raises(driver.DiagnosticFailure, match="comparison_level_not_healthy"):
        driver.check_comparison(cfg, baseline)
    baseline["windows"][1]["errors"] = 0
    baseline["metadata"]["boundary"] = cfg.boundary | {"pod_config_sha256": "c" * 64}
    with pytest.raises(driver.DiagnosticFailure, match="comparison_boundary_changed"):
        driver.check_comparison(cfg, baseline)


def test_refresh_rejection_uses_supported_login_before_search_and_never_retries_search():
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = source["cohorts"]["customer"][0]
        entry["access_token"] = token(fake.wall() - 1)
        paths = []

        def handler(request):
            paths.append(request.url.path)
            if request.url.path == "/v1/auth/refresh":
                return httpx.Response(401)
            assert request.url.path == "/v1/auth/login"
            assert json.loads(request.content)["email"] == entry["email"]
            return httpx.Response(
                200, json={"access_token": token(fake.wall() + 900), "refresh_token": "NEW-REFRESH"}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tokens = driver.TokenManager(source, cfg, client, clock=fake.clock())
            await tokens.get(entry)
        assert paths == ["/v1/auth/refresh", "/v1/auth/login"]
        assert entry["refresh_token"] == "NEW-REFRESH"

    asyncio.run(scenario())


def test_fixture_correctness_failure_releases_context_and_is_retained_as_failed_http_sample():
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        entry = driver.cohort_entries(source)["operator"][0]
        entry["generation_id"] = "generation"
        entry["expected"] = {"ordinary_item_ids": ["allowed-1", "allowed-2"]}
        released = []

        def handler(request):
            response = success_response(request, fake)
            if request.url.path.endswith("/release"):
                released.append(True)
                return response
            body = response.json() | {
                "items": [{"item_id": "WRONG-TENANT-ITEM"}],
                "item_total": 2,
                "generation_id": "generation",
            }
            return httpx.Response(200, json=body)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            tokens = driver.TokenManager(source, cfg, client, clock=fake.clock())
            window = driver.Window("bad-results", "measured", "operator", 1, cfg, fake.clock())
            await driver.run_journey(client, tokens, window, entry, False)
        assert released == [True]
        assert window.requests[0]["status_code"] == 200
        assert window.requests[0]["success"] is False
        assert window.requests[0]["error_reason"] == "fixture_response_mismatch"
        assert window.journeys[0]["success"] is False
        assert "WRONG-TENANT" not in json.dumps(window.requests)

    asyncio.run(scenario())


def test_campaign_deadline_retains_active_window_and_finishes_owned_release(monkeypatch, tmp_path):
    async def scenario():
        cfg = config(request_timeout=1)
        fake = FakeTime()
        source = manifest(fake)
        first_pages = 0
        releases = []
        original_timeout = asyncio.timeout
        timer = None

        def controlled_timeout(seconds):
            nonlocal timer
            timer = original_timeout(None)
            return timer

        monkeypatch.setattr(driver.asyncio, "timeout", controlled_timeout)

        async def handler(request):
            nonlocal first_pages
            if request.url.path == "/health/ready":
                return httpx.Response(200)
            body = json.loads(request.content)
            if request.url.path == "/v2/search" and "cursor" not in body:
                first_pages += 1
            if first_pages > 4 and body.get("cursor"):
                assert timer is not None
                timer.reschedule(asyncio.get_running_loop().time())
                await asyncio.sleep(1)
            if request.url.path.endswith("/release"):
                releases.append(first_pages)
            return success_response(request, fake)

        writer = driver.ArtifactWriter(tmp_path / "deadline")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert result["status"] == "failed"
        assert result["stop_reason"] == "campaign_deadline"
        assert result["windows"][-1]["kind"] == "warm"
        assert result["windows"][-1]["journeys_failed"] == 1
        assert releases[-1] == 5
        records = [
            json.loads(line)
            for line in (writer.directory / "requests.jsonl").read_text().splitlines()
        ]
        assert records[-2]["error_reason"] == "cancelled"
        assert records[-1]["operation"] == "context_release"
        assert records[-1]["success"] is True

    asyncio.run(scenario())


def test_short_on_campaign_reconciles_worker_proof_raw_requests_and_windows(tmp_path):
    async def scenario():
        fake = FakeTime()
        cfg = config(
            phase="smoke",
            instrumentation="ON",
            boundary={"source_sha256": "a" * 64, "pod_config_sha256": "b" * 64, "worker_count": 1},
        )
        source = manifest(fake) | {"telemetry_token": "PRIVATE-METRICS"}
        captured = 0

        def handler(request):
            nonlocal captured
            if request.url.path == "/metrics":
                assert request.headers["Authorization"] == "Bearer PRIVATE-METRICS"
                return httpx.Response(
                    200,
                    json={
                        "pid": 1,
                        "diagnostics": {
                            "enabled": True,
                            "schema_version": 1,
                            "capture_routes": list(driver.V2_ROUTES),
                            "captured_requests": captured,
                            "sql_count": captured * 2,
                            "events_dropped": 0,
                            "output": {
                                "mode": "private_jsonl",
                                "records_written": captured,
                                "write_failures": 0,
                            },
                        },
                    },
                )
            if request.url.path in driver.V2_ROUTES:
                captured += 1
            return success_response(request, fake)

        writer = driver.ArtifactWriter(tmp_path / "on-smoke")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert result["status"] == "complete"
        assert len(result["windows"]) == 6
        assert all(w["errors"] == 0 and w["journeys_failed"] == 0 for w in result["windows"])
        raw = [
            json.loads(line)
            for line in (writer.directory / "requests.jsonl").read_text().splitlines()
        ]
        assert sum(w["requests"] for w in result["windows"]) == len(raw) == captured
        assert all(proof["verified"] for proof in result["boundary_proofs"])
        assert len(result["metadata"]["fixture_sha256"]) == 64
        assert "PRIVATE" not in json.dumps(result)

    asyncio.run(scenario())


def test_boundary_capture_write_failure_aborts_instead_of_claiming_observation():
    async def scenario():
        cfg = config(
            instrumentation="ON",
            boundary={"source_sha256": "a" * 64, "pod_config_sha256": "b" * 64, "worker_count": 1},
        )

        def handler(request):
            return httpx.Response(
                200,
                json={
                    "pid": 1,
                    "diagnostics": {
                        "enabled": True,
                        "schema_version": 1,
                        "capture_routes": list(driver.V2_ROUTES),
                        "captured_requests": 1,
                        "sql_count": 7,
                        "events_dropped": 0,
                        "output": {
                            "mode": "private_jsonl",
                            "records_written": 0,
                            "write_failures": 1,
                        },
                    },
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(driver.DiagnosticFailure, match="capture_output_failed"):
                await driver.BoundaryVerifier(cfg, client, "PRIVATE-METRICS").snapshot()

    asyncio.run(scenario())


def test_owned_client_ignores_poisoned_proxy_environment(monkeypatch, tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        original_client = httpx.AsyncClient
        observed = []
        monkeypatch.setenv(
            "HTTP_PROXY", "http://PRIVATE-USER:PRIVATE-PASSWORD@unreachable.invalid:1"
        )
        monkeypatch.setenv("HTTPS_PROXY", "http://unreachable.invalid:1")
        monkeypatch.setenv("ALL_PROXY", "http://unreachable.invalid:1")
        monkeypatch.delenv("NO_PROXY", raising=False)

        def constructor(**kwargs):
            observed.append(kwargs.get("trust_env"))
            return original_client(
                **kwargs, transport=httpx.MockTransport(lambda r: httpx.Response(503))
            )

        monkeypatch.setattr(driver.httpx, "AsyncClient", constructor)
        writer = driver.ArtifactWriter(tmp_path / "poisoned-proxy")
        result = await driver.campaign(cfg, source, writer, clock=fake.clock())
        writer.close()
        assert observed == [False]
        assert result["stop_reason"] == "search_service_not_ready"
        assert "PRIVATE" not in json.dumps(result)

    asyncio.run(scenario())


def test_unreachable_auth_origin_fails_preflight_before_search_and_retains_safe_type(tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)
        calls = []

        def handler(request):
            calls.append((request.method, request.url.host, request.url.path))
            if request.url.host == "auth":
                raise httpx.ConnectError(
                    "PRIVATE-PASSWORD at internal private origin", request=request
                )
            return httpx.Response(200)

        writer = driver.ArtifactWriter(tmp_path / "auth-unreachable")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert calls == [("GET", "search", "/health/ready"), ("GET", "auth", "/health/ready")]
        assert result["status"] == "failed"
        assert result["stop_reason"] == "auth_service_transport_error"
        assert result["error_type"] == "ConnectError"
        assert result["windows"] == []
        saved = json.loads((writer.directory / "summary.json").read_text())
        assert saved["error_type"] == "ConnectError"
        assert "PRIVATE" not in json.dumps(saved)

    asyncio.run(scenario())


def test_unexpected_preflight_exception_retains_only_type_not_private_message(tmp_path):
    async def scenario():
        fake, cfg = FakeTime(), config()
        source = manifest(fake)

        def handler(request):
            raise ValueError("PRIVATE-REFRESH and credentials must not be serialized")

        writer = driver.ArtifactWriter(tmp_path / "unexpected-error")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await driver.campaign(cfg, source, writer, client=client, clock=fake.clock())
        writer.close()
        assert result["stop_reason"] == "driver_error"
        assert result["error_type"] == "ValueError"
        assert result["windows"] == []
        assert "PRIVATE" not in json.dumps(result)

    asyncio.run(scenario())
