"""Restart only the owned development coordinator during an API-requested rollout."""

import json
import subprocess
from uuid import uuid4

from verify import PRIVATE, call, wait_rollout

private = json.loads((PRIVATE / "verification-accounts.json").read_text())["a"]
account = call(
    "POST", "/v1/auth/login", json={"email": private["email"], "password": private["password"]}
)
token = account["access_token"]
active = call("GET", "/v1/search-configuration", token=token)["active"]
raw = active["configuration"]
allowed = {
    "name",
    "path",
    "type",
    "searchable",
    "weight",
    "filterable",
    "facetable",
    "facet_bucket_limit",
    "sortable",
    "attribute_key",
    "attribute_unit",
    "attribute_scale",
}
candidate = {
    k: v
    for k, v in raw.items()
    if k
    in {
        "schema_version",
        "registry_id",
        "revision",
        "surface",
        "fields",
        "pagination",
        "replicas",
        "grouping",
    }
    and v is not None
}
candidate["fields"] = [
    {k: v for k, v in f.items() if k in allowed and v is not None} for f in raw["fields"]
]
candidate["revision"] += 1
next(f for f in candidate["fields"] if f["path"] == "title")["weight"] = 4
call(
    "POST",
    f"/v1/lexical-registries/{raw['registry_id']}/revisions",
    201,
    token=token,
    json={
        "publication_id": str(uuid4()),
        "expected_head_revision": raw["revision"],
        "candidate": candidate,
    },
)
request = {
    "rollout_id": str(uuid4()),
    "registry_id": raw["registry_id"],
    "registry_revision": candidate["revision"],
    "facets": active["facets"],
}
created = call("POST", "/v1/search-configuration/rollouts", 202, token=token, json=request)
subprocess.run(
    [
        "docker",
        "compose",
        "-p",
        "jooya-customer-workflows",
        "-f",
        str(PRIVATE / "compose.yaml"),
        "restart",
        "automatic",
    ],
    check=True,
    capture_output=True,
)
replayed = call("POST", "/v1/search-configuration/rollouts", 202, token=token, json=request)
assert replayed["rollout_id"] == created["rollout_id"]
wait_rollout(token)
new = call("GET", "/v1/search-configuration", token=token)["active"]
assert new["configuration"]["revision"] == candidate["revision"]
assert new["generation_id"] != active["generation_id"]
(PRIVATE / "restart-verification.json").write_text(
    json.dumps(
        {"passed": True, "revision": candidate["revision"], "rollout_id": request["rollout_id"]}
    )
)
print("PASS: same deployment resumed after owned coordinator restart")
