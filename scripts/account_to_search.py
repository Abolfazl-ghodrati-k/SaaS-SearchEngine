"""Run the local mock-payment signup-to-search journey using HTTP endpoints only.

Requires the API and ordinary projection/indexing/automatic-indexing workers.
Use AUTH_MOCK_DELIVERY_ENABLED=true and MOCK_PAYMENTS_ENABLED=true locally.
"""

import argparse
import json
import os
import secrets
import time
from datetime import datetime, timezone
from uuid import uuid4

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default=f"walkthrough-{uuid4()}@example.test")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    password = os.environ.get("ACCOUNT_FLOW_PASSWORD") or secrets.token_urlsafe(24)
    with httpx.Client(base_url=args.base_url, timeout=15, trust_env=False) as client:

        def api(method: str, path: str, **kwargs):
            response = client.request(method, path, **kwargs)
            if response.is_error:
                raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
            return response.json() if response.content else None

        signup = api(
            "POST",
            "/v1/auth/signup",
            json={
                "email": args.email,
                "password": password,
                "display_name": "Local API walkthrough",
            },
        )
        token = signup["verification"].get("mock_token")
        if not token:
            raise RuntimeError(
                "This walkthrough requires local mock email delivery and a fresh email address."
            )
        api("POST", "/v1/auth/email/verify", json={"token": token})
        login = api("POST", "/v1/auth/login", json={"email": args.email, "password": password})
        client.headers["Authorization"] = "Bearer " + login["access_token"]
        account = login["account"]
        agreement = api("GET", "/v1/agreements/current")
        api(
            "POST",
            "/v1/contracts",
            json={
                "version": agreement["version"],
                "digest": agreement["digest"],
                "legal_name": "Local API walkthrough",
                "accepted": True,
            },
        )
        payment = api(
            "POST", "/v1/payments", json={"amount_rial": 1000, "idempotency_key": str(uuid4())}
        )
        paid = api("POST", f"/v1/payments/{payment['payment_id']}/mock-confirm")
        # Confirmation is safe to repeat after a lost payment response.
        same = api("POST", f"/v1/payments/{payment['payment_id']}/mock-confirm")
        if paid["receipt"] != same["receipt"]:
            raise RuntimeError("Payment confirmation did not return the original receipt")
        item_id = "walkthrough-tea-" + str(uuid4())
        mutation = {
            "schema_version": "1.0",
            "source_id": account["source_id"],
            "entity": {"type": "item", "id": item_id},
            "domain": "metadata",
            "operation": "create",
            "event_id": str(uuid4()),
            "authority_generation": 1,
            "scope_epoch": 1,
            "ordering": {
                "mode": "platform_cas",
                "expected_head_revision": 0,
                "expected_domain_revision": 0,
            },
            "payload": {"title": "Saffron tea"},
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        accepted = api("POST", "/v1/canonical/mutations", json=mutation)
        mutation.update(
            event_id=str(uuid4()),
            operation="set_visibility",
            domain="lifecycle",
            incarnation=accepted["entity"]["incarnation"],
            payload={"active": True},
            ordering={
                "mode": "platform_cas",
                "expected_head_revision": accepted["result"]["head_revision"],
                "expected_domain_revision": 1,
            },
        )
        api("POST", "/v1/canonical/mutations", json=mutation)
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            status = api("GET", "/v1/catalog/search-status")
            if status["status"] == "needs_attention":
                raise RuntimeError("Automatic indexing needs attention: " + json.dumps(status))
            if status["status"] == "ready":
                break
            time.sleep(1)
        else:
            raise RuntimeError("Timed out waiting for the ordinary automatic-indexing workers")
        search = {"q": "Saffron", "size": 20}
        price = api(
            "POST", "/v1/billing/quote", json={"route": "POST /v1/search", "request": search}
        )
        before = api("GET", "/v1/wallet")["balance_rial"]
        search_headers = {"Idempotency-Key": str(uuid4())}
        found = api("POST", "/v1/search", json=search, headers=search_headers)
        repeated = api("POST", "/v1/search", json=search, headers=search_headers)
        after = api("GET", "/v1/wallet")["balance_rial"]
        if found != repeated or before - after != price["total_rial"]:
            raise RuntimeError("Search replay or wallet accounting did not match the quote")
        if item_id not in {item["item_id"] for item in found["items"]}:
            raise RuntimeError("Published item was not returned by search")
        print(
            json.dumps(
                {
                    "email": args.email,
                    "tenant_id": account["tenant_id"],
                    "payment_receipt": paid["receipt"],
                    "search_cost_rial": price["total_rial"],
                    "wallet_balance_rial": after,
                    "items": found["items"],
                    "retry_charged_again": False,
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
