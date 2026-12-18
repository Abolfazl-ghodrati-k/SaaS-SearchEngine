"""Import a pinned public product sample into an owned, migrated evaluation service."""

import argparse
import csv
import hashlib
import json
import os
import time
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from scripts.build_experiment_fixture import (
    Api,
    WorkerPump,
    activate,
    create_customer,
    family,
    ingest,
    verify_fixture,
    verify_owned_database,
    write_json,
)
from search_platform.configuration.settings import Settings
from search_platform.infrastructure.local_provision import provision
from search_platform.infrastructure.opensearch import OpenSearch

SOURCE_REVISION = "89c3133b169c8d3793db8834f56f32fee33d9db0"
SOURCE_SHA256 = "0f646e1b0ba5a07510a168d98ae397ae25a947b1423ccdaefc029170b7831acd"
SOURCE_URL = (
    "https://huggingface.co/datasets/RadeAI/Digikala_comments_products/resolve/"
    f"{SOURCE_REVISION}/digikala-products.csv"
)
STRATA = (
    "گوشی موبایل",
    "هدفون",
    "شارژر",
    "تبلت",
    "خودکار",
    "دفتر",
    "شامپو",
    "کتری",
    "قهوه",
    "کفش",
    "عطر",
    "ماوس",
    "اسپیکر",
    "کوله پشتی",
)
STRATUM_SIZE = 50


def key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def clean(value: str | None) -> str:
    return unicodedata.normalize("NFC", (value or "").strip())


def select(path: Path) -> list[dict]:
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("public source bytes differ from the pinned catalog")
    strata: dict[str, dict[str, dict]] = {name: {} for name in STRATA}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            raw_id, title = row["id"], clean(row["title_fa"])
            if not raw_id or not raw_id.isascii() or not raw_id.isdigit():
                continue
            if not title or len(title) > 1024 or "\x00" in title:
                continue
            stratum = next((name for name in STRATA if name in title), None)
            if stratum is None:
                continue
            sample = strata[stratum]
            priority = key(f"p2-public-v1:{raw_id}")
            if len(sample) >= STRATUM_SIZE:
                last = max(sample)
                if priority >= last:
                    continue
                del sample[last]
            brand = clean(row["Brand"]) or "متفرقه"
            sample[priority] = {
                "item_id": f"dk-{raw_id}",
                "title": title,
                "brand": "brand-" + key(brand)[:18],
                "identifiers": [f"DKP-{raw_id}"],
                "attributes": {
                    "brand": brand,
                    "group": stratum,
                    "source_category": clean(row["Category1"]) or "unknown",
                    "source_department": clean(row["sub_category"]) or "unknown",
                },
            }
    by_id = {row["item_id"]: row for sample in strata.values() for row in sample.values()}
    if len(by_id) < 200:
        raise ValueError("the pinned public source returned an insufficient catalog sample")
    return sorted(by_id.values(), key=lambda row: row["item_id"])


def import_snapshot(
    products: list[dict],
    origin: str,
    database: str,
    private: Path,
    *,
    preserve_catalog: bool = False,
) -> dict:
    endpoint = urlsplit(origin)
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or endpoint.path:
        raise ValueError("expected an isolated loopback API origin")
    if not database.startswith("diag_phase2_"):
        raise ValueError("expected the owned phase 2 database")
    for name in ("TEST_ADMIN_URL", "TEST_WORKER_URL", "DATABASE_URL"):
        url = make_url(os.environ[name])
        if url.database != database or url.host != "127.0.0.1":
            raise ValueError(f"{name} must target the owned loopback database")
    settings = Settings()
    if urlsplit(settings.opensearch_url).hostname != "127.0.0.1" or settings.kafka_enabled:
        raise ValueError("expected the owned loopback engine and PostgreSQL workers")
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    worker = create_engine(os.environ["TEST_WORKER_URL"])
    try:
        verify_owned_database(admin, database)
        with (
            closing(OpenSearch(settings)) as engine,
            httpx.Client(base_url=origin, trust_env=False) as client,
        ):
            engine.ready()
            api = Api(client, settings, time.monotonic() + 3600)
            operator_tenant = "p2-public-import-scope-check"
            principal, version = provision(admin, operator_tenant, "source")
            owner_scope = api.request(
                "GET",
                "/v1/canonical/owned-item-scope",
                credential={
                    "credential_kind": "operator",
                    "tenant_id": operator_tenant,
                    "source_id": "source",
                    "principal_id": principal,
                    "credential_version": version,
                },
            )
            if owner_scope["tenant_id"] != operator_tenant or owner_scope["source_id"] != "source":
                raise ValueError("API did not match the isolated database")
            credential = create_customer(api, "p2-public-eval")
            write_json(private, credential, private=True, initial=True)
            scope = api.request("GET", "/v1/canonical/owned-item-scope", credential=credential)
            if (scope["tenant_id"], scope["source_id"]) != (
                credential["tenant_id"],
                credential["source_id"],
            ):
                raise ValueError("API returned a different catalog owner")
            pump = WorkerPump(worker, engine, settings, api)
            references, catalogs, brands = {}, None, None
            if preserve_catalog:
                from qualification.relevance.category_evidence import (
                    item_catalog,
                    prepare_references,
                )

                references = prepare_references(api, credential, products)
                catalogs = {p["item_id"]: item_catalog(p, references) for p in products}
                brands = {
                    name: family(api, credential, "brand", name, {"name": name})
                    for name in sorted({p["brand"] for p in products})
                }
                # Settle reference creation before items acquire dependency edges.
                # This avoids replaying pre-item fanout over the whole anchor sample.
                pump.drain(credential["tenant_id"])
            ingest(api, credential, "p2-public-eval", products, 0, catalogs=catalogs, brands=brands)
            print("Catalog accepted. Projecting canonical products.", flush=True)
            pump.drain(credential["tenant_id"])
            generation = activate(api, pump, credential, "p2-public-eval")
            audit = verify_fixture(admin, engine, {**credential, **generation}, products, 0)
            write_json(private, credential, private=True)
            return {
                **generation,
                "tenant_id": credential["tenant_id"],
                "source_id": credential["source_id"],
                "evaluation_time": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source_revision": SOURCE_REVISION,
                "source_sha256": SOURCE_SHA256,
                "source_url": SOURCE_URL,
                "content_audit": audit["content_audit"],
                **({"category_references": references} if preserve_catalog else {}),
            }
    finally:
        admin.dispose()
        worker.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--api")
    parser.add_argument("--database")
    args = parser.parse_args()
    products = select(args.csv)
    args.directory.mkdir(mode=0o700, exist_ok=True)
    if args.directory.stat().st_mode & 0o077:
        raise ValueError("use a private working directory")
    with (args.directory / "sample.json").open("x", encoding="utf-8") as output:
        json.dump(products, output, ensure_ascii=False)
    print(f"Selected {len(products)} public products from {len(STRATA)} title strata.", flush=True)
    if args.api and args.database:
        manifest = import_snapshot(
            products, args.api, args.database, args.directory / "customer.json"
        )
        write_json(args.directory / "snapshot.json", manifest, private=True, initial=True)
        print("Owned snapshot passed the canonical and indexed content audit.", flush=True)


if __name__ == "__main__":
    main()
