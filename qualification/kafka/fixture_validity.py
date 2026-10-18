"""Freeze and apply synthetic fixture validity renewal through supported bulk CAS.

Prepare reads canonical data only. Apply uses authenticated public bulk APIs;
there are no direct database mutations, rewritten receipts, or changed prices.
Frozen operation IDs and payloads survive lost responses and process restarts.
"""

import argparse
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

from search_platform.configuration.settings import Settings
from search_platform.contracts.catalog import CatalogMutation
from search_platform.indexing.document import canonical_json
from search_platform.infrastructure.local_provision import issue_token

SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def renewal(row, kind, scope, customer, label, expiry):
    """Freeze only validity fields with the exact existing CAS authority/head."""
    fields = (
        ("verified_until",) if kind == "inventory" else ("valid_until", "commercial_verified_until")
    )
    changes = {k: expiry for k in fields}
    event = (
        "validity-"
        + hashlib.sha256(
            f"{label}:{customer['tenant']}:{kind}:{row['entity_id']}".encode()
        ).hexdigest()
    )
    mutation = CatalogMutation.model_validate(
        {
            "event_id": event,
            "source_id": customer["source"],
            "entity_type": kind,
            "entity_id": row["entity_id"],
            "operation": "patch",
            "incarnation": str(row["incarnation"]),
            "expected_head_revision": row["head_revision"],
            "authority_generation": scope["authority_generation"],
            "scope_epoch": scope["scope_epoch"],
            "changes": changes,
            "field_mask": list(fields),
        }
    )
    return mutation.model_dump(mode="json")


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def prepare(state_path, output, label):
    state = json.loads(state_path.read_text())
    customers = state["customers"]
    tenants = [c["tenant"] for c in customers]
    count = state["catalog_stage_count"]
    if count not in (500, 5000, 50000) or len(set(tenants)) != 3 or len(tenants) != 3:
        raise ValueError("Expected a declared three-customer dataset")
    if any(not t.startswith("pilot-" + state["run_id"] + "-") for t in tenants):
        raise ValueError("Dataset ownership mismatch")
    output.mkdir(parents=True, exist_ok=False)
    output.chmod(0o700)
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(days=7)).isoformat()
    report = {
        "label": label,
        "run_id": state["run_id"],
        "count": count,
        "prepared_utc": now.isoformat(),
        "helper_source_sha256": SOURCE_SHA256,
        "valid_until": expiry,
        "state_sha256": hashlib.sha256(state_path.read_bytes()).hexdigest(),
        "scope": "Only synthetic validity fields; prices, stock states, identities and query definitions preserved",
        "complete": False,
        "customers": [],
    }
    engine = create_engine(os.environ["TEST_ADMIN_URL"], pool_size=1, max_overflow=0)
    try:
        for number, customer in enumerate(customers):
            if len(customer["expected"]) != count:
                raise ValueError("Fixture expected cardinality differs")
            current = {
                k: customer[k]
                for k in ("tenant", "source", "principal", "credential_version", "slug")
            }
            current["operations"] = []
            with (
                engine.connect().execution_options(isolation_level="REPEATABLE READ") as c,
                c.begin(),
            ):
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout='120s'"))
                scope = (
                    c.execute(
                        text("""SELECT authority_generation,scope_epoch,lifecycle_allowed
                  FROM platform.ownership_scope WHERE tenant_id=:t AND source_id=:s
                    AND entity_type='item' AND domain='metadata'"""),
                        {"t": customer["tenant"], "s": customer["source"]},
                    )
                    .mappings()
                    .one()
                )
                if not scope["lifecycle_allowed"]:
                    raise ValueError("Synthetic source no longer owns mutation authority")
                modes = c.execute(
                    text("""SELECT entity_type,mode FROM platform.catalog_ordering
                  WHERE tenant_id=:t AND source_id=:s AND entity_type IN ('offer','inventory')"""),
                    {"t": customer["tenant"], "s": customer["source"]},
                ).all()
                if any(row.mode != "platform_cas" for row in modes):
                    raise ValueError("This fixture renewal requires existing CAS ordering")
                for kind in ("inventory", "offer"):
                    joins = (
                        (
                            "JOIN platform.catalog_offer o ON o.tenant_id=i.tenant_id AND o.source_id=i.source_id "
                            "AND o.inventory->>'id'=i.entity_id AND o.inventory->>'incarnation'=i.incarnation::text"
                        )
                        if kind == "inventory"
                        else "JOIN platform.catalog_offer o ON o.tenant_id=i.tenant_id AND o.source_id=i.source_id AND o.entity_id=i.entity_id"
                    )
                    rows = (
                        c.execution_options(yield_per=100)
                        .execute(
                            text(f"""SELECT DISTINCT i.entity_id,i.incarnation,i.head_revision,to_jsonb(b) AS body
                      FROM platform.catalog_identity i JOIN platform.catalog_{kind} b
                        USING(tenant_id,source_id,entity_type,entity_id)
                      {joins}
                      JOIN platform.canonical_item p ON p.tenant_id=o.tenant_id
                        AND p.placement_bucket=(SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t)
                        AND p.source_id=i.source_id AND p.item_id=o.item_id_lookup
                        AND p.incarnation::text=o.item_incarnation_lookup AND p.lifecycle='active'
                      WHERE i.tenant_id=:t AND i.source_id=:s AND i.entity_type=:kind AND i.lifecycle='active'
                        AND p.item_id=ANY(CAST(:expected AS text[])) ORDER BY i.entity_id"""),
                            {
                                "t": customer["tenant"],
                                "s": customer["source"],
                                "kind": kind,
                                "expected": sorted(customer["expected"]),
                            },
                        )
                        .mappings()
                    )
                    pending, total, operation_number = [], 0, 0

                    def freeze():
                        nonlocal pending, operation_number
                        if not pending:
                            return
                        operation = f"kafka-validity-{label}-{number}-{kind}-{operation_number}"
                        payload = ("\n".join(canonical_json(v) for v in pending) + "\n").encode()
                        filename = operation + ".ndjson"
                        (output / filename).write_bytes(payload)
                        current["operations"].append(
                            {
                                "id": operation,
                                "file": filename,
                                "sha256": hashlib.sha256(payload).hexdigest(),
                                "records": len(pending),
                                "chunks": math.ceil(len(pending) / 100),
                                "kind": kind,
                            }
                        )
                        pending, operation_number = [], operation_number + 1

                    for row in rows:
                        total += 1
                        fields = (
                            ("verified_until",)
                            if kind == "inventory"
                            else ("valid_until", "commercial_verified_until")
                        )
                        if all(
                            row["body"].get(k) is not None
                            and datetime.fromisoformat(row["body"][k]) > now + timedelta(days=2)
                            for k in fields
                        ):
                            continue
                        pending.append(renewal(row, kind, scope, customer, label, expiry))
                        if len(pending) == 5000:
                            freeze()
                    freeze()
                    if total != count:
                        raise ValueError(f"{kind} fixture association count differs: {total}")
            report["customers"].append(current)
            save(output / "manifest.json", report)
        report["complete"] = True
        save(output / "manifest.json", report)
    finally:
        engine.dispose()


