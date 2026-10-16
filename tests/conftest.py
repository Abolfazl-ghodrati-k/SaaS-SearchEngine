"""Audit ownership at the real dependency suite boundary, before container removal."""

import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.opensearch import OpenSearch


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    # Keep the original traceback even if a later interruption or teardown fails
    # before pytest's end-of-session failure summary can be rendered.
    if report.failed:
        print(
            f"\nFailure captured immediately: {report.nodeid}\n{report.longrepr}",
            file=sys.stderr,
            flush=True,
        )
        for name, content in report.sections:
            if name.startswith("Captured log"):
                print(f"{name}\n{content}", file=sys.stderr, flush=True)


def dependency_inventory():
    engine = create_engine(
        os.environ["TEST_ADMIN_URL"],
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
    )
    try:
        with engine.connect() as connection:
            inventory = {
                "tenants": set(
                    connection.execute(text("SELECT tenant_id FROM platform.tenant")).scalars()
                ),
                "generations": set(
                    connection.execute(
                        text("SELECT generation_id::text FROM platform.search_generation")
                    ).scalars()
                ),
                "databases": set(
                    connection.execute(text("SELECT datname FROM pg_database")).scalars()
                ),
                "sessions": set(
                    connection.execute(
                        text(
                            "SELECT pid FROM pg_stat_activity WHERE backend_type='client backend' AND datname=current_database() AND pid<>pg_backend_pid()"
                        )
                    ).scalars()
                ),
            }
    finally:
        engine.dispose()
    adapter = OpenSearch(Settings())
    try:
        response = adapter.request(
            "GET", "/_cat/indices", params={"format": "json", "h": "index,uuid"}
        )
        response.raise_for_status()
        inventory["indexes"] = {
            (row["index"], row["uuid"])
            for row in response.json()
            if row["index"].startswith("sp-title-v1-")
        }
    finally:
        adapter.close()
    return inventory


def remaining_worker_children():
    children = []
    ancestors = set()
    parent = os.getpid()
    while parent:
        ancestors.add(parent)
        status = Path(f"/proc/{parent}/status").read_text()
        line = next(line for line in status.splitlines() if line.startswith("PPid:"))
        parent = int(line.split()[1])
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if int(process.name) in ancestors:
                continue
            command = process.joinpath("cmdline").read_bytes().replace(b"\x00", b" ").decode()
        except (FileNotFoundError, ProcessLookupError):
            continue
        # Include orphaned grandchildren reparented to init as well as direct
        # children. Python's shared spawn tracker owns a pipe until the parent exits. It does
        # not run worker code or access dependencies, and exits on that pipe's EOF.
        if "from multiprocessing.resource_tracker import main;main(" not in command:
            children.append((int(process.name), command))
    return children


@pytest.fixture(scope="session", autouse=True)
def dependency_resource_audit():
    # Pure unit-only invocations need no external services. The full Compose
    # profile always provides both settings and therefore always executes this gate.
    if "TEST_ADMIN_URL" not in os.environ or "OPENSEARCH_PASSWORD" not in os.environ:
        yield
        return
    before = dependency_inventory()
    yield
    children = remaining_worker_children()
    after = dependency_inventory()
    differences = {
        name: {"added": after[name] - values, "removed": values - after[name]}
        for name, values in before.items()
        if name != "sessions" and after[name] != values
    }
    new_sessions = after["sessions"] - before["sessions"]
    assert not children, ("Surviving fixture children", children)
    assert not new_sessions, ("Leaked PostgreSQL sessions", new_sessions)
    assert not differences, ("Leaked or removed dependency resources", differences)
