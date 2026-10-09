"""Resource evidence must include local controllers and exclude unrelated jobs."""

import json
import subprocess

import capture_resources

API = "search-platform-qualification-api-1"
DATABASE = "search-platform-test-postgres-1"
ENGINE = "search-platform-test-opensearch-1"
CONTROLLER = "task18-rebuild-traffic-controller"
UNRELATED = "unrelated-customer-api"
CGROUP = {
    "cpu.stat": "usage_usec 42\nnr_throttled 0\n",
    "memory.current": "1234\n",
    "memory.max": "67108864\n",
    "memory.events": "oom 0\noom_kill 0\n",
}


def responses(monkeypatch, names, *, cgroup_failure=None):
    calls = []

    def command(args):
        calls.append(args)
        if args[:2] == ["docker", "ps"]:
            return "\n".join(names)
        if args[:2] == ["docker", "stats"]:
            return "\n".join(json.dumps({"Name": name}) for name in args[5:])
        if args[:2] == ["docker", "inspect"]:
            return "\n".join(f'"/{name}" 500000000 67108864 false' for name in args[4:])
        if args[:4] == ["docker", "exec", DATABASE, "psql"]:
            return '{"connections": [], "database": {}}'
        if args[:2] == ["docker", "exec"]:
            if args[2] == cgroup_failure:
                return {"error": "cgroup read failed", "exit": 1}
            if args[3] == "python":
                return json.dumps(CGROUP)
            return "".join(f"\nFILE:{name}\n{value}" for name, value in CGROUP.items())
        raise AssertionError(args)

    monkeypatch.setattr(capture_resources, "command", command)
    return calls


def test_default_capture_includes_controller_consumers_and_protected_dependencies(monkeypatch):
    calls = responses(monkeypatch, [API, DATABASE, ENGINE, CONTROLLER, UNRELATED])
    result = capture_resources.sample()
    assert {row["Name"] for row in result["containers"]} == {
        API,
        DATABASE,
        ENGINE,
        CONTROLLER,
    }
    assert result["resource_cgroups"][CONTROLLER] == CGROUP
    assert result["resource_cgroups"][ENGINE] == CGROUP
    assert result["api_cgroups"] == {API: CGROUP}
    assert CONTROLLER in result["fixed_limits"]
    assert all(UNRELATED not in args[2:] for args in calls)


def test_explicit_extra_job_retains_its_limits_and_cgroup_usage(monkeypatch):
    extra = "chosen-campaign-worker"
    responses(monkeypatch, [DATABASE, API, extra, UNRELATED])
    result = capture_resources.sample([extra])
    assert result["resource_cgroups"][extra] == CGROUP
    assert result["api_cgroups"][extra] == CGROUP
    assert extra in result["fixed_limits"]
    assert UNRELATED not in result["resource_cgroups"]


def test_empty_selection_never_falls_back_to_all_docker_containers(monkeypatch):
    calls = responses(monkeypatch, [UNRELATED])
    result = capture_resources.sample()
    assert result["containers"] == []
    assert calls == [["docker", "ps", "--format", "{{.Names}}"]]


def test_one_failed_cgroup_read_retains_other_roles_and_the_failure(monkeypatch):
    responses(monkeypatch, [DATABASE, API, CONTROLLER], cgroup_failure=CONTROLLER)
    result = capture_resources.sample()
    assert result["resource_cgroups"][CONTROLLER] == {
        "error": "cgroup read failed",
        "exit": 1,
    }
    assert result["resource_cgroups"][API] == CGROUP
    assert result["api_cgroups"][API] == CGROUP


def test_resource_command_timeout_is_preserved_instead_of_aborting_collection(monkeypatch):
    def timed_out(args, **kwargs):
        assert kwargs["timeout"] == 15
        raise subprocess.TimeoutExpired(args, 15)

    monkeypatch.setattr(capture_resources.subprocess, "run", timed_out)
    assert capture_resources.command(["docker", "stats", "--no-stream"]) == {
        "error": "Resource command exceeded its 15-second deadline",
        "timeout_seconds": 15,
    }