def apply(output):
    manifest = json.loads((output / "manifest.json").read_text())
    tenants = [c["tenant"] for c in manifest["customers"]]
    if (
        len(tenants) != 3
        or len(set(tenants)) != 3
        or any(not tenant.startswith("pilot-" + manifest["run_id"] + "-") for tenant in tenants)
    ):
        raise ValueError("Frozen dataset ownership differs")
    if not manifest["complete"] or datetime.fromisoformat(manifest["valid_until"]) <= datetime.now(
        timezone.utc
    ) + timedelta(days=2):
        raise ValueError("Frozen preparation is incomplete or its validity window is too old")
    report_path = output / "application.json"
    report = (
        json.loads(report_path.read_text())
        if report_path.exists()
        else {"completed_operations": [], "qualified": False}
    )
    settings = Settings()
    for customer in manifest["customers"]:
        bearer = issue_token(
            settings,
            customer["tenant"],
            customer["source"],
            customer["principal"],
            customer["credential_version"],
        )
        with httpx.Client(
            base_url=os.environ["PILOT_BASE_URL"],
            headers={"Authorization": "Bearer " + bearer},
            timeout=60,
            trust_env=False,
        ) as client:

            def request(method, path, body=None, statuses=(200,)):
                # Refresh the short-lived token with the same principal/version;
                # authoritative credential revocation still fails closed.
                client.headers["Authorization"] = "Bearer " + issue_token(
                    settings,
                    customer["tenant"],
                    customer["source"],
                    customer["principal"],
                    customer["credential_version"],
                )
                for attempt in range(4):
                    try:
                        response = client.request(method, path, json=body)
                        break
                    except httpx.TransportError:
                        if attempt == 3:
                            raise
                        time.sleep(1)
                if response.status_code not in statuses:
                    raise RuntimeError(
                        f"Bulk API rejected {method} {path}: HTTP{response.status_code}"
                    )
                return response.json()

            for operation in customer["operations"]:
                payload = (output / operation["file"]).read_bytes()
                if hashlib.sha256(payload).hexdigest() != operation["sha256"]:
                    raise ValueError("Frozen mutation payload changed")
                path = "/v1/canonical/bulk-operations/" + operation["id"]
                status = request("GET", path, statuses=(200, 404))
                if "error" in status:
                    status = request(
                        "POST",
                        "/v1/canonical/bulk-operations",
                        {
                            "operation_id": operation["id"],
                            "expected_chunks": operation["chunks"],
                            "expected_records": operation["records"],
                        },
                        statuses=(201,),
                    )
                if status["state"] == "receiving":
                    records = [json.loads(line) for line in payload.splitlines()]
                    for ordinal in range(operation["chunks"]):
                        request(
                            "PUT",
                            path + "/records/" + str(ordinal),
                            {"records": records[ordinal * 100 : (ordinal + 1) * 100]},
                        )
                    status = request("POST", path + "/actions/validate")
                if status["state"] == "validated":
                    status = request("POST", path + "/actions/commit")
                deadline = time.monotonic() + 3600
                while status["state"] not in ("completed", "failed", "aborted"):
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            "Supported bulk worker has not completed the frozen operation"
                        )
                    time.sleep(2)
                    status = request("GET", path)
                if (
                    status["state"] != "completed"
                    or status["rejected"]
                    or status["accepted"] != operation["records"]
                ):
                    raise RuntimeError(
                        "Bulk outcome requires inspection; never replace the frozen CAS payload"
                    )
                if operation["id"] not in report["completed_operations"]:
                    report["completed_operations"].append(operation["id"])
                report["last_status"] = status
                save(report_path, report)
                print(
                    json.dumps(
                        {
                            "tenant": customer["tenant"],
                            "operation": operation["id"],
                            "accepted": status["accepted"],
                        }
                    ),
                    flush=True,
                )
    report.update(
        submission_complete=True,
        qualified=False,
        qualification="Await Kafka/projection/visibility and independent fresh convergence",
    )
    save(report_path, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "apply"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label")
    args = parser.parse_args()
    if args.command == "prepare":
        if (
            args.state is None
            or args.label is None
            or not re.fullmatch(r"[A-Za-z0-9-]{1,48}", args.label)
        ):
            parser.error("prepare requires a state and a unique 1..48 character label")
        prepare(args.state, args.output, args.label)
    else:
        apply(args.output)


if __name__ == "__main__":
    main()
