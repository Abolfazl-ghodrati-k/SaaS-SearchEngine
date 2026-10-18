"""Resumable public managed shadow construction using the current exact compilation.

Build/ready never activate. Activation requires complete fresh shadow convergence
evidence and still passes the existing authoritative lifecycle fencing APIs.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import create_engine, text

from search_platform.indexing.document import index_name


def active(engine, tenant):
    with engine.begin() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))
        row = dict(
            c.execute(
                text(
                    "SELECT * FROM platform.search_generation WHERE tenant_id=:t AND state='active'"
                ),
                {"t": tenant},
            )
            .mappings()
            .one()
        )
        return json.loads(json.dumps(row, default=str))


def binding(generation):
    return tuple(
        str(generation[k])
        for k in ("generation_id", "version", "epoch", "compiled_semantic_digest")
    )


def record_active(customer, current, label):
    version = str(customer["serving_version"])
    if (
        customer["generations"][version]["construction"]["generation_id"]
        != current["generation"]["generation_id"]
    ):
        customer.setdefault("prior_shadow_generations", {}).setdefault(
            label, customer["generations"][version]
        )
        customer["generations"][version] = {
            **customer["generations"][version],
            "path": current["path"],
            "construction": current["generation"],
            "stages": current["stages"],
        }


def build_candidate(api, source, current, deadline):
    """Construct an exact-profile candidate through the managed public API."""
    registry = "/v1/lexical-registries/" + quote(source["registry_id"], safe="")
    activation = registry + "/activation-intents/" + current["activation_id"]
    path = activation + "/generation-plans/" + current["plan_id"] + "/generation"
    api.post(
        "/v1/serving-baselines",
        {
            "baseline_id": current["baseline_id"],
            "generation_id": source["generation_id"],
            "generation_version": source["version"],
            "generation_epoch": source["epoch"],
        },
    )
    # Reuse exact registered semantics; publishing an identical
    # registry revision is intentionally rejected by the platform.
    api.post(
        registry + "/activation-intents",
        {
            "activation_id": current["activation_id"],
            "registry_revision": source["target_registry_revision"],
        },
    )
    api.post(
        activation + "/serving-compatibility-analyses",
        {
            "analysis_id": current["analysis_id"],
            "baseline_id": current["baseline_id"],
            "compilation_id": source["compilation_id"],
        },
    )
    api.post(
        activation + "/generation-plans",
        {
            "plan_id": current["plan_id"],
            "compatibility_analysis_id": current["analysis_id"],
        },
    )
    current["generation"] = api.post(path, {})
    if current["generation"]["compiled_semantic_digest"] != source["compiled_semantic_digest"]:
        raise ValueError("Replacement changed the compiled search contract")
    api.post(path + "/compiled-index", {}, key=current["plan_id"])
    current["stages"]["compiled-index"] = api.poll(
        path + "/compiled-index", "completed", deadline=deadline
    )
    current["stages"]["rebuild"] = api.post(path + "/rebuild", {}, key=current["plan_id"])
    current["path"] = path
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("build", "ready", "activate"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label")
    parser.add_argument("--convergence", type=Path)
    parser.add_argument("--deadline", type=int, default=7200)
    args = parser.parse_args()
    if not 60 <= args.deadline <= 21600:
        parser.error("Lifecycle polling deadline must be 60..21600 seconds")
    manifest_path = args.output / "shadow.json"
    if not manifest_path.exists():
        if (
            args.phase != "build"
            or args.state is None
            or args.label is None
            or not re.fullmatch(r"[A-Za-z0-9-]{1,40}", args.label)
        ):
            parser.error("Initial build requires state and a unique 1..40 character label")
        state = json.loads(args.state.read_text())
        tenants = [c["tenant"] for c in state["customers"]]
        if (
            len(tenants) != 3
            or len(set(tenants)) != 3
            or any(not t.startswith("pilot-" + state["run_id"] + "-") for t in tenants)
        ):
            raise ValueError("Expected exactly three owned fixture customers")
        args.output.mkdir(parents=True, exist_ok=False)
        args.output.chmod(0o700)
        (args.output / "state.json").write_bytes(args.state.read_bytes())
        manifest = {
            "label": args.label,
            "run_id": state["run_id"],
            "count": state["catalog_stage_count"],
            "normal_cutover": False,
            "customers": [],
        }
    else:
        manifest = json.loads(manifest_path.read_text())
        state = json.loads((args.output / "state.json").read_text())
    os.environ["PILOT_EVIDENCE_ROOT"] = str(args.output)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pilot"))
    from common import API, save

    proof = json.loads(args.convergence.read_text()) if args.convergence else None
    if args.phase == "activate":
        if (
            proof is None
            or not proof.get("qualified")
            or proof.get("generation_selection") != "explicit_owned_shadow"
        ):
            raise ValueError("Activation requires complete fresh owned-shadow convergence evidence")
        expected = {c["tenant"]: c["generation"]["generation_id"] for c in manifest["customers"]}
        observed = {c["tenant"]: c["generation"] for c in proof["tenants"] if c["converged"]}
        if len(expected) != 3 or observed != expected:
            raise ValueError("Convergence evidence targets differ from this shadow manifest")
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    try:
        for customer in state["customers"]:
            current = next(
                (c for c in manifest["customers"] if c["tenant"] == customer["tenant"]), None
            )
            if current is None:
                source = active(engine, customer["tenant"])
                if source["generation_plan_id"] is None or source["physical_index"] != index_name(
                    UUID(str(source["generation_id"]))
                ):
                    raise ValueError("An owned managed active source is required")
                label = "kafka-shadow-" + manifest["label"]
                current = {
                    "tenant": customer["tenant"],
                    "source": source,
                    "baseline_id": label + "-baseline",
                    "activation_id": label + "-activation",
                    "analysis_id": label + "-analysis",
                    "plan_id": label + "-plan",
                    "stages": {},
                }
                manifest["customers"].append(current)
                save("shadow.json", manifest)
            source = current["source"]
            selected = active(engine, customer["tenant"])
            if binding(selected) != binding(source):
                if (
                    current.get("generation", {}).get("generation_id")
                    == str(selected["generation_id"])
                    and selected["compiled_semantic_digest"] == source["compiled_semantic_digest"]
                ):
                    api = API(customer)
                    try:
                        result = api.get(current["path"] + "/activation")
                        if result["status"] != "active" or result["generation_id"] != str(
                            selected["generation_id"]
                        ):
                            raise ValueError(
                                "Active target has no matching managed activation proof"
                            )
                        current["stages"]["activation"] = result
                        record_active(customer, current, manifest["label"])
                        save("state.json", state)
                        save("shadow.json", manifest)
                    finally:
                        api.client.close()
                    continue
                raise ValueError(
                    "Serving source changed; preserve this candidate and recapture authority"
                )
            api = API(customer)
            try:
                registry = "/v1/lexical-registries/" + quote(source["registry_id"], safe="")
                activation = registry + "/activation-intents/" + current["activation_id"]
                path = activation + "/generation-plans/" + current["plan_id"] + "/generation"
                if args.phase == "build":
                    build_candidate(api, source, current, args.deadline)
                    save("shadow.json", manifest)
                elif args.phase == "ready":
                    if "generation" not in current:
                        raise ValueError("Complete shadow construction first")
                    for operation, finished in (
                        ("rebuild", "rebuilt"),
                        ("catch-up", "caught_up"),
                        ("validation", "validated"),
                    ):
                        api.post(path + "/" + operation, {}, key=current["plan_id"])
                        current["stages"][operation] = api.poll(
                            path + "/" + operation, finished, deadline=args.deadline
                        )
                        save("shadow.json", manifest)
                        print(
                            json.dumps(
                                {
                                    "tenant": customer["tenant"],
                                    "stage": operation,
                                    "status": finished,
                                }
                            ),
                            flush=True,
                        )
                else:
                    if current["stages"].get("validation", {}).get("status") != "validated":
                        raise ValueError("Current managed validation is required")
                    api.post(path + "/activation", {}, key=current["plan_id"])
                    current["stages"]["activation"] = api.poll(
                        path + "/activation", "active", deadline=args.deadline
                    )
                    # Update only the private working state. Keep original reports
                    # and the prior physical-generation representation preserved.
                    record_active(customer, current, manifest["label"])
                    save("state.json", state)
                    save("shadow.json", manifest)
            finally:
                api.client.close()
        if (
            all("generation" in c for c in manifest["customers"])
            and len(manifest["customers"]) == 3
        ):
            save(
                "generation-map.json",
                {c["tenant"]: c["generation"]["generation_id"] for c in manifest["customers"]},
            )
        manifest["last_completed_phase"] = args.phase
        save("shadow.json", manifest)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
