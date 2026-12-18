"""Audit and freeze a lexical category baseline against an owned public fixture.

Run once for the historical title/brand fixture and once for --preserve-catalog.
Outputs are private, immutable captures; judgments remain explicitly unreviewed.
"""

import argparse
import json
import os
import subprocess
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import create_engine

from qualification.relevance.category_evidence import (
    audit_coverage,
    audit_taxonomy,
    enrich_products,
    fingerprint,
)
from qualification.relevance.import_large_public_catalog import bind_fixture, check_origins
from qualification.relevance.import_public_catalog import SOURCE_SHA256
from scripts.build_experiment_fixture import Api, write_json
from search_platform.configuration.settings import Settings
from search_platform.evaluation.contracts import Dataset, RankedQuery, Run, context_digest
from search_platform.infrastructure.opensearch import OpenSearch

QUERY_FILE = Path(__file__).with_name("datasets") / "category-baseline-queries-v1.json"
DEPTH = 200


def collection(products: list[dict], snapshot: dict) -> Dataset:
    queries = json.loads(QUERY_FILE.read_bytes())
    sku = products[0]["identifiers"][0]
    queries.append(
        {
            "query_id": "exact-sku",
            "text": sku,
            "family_id": "exact-sku",
            "split": "test",
            "filters": {"sku": sku},
            "intent": "exact",
        }
    )
    return Dataset.model_validate(
        {
            "schema_version": "1.1",
            "dataset_id": "p5-category-baseline-v1",
            "version": "1.0",
            "description": "Source-backed Persian lexical capture; outcomes await human review.",
            "origin": "approved_catalog",
            "catalog_revision": "sha256:" + SOURCE_SHA256,
            "evaluation_time": snapshot["evaluation_time"],
            "judgment_guideline_version": "p5-draft-1",
            "tenant_id": snapshot["tenant_id"],
            "source_id": snapshot["source_id"],
            "products": [
                {
                    "item_id": p["item_id"],
                    "title": p["title"],
                    "attributes": {
                        "brand": p["attributes"]["brand"],
                        **{
                            a["key"]: a.get("text") or " / ".join(a["labels"])
                            for a in p["source_attributes"]
                        },
                    },
                }
                for p in products
            ],
            "queries": [
                {
                    "slices": [q["family_id"]],
                    "intent": "discovery",
                    "expected_outcome": "unreviewed",
                    "judgments": [],
                    **q,
                }
                for q in queries
            ],
        }
    )


def capture(
    api: Api, credential: dict, dataset: Dataset, snapshot: dict
) -> tuple[list, list, tuple]:
    results, traces = [], []
    configuration = None
    for query in dataset.queries:
        payload = {"q": query.text, "size": 100, "facet_groups": []}
        if "sku" in query.filters:
            payload["protected_identifiers"] = [{"field": "sku", "value": query.filters["sku"]}]
        context, items, total, pages, exhausted = None, [], None, 0, False
        started = time.monotonic()
        try:
            while len(items) < DEPTH:
                response = api.request("POST", "/v2/search", payload, credential, key=str(uuid4()))
                pages += 1
                context = (response.get("context") or {}).get("token") or context
                current = (response["policy"]["digest"], response["compiled_semantic_digest"])
                if response["generation_id"] != snapshot["generation_id"]:
                    raise ValueError("Generation changed during lexical capture")
                if configuration is not None and current != configuration:
                    raise ValueError("Search configuration changed during lexical capture")
                if total is not None and response["item_total"] != total:
                    raise ValueError("Exact total changed during lexical capture")
                configuration, total = current, response["item_total"]
                returned = response["items"]
                items.extend(item["item_id"] for item in returned)
                cursor = response.get("next_cursor")
                if not cursor:
                    exhausted = True
                    break
                if len(returned) != 100:
                    raise ValueError("Short search page advertised continuation")
                payload = {"cursor": cursor}
            if len(items) != min(total, DEPTH) or (exhausted and len(items) != total):
                raise ValueError("Captured pages disagree with the exact total")
            results.append(
                RankedQuery(
                    query_id=query.query_id, status="ok", item_ids=items, exhausted=exhausted
                )
            )
        except (httpx.HTTPError, RuntimeError, KeyError, ValueError) as error:
            # Retain failures without recording tokens, bodies or database URLs.
            results.append(
                RankedQuery(query_id=query.query_id, status="error", error=type(error).__name__)
            )
        finally:
            if context:
                api.refresh(credential)
                released = api.client.post(
                    "/v2/search/contexts/release",
                    json={"context": context},
                    headers={"Authorization": "Bearer " + credential["access_token"]},
                    timeout=10,
                )
                if released.status_code != 204:
                    raise RuntimeError("Lexical baseline context release failed")
        traces.append(
            {
                "query_id": query.query_id,
                "pages": pages,
                "total": total,
                "elapsed_ms": round(1000 * (time.monotonic() - started), 2),
            }
        )
    if configuration is None:
        raise ValueError("No successful search established a configuration")
    return results, traces, configuration


