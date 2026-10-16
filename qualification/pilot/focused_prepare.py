"""Prepare new equivalent synthetic 500-product tenants through public workflows.

Uses the owned pilot, a new namespace and separate evidence. This intentionally
omits the previous campaign's unrelated authentication/mutation/recovery stages.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from catalogs import PROFILES
from common import ROOT, admin_engine, load_state, save
from journey import generation, ingest
from sqlalchemy import text

from search_platform.infrastructure.local_provision import provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--namespace", required=True)
    args = parser.parse_args()
    assert args.namespace.replace("-", "").isalnum() and args.namespace.startswith("focused-")
    assert ROOT.name == "remediation" and "focused-paired" in str(ROOT)
    if (ROOT / "state.json").exists():
        state = load_state()
        assert state["run_id"] == args.namespace
    else:
        observed = datetime.now(timezone.utc).isoformat()
        state = {
            "run_id": args.namespace,
            "observed_at": observed,
            "customers": [],
            "scope": "New clean synthetic tenants; public ingestion and generation only; equivalent paired small workloads, not a repeat of the historical campaign.",
        }
        engine = admin_engine()
        try:
            for slug, name, _, _ in PROFILES:
                tenant = "pilot-" + args.namespace + "-" + slug
                with engine.connect() as c:
                    assert not c.execute(
                        text("SELECT 1 FROM platform.tenant WHERE tenant_id=:t"), {"t": tenant}
                    ).first(), "Namespace already exists without evidence"
                principal, version = provision(engine, tenant, "catalog")
                with engine.begin() as c:
                    c.execute(
                        text(
                            "INSERT INTO platform.source_search_policy(tenant_id,source_id,admitted,reason) VALUES(:t,'catalog',true,'focused synthetic performance qualification')"
                        ),
                        {"t": tenant},
                    )
                state["customers"].append(
                    {
                        "slug": slug,
                        "name": name,
                        "tenant": tenant,
                        "source": "catalog",
                        "principal": principal,
                        "credential_version": version,
                        "observed_at": observed,
                        "serving_version": 1,
                    }
                )
            save("state.json", state)
        finally:
            engine.dispose()
    # Independent public sources may prepare concurrently; no search load runs.
    with ThreadPoolExecutor(3) as pool:
        jobs = [
            pool.submit(ingest, c, i)
            for i, c in enumerate(state["customers"])
            if "ingestion" not in c
        ]
        for job in jobs:
            job.result()
            save("state.json", state)
    for i, customer in enumerate(state["customers"]):
        if "1" not in customer.get("generations", {}):
            generation(customer, 1, [(2, 10, 5), (1, 10, 3), (2, 9, 6)][i])
            save("state.json", state)
    assert all(len(c["expected"]) == 500 for c in state["customers"])
    state["catalog_stage_count"] = 500
    state["preparation_complete"] = True
    save("state.json", state)
    print({"prepared": 500, "tenants": [c["tenant"] for c in state["customers"]]}, flush=True)


if __name__ == "__main__":
    main()
