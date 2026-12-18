"""Build owned diagnostic cohorts through HTTP and real durable worker handlers.

The runner supplies an empty disposable database already migrated to the current
schema, app/admin/worker URLs in its private environment, and a setup API with
API_ROLE=all. This tool never migrates, truncates, deletes indexes, or stops Docker.
Public output contains reproducible fixture metadata; credentials stay in a
separate mode-0600 file outside evidence. Incomplete builds remain identifiable.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import jwt
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from search_platform.accounts.pricing import AGREEMENT_DIGEST, AGREEMENT_VERSION
from search_platform.catalog import worker as catalog_worker
from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.indexing import catchup, plan_activation, rebuild, validation, visibility
from search_platform.indexing import store as index_store
from search_platform.infrastructure.database import SCHEMA_REVISION
from search_platform.infrastructure.local_provision import issue_token, provision
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim

ROOT = Path(__file__).resolve().parents[1]
RUN_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{3,39}\Z")


def validate_options(args: argparse.Namespace) -> None:
    if not RUN_PATTERN.fullmatch(args.run_id):
        raise ValueError("run-id must contain 4..40 lowercase letters, digits or hyphens")
    if not 3 <= args.products <= 500 or not 1 <= args.offers <= 8:
        raise ValueError("Fixture needs 3..500 products and 1..8 offers per product")
    if not 1 <= args.tenants_per_cohort <= 3 or not 30 <= args.deadline_seconds <= 7200:
        raise ValueError("Use 1..3 tenants per cohort and a 30..7200 second deadline")
    if args.private.resolve().is_relative_to(args.output.resolve().parent) or any(
        "evidence" in part.lower() for part in args.private.resolve().parts
    ):
        raise ValueError("Private credentials must be outside the evidence/output directory")
    if args.output.exists() or args.private.exists():
        raise ValueError("Use new output paths; retained evidence must not be overwritten")
    if not args.owned_database.startswith(("diag_", "p2_diag_", "p2-diagnostic-")):
        raise ValueError("Expected an explicitly named disposable diagnostic database")
    parsed = urlsplit(args.setup_url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise ValueError("setup-url must be a credential-free HTTP(S) origin")


def write_json(path: Path, value: Any, *, private: bool, initial: bool = False) -> None:
    """Atomic publication, with private permissions from the first created byte."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700 if private else 0o755)
    if private:
        if path.parent.is_symlink():
            raise ValueError("Private output directory must not be a symlink")
        if path.parent.stat().st_mode & 0o077:
            raise ValueError("Use a dedicated private output directory with mode 0700")
    if initial:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600 if private else 0o644)
        with os.fdopen(fd, "w") as file:
            json.dump(value, file, indent=2, ensure_ascii=False)
        return
    fd, name = tempfile.mkstemp(prefix=".fixture-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600 if private else 0o644)
        with os.fdopen(fd, "w") as file:
            json.dump(value, file, indent=2, ensure_ascii=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fixture_products(run_id: str, count: int) -> list[dict[str, Any]]:
    """Identical distributions per tenant, without fabricating engine documents."""
    shared = f"MODEL-{run_id.upper()}-SHARED"
    return [
        {
            "item_id": f"{run_id}-product-{i:04d}",
            "title": f"shared diagnostic item {i}"
            if i < max(3, count // 5)
            else f"unique item {i}",
            "brand": f"{run_id}-brand-{i % min(20, count):02d}",
            "identifiers": [f"SKU-{run_id.upper()}-{i:04d}"]
            + ([shared] if i < max(2, count // 10) else []),
        }
        for i in range(count)
    ]


class Api:
    def __init__(self, client: httpx.Client, settings: Settings, deadline: float):
        self.client, self.settings, self.deadline = client, settings, deadline

    def check_deadline(self) -> None:
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Fixture deadline exceeded; owned partial resources are in manifest")

    def refresh(self, credential: dict[str, Any]) -> None:
        token = credential.get("access_token")
        if token:
            claims = jwt.decode(token, options={"verify_signature": False})
            if claims.get("exp", 0) > time.time() + 90:
                return
        if credential["credential_kind"] == "operator":
            credential["access_token"] = issue_token(
                self.settings,
                credential["tenant_id"],
                credential["source_id"],
                credential["principal_id"],
                credential["credential_version"],
            )
            return
        result = self.request(
            "POST", "/v1/auth/refresh", {"refresh_token": credential["refresh_token"]}
        )
        if result["account"]["tenant_id"] != credential["tenant_id"]:
            raise ValueError("Refreshed credential changed owner")
        credential.update(
            access_token=result["access_token"], refresh_token=result["refresh_token"]
        )

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        credential: dict[str, Any] | None = None,
        *,
        key: str | None = None,
    ) -> dict[str, Any]:
        self.check_deadline()
        headers = {}
        if credential is not None:
            self.refresh(credential)
            headers["Authorization"] = "Bearer " + credential["access_token"]
        if key:
            headers["Idempotency-Key"] = key
        response = self.client.request(
            method,
            path,
            json=payload,
            headers=headers,
            timeout=min(30.0, max(0.1, self.deadline - time.monotonic())),
        )
        if response.status_code not in (200, 201, 202):
            # Error bodies may echo private inputs; publish status/code only.
            code = response.json().get("error", {}).get("code", "UNSPECIFIED")
            raise RuntimeError(f"{method} {path}: HTTP {response.status_code}, code {code}")
        return response.json()


def family(api: Api, cred: dict[str, Any], kind: str, identifier: str, payload: dict) -> dict:
    base = {
        "source_id": cred["source_id"],
        "entity_type": kind,
        "entity_id": identifier,
        "authority_generation": 1,
        "scope_epoch": 1,
    }
    created = api.request(
        "POST",
        "/v1/catalog/mutations",
        {
            **base,
            "event_id": f"create-{identifier}",
            "operation": "create",
            "expected_head_revision": 0,
            "payload": {"type": kind, **payload},
        },
        cred,
    )
    api.request(
        "POST",
        "/v1/catalog/mutations",
        {
            **base,
            "event_id": f"publish-{identifier}",
            "operation": "set_visibility",
            "incarnation": created["incarnation"],
            "expected_head_revision": created["head_revision"],
            "active": True,
        },
        cred,
    )
    return {"id": identifier, "incarnation": created["incarnation"]}


def ingest(
    api: Api,
    cred: dict,
    run_id: str,
    products: list[dict],
    offers: int,
    *,
    catalogs: dict[str, dict] | None = None,
    brands: dict[str, dict] | None = None,
) -> None:
    observed = datetime.now(timezone.utc)
    until = (observed + timedelta(days=2)).isoformat()
    if brands is None:
        brands = {
            name: family(api, cred, "brand", name, {"name": name})
            for name in sorted({product["brand"] for product in products})
        }
    inventories = [
        family(
            api,
            cred,
            "inventory",
            f"{run_id}-inventory-{j}",
            {
                "seller_id": f"seller-{j}",
                "stock_state": "in_stock",
                "quantity": "5",
                "unit": "each",
                "verified_until": until,
            },
        )
        for j in range(offers)
    ]
    for product in products:
        identifier = product["item_id"]
        accepted = api.request(
            "POST",
            "/v1/canonical/mutations",
            {
                "schema_version": "1.0",
                "event_id": f"create-{identifier}",
                "source_id": cred["source_id"],
                "entity": {"type": "item", "id": identifier},
                "domain": "metadata",
                "operation": "create",
                "authority_generation": 1,
                "scope_epoch": 1,
                "ordering": {
                    "mode": "platform_cas",
                    "expected_head_revision": 0,
                    "expected_domain_revision": 0,
                },
                "observed_at": observed.isoformat(),
                "payload": {
                    "title": product["title"],
                    "catalog": {
                        "brand": brands[product["brand"]],
                        "identifiers": product["identifiers"],
                        **((catalogs or {}).get(identifier, {})),
                    },
                },
            },
            cred,
        )
        for j in range(offers):
            family(
                api,
                cred,
                "offer",
                f"{identifier}-offer-{j}",
                {
                    "item": {"id": identifier, "incarnation": accepted["entity"]["incarnation"]},
                    "inventory": inventories[j],
                    "seller_id": f"seller-{j}",
                    "market": "IR",
                    "price_amount": 10000 + j * 100,
                    "currency": "IRR",
                    "amount_scale": 0,
                    "valid_until": until,
                    "commercial_verified_until": until,
                },
            )
    api.request(
        "POST",
        "/v1/publications",
        {
            "schema_version": "1.0",
            "publication_id": f"{run_id}-publish",
            "authority_generation": 1,
            "scope_epoch": 1,
            "scope": {"scope_id": "items", "item_ids": [p["item_id"] for p in products]},
        },
        cred,
    )


class WorkerPump:
    """Call normal durable handlers, fenced to a single declared owned tenant."""

    def __init__(self, worker: Any, adapter: Any, settings: Settings, api: Api):
        self.worker, self.adapter, self.settings, self.api = worker, adapter, settings, api

    def turn(self, tenant: str, index: str | None = None) -> bool:
        self.api.check_deadline()
        changed = False
        for _ in range(32):
            work = catalog_worker.claim(self.worker, tenant)
            if work is None:
                break
            if not catalog_worker.process(self.worker, work):
                raise RuntimeError("Owned catalog worker could not complete a claim")
            changed = True
        for _ in range(32):
            projection = claim_work(self.worker, tenant, "diagnostic-fixture")
            if projection is None:
                break
            if not process_claim(self.worker, projection, self.settings):
                raise RuntimeError("Owned projection worker could not complete a claim")
            changed = True
        # These are the same construction/rebuild handlers as indexing.worker.
        for module in (compiled_index_construction, rebuild, catchup, validation, plan_activation):
            work = module.claim(self.worker, tenant, "diagnostic-fixture")
            if work is None:
                continue
            if module in (rebuild, catchup):
                result = module.process(self.worker, work, adapter=self.adapter)
            else:
                result = module.process(self.worker, self.adapter, work)
            if result is False or result in ("failed", "retry_wait"):
                raise RuntimeError("Owned generation worker deferred or failed: " + module.__name__)
            changed = True
        for _ in range(32):
            work = index_store.claim(self.worker, tenant, "diagnostic-fixture")
            if work is None:
                break
            if not index_store.process(self.worker, self.adapter, work):
                raise RuntimeError("Owned indexing worker could not complete a claim")
            changed = True
        if index is not None:
            self.adapter.refresh(index)
        for _ in range(32):
            work = visibility.claim(self.worker, tenant, "diagnostic-fixture")
            if work is None:
                break
            if not visibility.process(self.worker, self.adapter, work):
                raise RuntimeError("Owned visibility worker could not complete a claim")
            changed = True
        return changed

    def drain(self, tenant: str, index: str | None = None) -> None:
        while self.turn(tenant, index):
            pass


def registry_fields() -> list[dict]:
    return [
        {"name": "title", "path": "title", "type": "text", "searchable": True, "weight": 2},
        {
            "name": "sku",
            "path": "identifiers",
            "type": "keyword",
            "searchable": True,
            "weight": 1,
            "filterable": True,
        },
        {
            "name": "brand",
            "path": "brand_id",
            "type": "keyword",
            "filterable": True,
            "facetable": True,
        },
        {"name": "price", "path": "offers.price_amount", "type": "long", "filterable": True},
        {"name": "stock", "path": "offers.stock_state", "type": "keyword", "filterable": True},
    ]


def activate(api: Api, pump: WorkerPump, cred: dict, run_id: str) -> dict:
    registry = f"/v1/lexical-registries/{run_id}"
    api.request(
        "POST",
        registry + "/revisions",
        {
            "publication_id": run_id + "-config",
            "expected_head_revision": None,
            "candidate": {
                "schema_version": "1.0",
                "registry_id": run_id,
                "revision": 1,
                "surface": "catalog",
                "fields": registry_fields(),
                "replicas": 0,
                "pagination": {"mode": "cursor", "default_size": 1, "maximum_size": 100},
            },
        },
        cred,
        key=run_id + "-config",
    )
    api.request(
        "POST",
        registry + "/activation-intents",
        {"activation_id": "activate", "registry_revision": 1},
        cred,
    )
    compilation = api.request(
        "POST",
        registry + "/revisions/1/compilations",
        {"compilation_id": "compile", "compiler_version": "1.1"},
        cred,
    )
    base = registry + "/activation-intents/activate"
    api.request(
        "POST",
        base + "/serving-compatibility-analyses",
        {"analysis_id": "analysis", "baseline_id": None, "compilation_id": "compile"},
        cred,
    )
    api.request(
        "POST",
        base + "/generation-plans",
        {"plan_id": "plan", "compatibility_analysis_id": "analysis"},
        cred,
    )
    path = base + "/generation-plans/plan/generation"
    generation = api.request("POST", path, {}, cred)
    index = "sp-title-v1-" + UUID(generation["generation_id"]).hex
    for stage, finished in (
        ("compiled-index", "completed"),
        ("rebuild", "rebuilt"),
        ("catch-up", "caught_up"),
        ("validation", "validated"),
        ("activation", "active"),
    ):
        api.request("POST", path + "/" + stage, {}, cred, key="plan")
        while True:
            pump.turn(cred["tenant_id"], index if stage != "compiled-index" else None)
            current = api.request("GET", path + "/" + stage, credential=cred)
            if current.get("status") == finished:
                break
            if current.get("status") in ("failed", "needs_attention", "cancelled"):
                raise RuntimeError("Generation stage failed: " + stage)
            time.sleep(0.05)
    api.request(
        "POST",
        "/v1/contextual-facet-policies/revisions",
        {
            "publication_id": run_id + "-facets",
            "expected_head_revision": None,
            "candidate": {
                "schema_version": "1.0",
                "compilation_id": "compile",
                "compiled_semantic_digest": compilation["compiled_semantic_digest"],
                "revision": 1,
                "global_facets": [
                    {
                        "id": "brand",
                        "field": "brand",
                        "priority": 1,
                        "domain": {"kind": "open_keyword"},
                        "initial_limit": 1,
                        "browse_size": 1,
                    }
                ],
                "default_global_facets": ["brand"],
            },
        },
        cred,
    )
    pump.drain(cred["tenant_id"], index)
    return {"generation_id": generation["generation_id"], "index_name": index}


def verify_owned_database(admin: Any, expected: str) -> None:
    with admin.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != expected:
            raise ValueError("Database identity does not match --owned-database")
        if (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            != SCHEMA_REVISION
        ):
            raise ValueError("Owned database must already have the current schema")
        if connection.execute(text("SELECT count(*) FROM platform.tenant")).scalar_one() != 0:
            raise ValueError("Fixture builder requires a fresh empty owned database")


def verify_fixture(admin: Any, adapter: Any, cred: dict, products: list[dict], offers: int) -> dict:
    """Verify intended input as well as fresh canonical/materialization/engine bytes."""
    with admin.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT item_id,metadata,lifecycle FROM platform.canonical_item WHERE tenant_id=:t"
                ),
                {"t": cred["tenant_id"]},
            )
            .mappings()
            .all()
        )
        expected = {p["item_id"]: p for p in products}
        if len(rows) != len(expected) or {r["item_id"] for r in rows} != set(expected):
            raise ValueError("Canonical identities differ from submitted fixture")
        for row in rows:
            product = expected[row["item_id"]]
            if (
                row["metadata"]["title"] != product["title"]
                or row["metadata"]["catalog"]["identifiers"] != product["identifiers"]
                or row["lifecycle"] != "active"
            ):
                raise ValueError("Canonical product content differs from fixture")
        offer_count = connection.execute(
            text("SELECT count(*) FROM platform.catalog_offer WHERE tenant_id=:t"),
            {"t": cred["tenant_id"]},
        ).scalar_one()
        if offer_count != len(products) * offers:
            raise ValueError("Canonical offer count differs from fixture")
        pending = {}
        for table, column, states in (
            ("catalog_fanout", "state", "'pending','processing'"),
            ("outbox", "state", "'pending','processing','retry_wait'"),
            ("index_work", "state", "'pending','processing','retry_wait'"),
            ("visibility_work", "state", "'pending','processing','retry_wait'"),
        ):
            pending[table] = connection.execute(
                text(
                    f"SELECT count(*) FROM platform.{table} WHERE tenant_id=:t AND {column} IN ({states})"
                ),
                {"t": cred["tenant_id"]},
            ).scalar_one()
        if any(pending.values()):
            raise ValueError("Owned fixture has unfinished durable work")
    spec = importlib.util.spec_from_file_location(
        "diagnostic_convergence", ROOT / "qualification/kafka/convergence.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Fresh canonical convergence helper unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with sqlite3.connect(":memory:") as ledger:
        ledger.execute(
            "CREATE TABLE expected(item TEXT PRIMARY KEY,hash TEXT,revision INTEGER,lifecycle TEXT,seen INTEGER)"
        )
        result = module.audit(
            admin, adapter, cred["tenant_id"], ledger, len(products), cred["generation_id"]
        )
    if not result["converged"]:
        raise ValueError("Full canonical/materialization/index content audit failed")
    return {
        "products": len(products),
        "offers": offer_count,
        "ordinary_item_ids": [p["item_id"] for p in products if p["title"].startswith("shared ")],
        "protected_item_ids": [p["item_id"] for p in products if len(p["identifiers"]) > 1],
        "brand_by_item_id": {p["item_id"]: p["brand"] for p in products},
        "pending_work": pending,
        "content_audit": result,
        "audit_source_sha256": hashlib.sha256(
            (ROOT / "qualification/kafka/convergence.py").read_bytes()
        ).hexdigest(),
    }


def create_customer(api: Api, alias: str) -> dict:
    email, password = alias + "@example.test", "Diagnostic-" + secrets.token_urlsafe(24)
    signup = api.request(
        "POST", "/v1/auth/signup", {"email": email, "password": password, "display_name": alias}
    )
    if signup.get("verification", {}).get("delivery_mode") != "mock":
        raise ValueError("Fixture signup requires local mock email delivery")
    api.request("POST", "/v1/auth/email/verify", {"token": signup["verification"]["mock_token"]})
    account = api.request("POST", "/v1/auth/login", {"email": email, "password": password})
    cred = {
        "credential_kind": "customer",
        "email": email,
        "password": password,
        "access_token": account["access_token"],
        "refresh_token": account["refresh_token"],
        "tenant_id": account["account"]["tenant_id"],
        "source_id": account["account"]["source_id"],
    }
    api.request(
        "POST",
        "/v1/contracts",
        {
            "version": AGREEMENT_VERSION,
            "digest": AGREEMENT_DIGEST,
            "legal_name": alias,
            "accepted": True,
        },
        cred,
    )
    payment = api.request(
        "POST", "/v1/payments", {"amount_rial": 10000000, "idempotency_key": alias + "-topup"}, cred
    )
    api.request("POST", f"/v1/payments/{payment['payment_id']}/mock-confirm", {}, cred)
    wallet = api.request("GET", "/v1/wallet", credential=cred)
    if wallet["balance_rial"] != 10000000:
        raise ValueError("Mock prepaid fixture balance did not match top-up")
    return cred


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--owned-database", required=True)
    parser.add_argument("--setup-url", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--products", type=int, default=500)
    parser.add_argument("--offers", type=int, default=8)
    parser.add_argument("--tenants-per-cohort", type=int, default=3)
    parser.add_argument("--deadline-seconds", type=int, default=1800)
    args = parser.parse_args(argv)
    validate_options(args)
    settings = Settings()
    if settings.kafka_enabled:
        raise ValueError("This bounded fixture uses normal PostgreSQL worker handlers, not Kafka")
    for name in ("TEST_ADMIN_URL", "TEST_WORKER_URL", "DATABASE_URL"):
        if make_url(os.environ[name]).database != args.owned_database:
            raise ValueError(name + " must target exactly the owned database")
    admin = create_engine(
        os.environ["TEST_ADMIN_URL"],
        pool_size=1,
        max_overflow=0,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=120000"},
    )
    worker = create_engine(
        os.environ["TEST_WORKER_URL"],
        pool_size=1,
        max_overflow=0,
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=120000"},
    )
    adapter = OpenSearch(settings)
    report = {
        "schema_version": 1,
        "run_id": args.run_id,
        "status": "preparing",
        "owned_database": args.owned_database,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "cohorts": {"operator": [], "customer": []},
    }
    private = {
        "schema_version": 1,
        "run_id": args.run_id,
        "cohorts": {"operator": [], "customer": []},
    }
    try:
        verify_owned_database(admin, args.owned_database)
        adapter.ready()
        write_json(args.output, report, private=False, initial=True)
        write_json(args.private, private, private=True, initial=True)
        with httpx.Client(base_url=args.setup_url, trust_env=False) as client:
            api = Api(client, settings, time.monotonic() + args.deadline_seconds)
            pump = WorkerPump(worker, adapter, settings, api)
            products = fixture_products(args.run_id, args.products)
            report["fixture_version"] = "canonical-diagnostic-v1"
            report["input_sha256"] = hashlib.sha256(
                json.dumps(
                    {"products": products, "offers_per_product": args.offers},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            for kind in ("operator", "customer"):
                for number in range(args.tenants_per_cohort):
                    alias = f"{args.run_id}-{kind}-{number}"
                    if kind == "operator":
                        principal, version = provision(admin, alias, "source")
                        cred = {
                            "credential_kind": kind,
                            "tenant_id": alias,
                            "source_id": "source",
                            "principal_id": principal,
                            "credential_version": version,
                        }
                        api.refresh(cred)
                    else:
                        cred = create_customer(api, alias)
                    public = {
                        "alias": alias,
                        "tenant_id": cred["tenant_id"],
                        "source_id": cred["source_id"],
                        "slug": alias,
                        "protected_identifier": f"MODEL-{args.run_id.upper()}-SHARED",
                        "status": "preparing",
                    }
                    cred.update(public)
                    report["cohorts"][kind].append(public)
                    private["cohorts"][kind].append(cred)
                    write_json(args.output, report, private=False)
                    write_json(args.private, private, private=True)
                    # The new operator principal exists only in the declared DB.
                    # Authenticate a read before mutating the HTTP origin, fencing
                    # an accidentally selected shared API URL.
                    scope = api.request("GET", "/v1/canonical/owned-item-scope", credential=cred)
                    if (
                        scope["tenant_id"] != cred["tenant_id"]
                        or scope["source_id"] != cred["source_id"]
                        or scope["scope_id"] != "items"
                    ):
                        raise ValueError("HTTP API scope does not match owned database source")
                    public["stage"] = "ingestion"
                    write_json(args.output, report, private=False)
                    ingest(api, cred, args.run_id, products, args.offers)
                    pump.drain(cred["tenant_id"])
                    public["stage"] = "generation"
                    write_json(args.output, report, private=False)
                    public.update(activate(api, pump, cred, args.run_id))
                    cred.update(public)
                    public["stage"] = "content-verification"
                    write_json(args.output, report, private=False)
                    public["expected"] = verify_fixture(admin, adapter, cred, products, args.offers)
                    public["status"] = "ready"
                    public["stage"] = "complete"
                    cred.update(public)
                    api.refresh(cred)
                    write_json(args.output, report, private=False)
                    write_json(args.private, private, private=True)
            report["status"] = "ready"
            report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
            write_json(args.output, report, private=False)
            private["fixture_sha256"] = hashlib.sha256(args.output.read_bytes()).hexdigest()
            write_json(args.private, private, private=True)
        return 0
    except BaseException:
        if args.output.exists():
            report["status"] = "incomplete"
            write_json(args.output, report, private=False)
        if args.private.exists():
            write_json(args.private, private, private=True)
        raise
    finally:
        adapter.close()
        worker.dispose()
        admin.dispose()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # DB/HTTP exceptions can embed URLs or payloads. No private traceback.
        print(
            "Fixture failed (" + type(exc).__name__ + "); inspect owned private runner logs.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
