"""Finite independent-process global admission and owner-safe release correctness."""

import json
import os
import secrets
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text
from test_acceptance import setup as setup
from test_distributed_search_admission import claims
from test_distributed_search_admission import limited as limited

from search_platform.tenancy.authentication import authenticated_transaction


@pytest.mark.skipif("TEST_ADMIN_URL" not in os.environ, reason="real database required")
def test_independent_processes_share_one_indexed_capacity(limited):
    f = limited
    with f["admin"].begin() as c:
        c.execute(
            text("UPDATE platform.search_budget_policy SET global_capacity=1,tenant_capacity=1")
        )
    identities = [claims(f, i % 2) for i in range(4)]
    workers = []
    try:
        for identity in identities:
            process = subprocess.Popen(
                [sys.executable, "tests/admission_process_probe.py"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            payload = json.dumps(
                {
                    "url": f["runtime"].url.render_as_string(hide_password=False),
                    "claims": identity.model_dump(mode="json"),
                    "operation": {
                        "kind": "lexical",
                        "binding": secrets.token_urlsafe(32),
                        "suppressed": [],
                    },
                }
            )
            workers.append((process, payload))

        def complete(entry):
            process, payload = entry
            out, err = process.communicate(payload, timeout=30)
            assert process.returncode == 0, err
            return json.loads(out)

        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(complete, workers))
        assert sum(r["lease"] is not None for r in results) == 1
        index = next(i for i, r in enumerate(results) if r["lease"])
        lease = results[index]["lease"]
        with authenticated_transaction(f["runtime"], identities[1 - index % 2], compact=True) as (
            c,
            _,
        ):
            c.execute(text("SELECT platform.release_search_budget(CAST(:l AS uuid))"), {"l": lease})
        with f["admin"].connect() as c:
            assert (
                c.execute(
                    text(
                        "SELECT count(*) FROM platform.search_request_lease WHERE token=CAST(:l AS uuid)"
                    ),
                    {"l": lease},
                ).scalar_one()
                == 1
            )
            plans = {
                name: c.execute(
                    text("EXPLAIN (FORMAT JSON) " + query),
                    {"t": identities[index].tenant_id, "l": lease},
                ).scalar_one()
                for name, query in {
                    "capability": "SELECT * FROM platform.search_request_lease WHERE token=CAST(:l AS uuid)",
                    "tenant_capacity": "SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=:t",
                    "global_capacity": "SELECT count(*) FROM platform.search_request_lease",
                }.items()
            }
        with authenticated_transaction(f["runtime"], identities[index], compact=True) as (c, _):
            c.execute(text("SELECT platform.release_search_budget(CAST(:l AS uuid))"), {"l": lease})
        if directory := os.environ.get("IMPL02B_EVIDENCE_DIR"):
            Path(directory, "admission-processes.json").write_text(
                json.dumps({"processes": 4, "accepted": 1, "rejected": 3, "plans": plans}, indent=2)
                + "\n"
            )
    finally:
        for process, _ in workers:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