def compare_pair(baseline: dict, candidate: dict, old: Run, new: Run) -> dict:
    if baseline["comparison_sha256"] != candidate["comparison_sha256"]:
        raise ValueError("Paired captures must use identical source products and queries")
    if baseline["configuration"] != candidate["configuration"]:
        raise ValueError("Paired captures must use the same lexical configuration")
    if baseline["preserve_catalog"] or not candidate["preserve_catalog"]:
        raise ValueError("Compare a title-only baseline with preserved source evidence")
    if any(q.status != "ok" for q in [*old.queries, *new.queries]):
        raise ValueError("Failed searches cannot establish a passing paired baseline")
    left = {q.query_id: q for q in old.queries}
    right = {q.query_id: q for q in new.queries}
    if left.keys() != right.keys():
        raise ValueError("Paired captures have different query sets")
    changed = [key for key in left if left[key].item_ids != right[key].item_ids]
    return {
        "queries": len(left),
        "changed_rankings": changed,
        "unchanged_rankings": len(left) - len(changed),
        "relevance_judgments": "unreviewed",
    }


def run(args: argparse.Namespace) -> dict:
    settings = Settings()
    check_origins(args, settings)
    if any(
        getattr(settings, name, False)
        for name in (
            "search_hybrid_enabled",
            "search_hybrid_worker_enabled",
            "search_hybrid_vector_enabled",
            "search_hybrid_query_enabled",
            "search_hybrid_public_enabled",
        )
    ):
        raise ValueError("Category baseline requires all hybrid switches off")
    if args.output.exists():
        raise ValueError("Use a new capture directory to preserve historical evidence")
    args.output.mkdir(mode=0o700, parents=True)
    snapshot = json.loads((args.fixture / "snapshot.json").read_bytes())
    sample_path = args.fixture / "sample.json"
    if snapshot["source_sha256"] != SOURCE_SHA256:
        raise ValueError("Fixture source differs from the pinned public catalog")
    with sample_path.open("rb") as stream:
        import hashlib

        if hashlib.file_digest(stream, "sha256").hexdigest() != snapshot["sample_sha256"]:
            raise ValueError("Fixture sample changed since import")
    products = enrich_products(args.csv, json.loads(sample_path.read_bytes()))
    credential = json.loads((args.fixture / "customer.json").read_bytes())
    if any(credential[k] != snapshot[k] for k in ("tenant_id", "source_id")):
        raise ValueError("Fixture credential and manifest owners differ")
    dataset = collection(products, snapshot)
    admin = create_engine(os.environ["TEST_ADMIN_URL"])
    try:
        with closing(OpenSearch(settings)) as engine:
            authority = bind_fixture(admin, engine, credential, snapshot, args.database)
            if snapshot.get("index_uuid", authority["index_uuid"]) != authority["index_uuid"]:
                raise ValueError("Fixture engine resource changed since import")
            coverage = audit_coverage(
                admin, engine, snapshot, products, preserved=snapshot.get("preserve_catalog", False)
            )
            if snapshot.get("preserve_catalog", False):
                coverage["taxonomy"] = audit_taxonomy(admin, snapshot, products)
        with httpx.Client(base_url=args.api, trust_env=False) as client:
            api = Api(client, settings, time.monotonic() + 600)
            login = api.request(
                "POST", "/v1/auth/login", {k: credential[k] for k in ("email", "password")}
            )
            if login["account"]["tenant_id"] != snapshot["tenant_id"]:
                raise ValueError("Live API login belongs to a different tenant")
            credential.update(
                access_token=login["access_token"], refresh_token=login["refresh_token"]
            )
            disabled = client.post(
                "/v2/search/hybrid",
                json={"q": "کفش"},
                headers={"Authorization": "Bearer " + credential["access_token"]},
            )
            if disabled.status_code != 404:
                raise ValueError("Live API must have public hybrid search disabled")
            results, traces, configuration = capture(api, credential, dataset, snapshot)
        write_json(args.fixture / "customer.json", credential, private=True)
    finally:
        admin.dispose()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    captured = Run(
        schema_version="1.0",
        run_id=args.output.name,
        context_sha256=context_digest(dataset),
        tenant_id=snapshot["tenant_id"],
        source_id=snapshot["source_id"],
        engine="lexical-v2",
        engine_revision=revision,
        configuration_revision="/".join(configuration),
        index_generation=snapshot["generation_id"],
        depth=DEPTH,
        queries=results,
    )
    manifest = {
        "schema_version": "1.0",
        "source_sha256": SOURCE_SHA256,
        "catalog_products": len(products),
        "queries": len(results),
        "depth": DEPTH,
        "preserve_catalog": snapshot.get("preserve_catalog", False),
        "generation_id": snapshot["generation_id"],
        "index_uuid": authority["index_uuid"],
        "sample_sha256": snapshot["sample_sha256"],
        "query_sha256": fingerprint(json.loads(QUERY_FILE.read_bytes())),
        "capture_code_sha256": fingerprint(
            {
                path.name: path.read_text()
                for path in (
                    Path(__file__),
                    Path(__file__).with_name("category_evidence.py"),
                    Path(__file__).with_name("import_large_public_catalog.py"),
                    Path(__file__).with_name("import_public_catalog.py"),
                )
            }
        ),
        "configuration": list(configuration),
        "comparison_sha256": fingerprint(
            {
                "products": products,
                "queries": [q.model_dump() for q in dataset.queries],
            }
        ),
        "coverage": coverage,
        "failed_queries": [q.query_id for q in results if q.status != "ok"],
        "relevance_judgments": "unreviewed",
        "engine_revision": revision,
    }
    for filename, value in (
        ("dataset.json", dataset.model_dump(mode="json")),
        ("run.json", captured.model_dump(mode="json")),
        ("traces.json", traces),
        ("manifest.json", manifest),
    ):
        write_json(args.output / filename, value, private=True, initial=True)
    if args.compare:
        baseline = json.loads((args.compare / "manifest.json").read_bytes())
        old = Run.model_validate_json((args.compare / "run.json").read_bytes())
        pair = compare_pair(baseline, manifest, old, captured)
        write_json(args.output / "pair.json", pair, private=True, initial=True)
    if manifest["failed_queries"]:
        raise RuntimeError("Baseline retained failed searches; inspect the immutable capture")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("csv", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--api", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--compare", type=Path)
    result = run(parser.parse_args())
    print(json.dumps({k: result[k] for k in ("catalog_products", "queries", "failed_queries")}))


if __name__ == "__main__":
    main()
