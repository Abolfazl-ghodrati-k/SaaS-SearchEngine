"""Resource collection must remain owned, bounded, read-only and honest on gaps."""

import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

spec = importlib.util.spec_from_file_location(
    "diagnostic_resources",
    Path(__file__).resolve().parents[1] / "scripts/capture_diagnostic_resources.py",
)
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)
ID = "a" * 64


def inspection(owner="owned-run"):
    return {
        "Id": ID,
        "Config": {"Labels": {"p2.owner": owner}, "Env": ["SECRET=must-not-export"]},
        "Image": "sha256:image",
        "State": {"Running": True, "OOMKilled": False},
        "HostConfig": {"NanoCpus": 4000000000, "Memory": 1073741824},
        "RestartCount": 2,
    }


def test_manifest_requires_exact_distinct_container_ids(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"run_id": "owned-run", "containers": {"api": ID}}))
    assert capture.load_manifest(path)["containers"] == {"api": ID}
    path.write_text(json.dumps({"run_id": "owned-run", "containers": {"api": "container-name"}}))
    with pytest.raises(ValueError, match="immutable"):
        capture.load_manifest(path)
    path.write_text(json.dumps({"run_id": "owned-run", "containers": {"api": ID, "postgres": ID}}))
    with pytest.raises(ValueError, match="distinct"):
        capture.load_manifest(path)


def test_foreign_owner_prevents_stats_and_private_environment_is_not_published():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=inspection("foreign"))

    with httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)) as client:
        assert (
            capture.container_sample(client, ID, "owned-run")["error"]
            == "ownership_or_payload_invalid"
        )
    assert len(calls) == 1
    value = capture.owned_inspect(inspection(), ID, "owned-run")
    assert value["cpu_limit_cores"] == 4 and value["memory_limit_bytes"] == 1073741824
    assert "SECRET" not in json.dumps(value) and "Env" not in json.dumps(value)


def test_stats_probe_is_one_shot_and_preserves_throttling_and_memory():
    def handler(request):
        assert request.method == "GET"
        if request.url.path.endswith("/json"):
            return httpx.Response(200, json=inspection())
        assert request.url.params["stream"] == "false" and request.url.params["one-shot"] == "true"
        return httpx.Response(
            200,
            json={
                "read": "2026-11-18T00:00:00Z",
                "cpu_stats": {
                    "cpu_usage": {"total_usage": 900},
                    "throttling_data": {"throttled_time": 10},
                },
                "memory_stats": {"usage": 1000, "stats": {"anon": 800}},
            },
        )

    with httpx.Client(base_url="http://docker", transport=httpx.MockTransport(handler)) as client:
        value = capture.container_sample(client, ID, "owned-run")
    assert value["cpu_usage_ns"] == 900 and value["rss_bytes"] == 800
    assert value["throttling"]["throttled_time"] == 10


def test_postgres_probe_sets_readonly_and_never_captures_raw_query_text(monkeypatch):
    calls = []

    def command(args, timeout):
        calls.append(args)
        return {"stdout": json.dumps({"database": "diag_test", "read_only": "on"})}

    monkeypatch.setattr(capture, "command", command)
    result = capture.postgres_sample(ID, "diag_test", "search_admin", 0.5)
    assert result["database"] == "diag_test"
    assert "default_transaction_read_only=on" in calls[0][3]
    assert "query" not in capture.POSTGRES_SQL
    assert all(
        word not in capture.POSTGRES_SQL.lower()
        for word in ("insert ", "update ", "delete ", "alter ")
    )
    monkeypatch.setattr(
        capture, "command", lambda *args: {"stdout": '{"database":"shared","read_only":"on"}'}
    )
    assert "error" in capture.postgres_sample(ID, "diag_test", "search_admin", 0.5)


def test_command_errors_do_not_export_private_stderr(monkeypatch):
    monkeypatch.setattr(
        capture.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stderr="private-password", stdout=""),
    )
    assert capture.command(["docker"], 0.5) == {"error": "command_failed", "exit_code": 1}


def test_remote_docker_context_is_rejected(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://remote:2375")
    with pytest.raises(ValueError, match="local Docker Unix"):
        capture.local_socket(None, 1)
    assert capture.local_socket("unix:///tmp/docker.sock", 1) == "/tmp/docker.sock"


def test_sampler_marks_incomplete_and_records_missed_intervals(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(capture.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(capture.time, "sleep", lambda delay: clock.update(now=clock["now"] + delay))

    def sample(*args):
        clock["now"] += 1.4
        return {"error": "docker_probe_failed"}

    monkeypatch.setattr(capture, "container_sample", sample)
    monkeypatch.setattr(capture, "host_sample", lambda: {})
    output = io.StringIO()
    summary = capture.capture_window(
        output,
        {"run_id": "owned-run", "containers": {"api": ID}},
        None,
        seconds=4.5,
        interval=1,
        pg_database="diag_test",
        pg_user="search_admin",
        probe_timeout=0.5,
        pids=[],
    )
    values = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [value["sequence"] for value in values] == [0, 2, 4]
    assert all(not value["complete"] for value in values)
    assert all(value["probe_elapsed_seconds"] == pytest.approx(1.4) for value in values)
    assert summary["incomplete_samples"] == 3
    assert summary["missed_slots_before_last_sample"] == 2
    assert not summary["all_configured_probes_complete"]


def test_host_swap_and_process_cpu_are_counters_without_command_lines(tmp_path):
    (tmp_path / "meminfo").write_text(
        "MemTotal: 100 kB\nMemAvailable: 50 kB\nSwapTotal: 20 kB\nSwapFree: 15 kB\n"
    )
    (tmp_path / "vmstat").write_text("pswpin 10\npswpout 20\n")
    (tmp_path / "stat").write_text("cpu 1 2 3 4 5\n")
    value = capture.host_sample(tmp_path)
    assert value["SwapFree_bytes"] == 15 * 1024 and value["swap_out_pages"] == 20
    (tmp_path / "42").mkdir()
    fields = ["0"] * 22
    fields[11], fields[12], fields[19] = "10", "11", "123"
    (tmp_path / "42" / "stat").write_text("42 (private name) " + " ".join(fields))
    process = capture.process_sample(42, tmp_path)
    assert (
        process["user_ticks"] == 10
        and process["system_ticks"] == 11
        and process["start_ticks"] == 123
    )
    assert "private name" not in json.dumps(process)
