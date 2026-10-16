"""HTTP evidence, private credential issuance, and bounded readiness checks."""

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import issue_token

ROOT = Path(os.environ.get("PILOT_EVIDENCE_ROOT", "/evidence"))
LOCK = threading.Lock()


def save(name: str, data: object) -> None:
    path = ROOT / name
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    temporary.replace(path)


def load_state() -> dict:
    return json.loads((ROOT / "state.json").read_text())


def admin_engine():
    return create_engine(os.environ["TEST_ADMIN_URL"], pool_size=2, max_overflow=0)


def token(customer: dict) -> str:
    return issue_token(
        Settings(),
        customer["tenant"],
        customer["source"],
        customer["principal"],
        customer["credential_version"],
    )


def transcript(record: dict) -> None:
    record["at"] = datetime.now(timezone.utc).isoformat()
    with LOCK, (ROOT / "http.jsonl").open("a") as output:
        output.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


class API:
    def __init__(self, customer: dict):
        self.customer = customer
        self.client = httpx.Client(
            base_url=os.environ.get("PILOT_BASE_URL", "http://api:8000"),
            timeout=15,
            trust_env=False,
        )

    def request(self, method: str, path: str, body=None, *, statuses=(200,), bearer=None, key=None):
        headers = {
            "Authorization": "Bearer " + (token(self.customer) if bearer is None else bearer)
        }
        if key:
            headers["Idempotency-Key"] = key
        start = time.perf_counter()
        # A lost response may follow a committed mutation: replay the exact body
        # and identity, never synthesize a new event. Retain transport failures.
        for attempt in range(4):
            try:
                response = self.client.request(method, path, json=body, headers=headers)
                break
            except (httpx.ConnectError, httpx.ReadError) as exc:
                transcript(
                    {
                        "tenant": self.customer["tenant"],
                        "method": method,
                        "path": path,
                        "transport_error": type(exc).__name__,
                        "retry": attempt,
                    }
                )
                if attempt == 3:
                    raise
                time.sleep(2**attempt)
        value = response.json() if response.content else {}
        transcript(
            {
                "tenant": self.customer["tenant"],
                "method": method,
                "path": path,
                "body": body,
                "status": response.status_code,
                "latency_ms": (time.perf_counter() - start) * 1000,
                "response": value,
            }
        )
        if response.status_code not in statuses:
            raise AssertionError(f"{method} {path}: {response.status_code} {value}")
        return value

    def post(self, path, body, *, key=None, statuses=(200, 201, 202)):
        return self.request("POST", path, body, key=key, statuses=statuses)

    def get(self, path):
        return self.request("GET", path)

    def poll(self, path, status, *, deadline=1200):
        until = time.monotonic() + deadline
        while time.monotonic() < until:
            value = self.get(path)
            if value["status"] == status:
                return value
            if value["status"] in ("failed", "invalidated", "cancelled"):
                raise AssertionError(value)
            time.sleep(2)
        raise TimeoutError(f"Readiness deadline: {path}: {value}")

    def search(self, query):
        value = self.post("/v1/search", query, statuses=(200,))
        self.assert_items(value)
        return value

    def assert_items(self, value):
        expected = self.customer["expected"]
        identifiers = [item["item_id"] for item in value["items"]]
        assert len(identifiers) == len(set(identifiers)), value
        for item in value["items"]:
            assert expected.get(item["item_id"]) == item["title"], (self.customer["tenant"], item)


def ranks(value):
    return [item["item_id"] for item in value["items"]]
