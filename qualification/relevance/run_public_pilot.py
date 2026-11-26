"""Capture paid V2 ranks and compare them on the blinded public catalog pool."""

import argparse
import json
import re
import sqlite3
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from qualification.relevance.public_queries import HOLDOUT, SCENARIOS, Scenario, grade
from scripts.build_experiment_fixture import Api
from search_platform.configuration.settings import Settings
from search_platform.evaluation.contracts import Dataset, RankedQuery, Run, context_digest
from search_platform.evaluation.metrics import compare
from search_platform.evaluation.review import (
    CandidateNominations,
    ReviewSubmission,
    apply_review,
    review_pack,
)

DEPTH = 200


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def _scenarios() -> Iterator[tuple[str, Scenario]]:
    for index, scenario in enumerate(SCENARIOS, 1):
        yield f"p2q-{index:02}", scenario


def _filters(scenario: Scenario, products: dict[str, dict]) -> dict:
    filters = {}
    if scenario.protected:
        filters["sku"] = products[scenario.protected]["identifiers"][0]
    if scenario.brand_from:
        filters["brand"] = products[scenario.brand_from]["brand"]
    return filters


def prepare(products: dict[str, dict]) -> tuple[list[dict], dict[str, dict]]:
    queries = []
    labels = {}
    for query_id, scenario in _scenarios():
        filters = _filters(scenario, products)
        graded = {
            item_id: grade(scenario, product, filters.get("brand"))
            for item_id, product in products.items()
        }
        positives = sum(value[0] >= 2 for value in graded.values())
        if bool(positives) != scenario.must_not_be_empty:
            raise ValueError(f"{query_id} relevance intent disagrees with the frozen catalog")
        queries.append(
            {
                "query_id": query_id,
                "text": scenario.query,
                "family_id": scenario.family,
                "split": "test" if scenario.family in HOLDOUT else "dev",
                "slices": [scenario.family],
                "intent": "exact" if scenario.exact else "discovery",
                "expected_outcome": "unreviewed",
                "filters": filters,
                "judgments": [],
            }
        )
        labels[query_id] = graded
    return queries, labels


def request_body(text: str, filters: dict, mode: str, *, size: int = 100) -> dict:
    return {
        "q": text,
        "size": size,
        "text_mode": mode,
        "facet_groups": [],
        **(
            {"protected_identifiers": [{"field": "sku", "value": filters["sku"]}]}
            if "sku" in filters
            else {}
        ),
        **(
            {"filters": [{"field": "brand", "operator": "equals", "value": filters["brand"]}]}
            if "brand" in filters
            else {}
        ),
    }


def capture(
    api: Api, credential: dict, dataset: Dataset, snapshot: dict, *, variant: str
) -> tuple[list[RankedQuery], tuple[str, str], list[dict]]:
    test_by_query = dict(_scenarios())
    results, traces = [], []
    configuration = None
    for query in dataset.queries:
        chosen = test_by_query[query.query_id].mode if variant == "explicit" else "any_words"
        payload = request_body(query.text, query.filters, chosen)
        items: list[str] = []
        context = None
        total = None
        page_count = 0
        exhausted = False
        start = time.monotonic()
        try:
            while len(items) < DEPTH:
                response = api.request("POST", "/v2/search", payload, credential, key=str(uuid4()))
                page_count += 1
                context = (response.get("context") or {}).get("token") or context
                if response["generation_id"] != snapshot["generation_id"]:
                    raise RuntimeError("search generation changed during capture")
                this_configuration = (
                    response["policy"]["digest"],
                    response["compiled_semantic_digest"],
                )
                if (configuration is not None and configuration != this_configuration) or (
                    total is not None and total != response["item_total"]
                ):
                    raise RuntimeError("pinned capture policy or exact total changed")
                configuration = this_configuration
                total = response["item_total"]
                returned = response["items"]
                items.extend(item["item_id"] for item in returned)
                cursor = response.get("next_cursor")
                if not cursor:
                    exhausted = True
                    break
                if len(returned) != 100:
                    raise RuntimeError("short capture page advertised a continuation")
                payload = {"cursor": cursor}
            if (
                total is None
                or min(total, DEPTH) != len(items)
                or (exhausted and total != len(items))
            ):
                raise RuntimeError("page capture and exact total disagree")
            results.append(
                RankedQuery(
                    query_id=query.query_id, status="ok", item_ids=items, exhausted=exhausted
                )
            )
        except (httpx.HTTPError, RuntimeError, KeyError, ValueError) as error:
            summary = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            results.append(RankedQuery(query_id=query.query_id, status="error", error=summary))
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
                    raise RuntimeError("owned evaluation context release failed")
        traces.append(
            {
                "query_id": query.query_id,
                "mode": chosen,
                "pages": page_count,
                "total": total,
                "elapsed_ms": round((time.monotonic() - start) * 1000, 2),
            }
        )
    if configuration is None:
        raise RuntimeError("no captured search established the deployed policy")
    return results, configuration, traces


def sqlite_reference(dataset: Dataset, products: dict[str, dict]) -> list[RankedQuery]:
    needle = re.compile(r"[^\W_]+", re.UNICODE)
    with sqlite3.connect(":memory:") as database:
        database.execute(
            "CREATE VIRTUAL TABLE titles USING fts5(id UNINDEXED, brand UNINDEXED, title)"
        )
        database.executemany(
            "INSERT INTO titles VALUES (?,?,?)",
            [(p["item_id"], p["brand"], p["title"]) for p in products.values()],
        )
        results = []
        for query in dataset.queries:
            scenario = dict(_scenarios())[query.query_id]
            brand = query.filters.get("brand")
            if scenario.protected:
                exact = products[scenario.protected]
                ids = [scenario.protected] if not brand or exact["brand"] == brand else []
            else:
                terms = [f'"{word}"' for word in needle.findall(query.text.casefold())]
                ids = (
                    [
                        row[0]
                        for row in database.execute(
                            "SELECT id FROM titles WHERE titles MATCH ? AND (? IS NULL OR brand=?) "
                            "ORDER BY bm25(titles), id LIMIT ?",
                            (" OR ".join(terms), brand, brand, DEPTH),
                        )
                    ]
                    if terms
                    else []
                )
            results.append(
                RankedQuery(
                    query_id=query.query_id, status="ok", item_ids=ids, exhausted=len(ids) < DEPTH
                )
            )
    return results


def reviewed_dataset(
    dataset: Dataset, runs: list[Run], labels: dict[str, dict]
) -> tuple[Dataset, dict, dict]:
    nominations = []
    for query_id, grades in labels.items():
        selected = [item_id for item_id, value in grades.items() if value[0] >= 2]
        if not selected:
            selected = [next(iter(grades))]
        nominations.extend({"query_id": query_id, "item_id": item_id} for item_id in selected)
    pack = review_pack(
        dataset,
        runs=runs,
        nominations=CandidateNominations.model_validate(
            {"context_sha256": context_digest(dataset), "pairs": nominations}
        ),
    )
    reviewer = {"assessor": "catalog-evidence-rubric-v1", "assessor_kind": "automated"}
    reviews = []
    outcomes = []
    for row in pack["queries"]:
        query_id = row["query_id"]
        for product in row["candidates"]:
            item_id = product["item_id"]
            value, violation = labels[query_id][item_id]
            reviews.append(
                {
                    "query_id": query_id,
                    "item_id": item_id,
                    "grade": value,
                    "constraint_violation": violation,
                    **reviewer,
                }
            )
        relevant = any(value[0] >= 2 for value in labels[query_id].values())
        outcomes.append(
            {"query_id": query_id, "outcome": "relevant" if relevant else "no_relevant", **reviewer}
        )
    submission = ReviewSubmission.model_validate(
        {"dataset_sha256": pack["dataset_sha256"], "reviews": reviews, "outcomes": outcomes}
    )
    return (
        apply_review(dataset, submission, "public-pilot-reviewed-1"),
        submission.model_dump(mode="json"),
        pack,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--api")
    parser.add_argument("--check-rubric", action="store_true")
    args = parser.parse_args()
    products = {product["item_id"]: product for product in _read(args.directory / "sample.json")}
    queries, labels = prepare(products)
    if args.check_rubric:
        print(
            f"Frozen rubric validated {len(queries)} queries over {len(products)} public products."
        )
        return
    endpoint = urlsplit(args.api or "")
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or endpoint.path:
        raise ValueError("expected the owned loopback API origin")
    snapshot = _read(args.directory / "snapshot.json")
    credential = _read(args.directory / "customer.json")
    dataset = Dataset.model_validate(
        {
            "schema_version": "1.1",
            "dataset_id": "public-digikala-catalog-pilot",
            "version": "public-pilot-unreviewed-1",
            "description": "Stratified Persian marketplace product titles with a frozen pilot rubric",
            "origin": "approved_catalog",
            "catalog_revision": snapshot["source_revision"],
            "evaluation_time": snapshot["evaluation_time"],
            "judgment_guideline_version": "catalog-evidence-rubric-v1",
            "tenant_id": snapshot["tenant_id"],
            "source_id": snapshot["source_id"],
            "products": [
                {key: product[key] for key in ("item_id", "title", "attributes")}
                for product in products.values()
            ],
            "queries": queries,
        }
    )
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    common = {
        "schema_version": "1.0",
        "context_sha256": context_digest(dataset),
        "tenant_id": dataset.tenant_id,
        "source_id": dataset.source_id,
        "depth": DEPTH,
    }
    runs, traces = {}, {}
    with httpx.Client(base_url=args.api, trust_env=False) as client:
        api = Api(client, Settings(), time.monotonic() + 1800)
        previous_configuration = None
        for variant in ("default", "explicit"):
            ranked, configuration, traces[variant] = capture(
                api, credential, dataset, snapshot, variant=variant
            )
            if previous_configuration and previous_configuration != configuration:
                raise ValueError("cannot compare two different policy snapshots")
            previous_configuration = configuration
            runs[variant] = Run.model_validate(
                {
                    **common,
                    "queries": ranked,
                    "engine": "opensearch-v2",
                    "run_id": variant,
                    "engine_revision": commit,
                    "configuration_revision": "+".join(configuration),
                    "index_generation": snapshot["generation_id"],
                }
            )
            print(f"Captured {variant}: {len(ranked)} queries.", flush=True)
    runs["sqlite"] = Run.model_validate(
        {
            **common,
            "queries": sqlite_reference(dataset, products),
            "engine": "sqlite-fts5",
            "run_id": "sqlite",
            "engine_revision": sqlite3.sqlite_version,
            "configuration_revision": "unicode61-unweighted-bm25",
            "index_generation": common["context_sha256"],
        }
    )
    _write(args.directory / "pending-dataset.json", dataset.model_dump(mode="json"))
    _write(
        args.directory / "captures.json",
        {name: run.model_dump(mode="json") for name, run in runs.items()},
    )
    _write(args.directory / "timings.json", traces)
    reviewed, assessment, pack = reviewed_dataset(dataset, list(runs.values()), labels)
    reports = {
        "explicit_vs_default": compare(
            reviewed, runs["default"], runs["explicit"], allow_automated=True
        ),
        "explicit_vs_sqlite": compare(
            reviewed, runs["sqlite"], runs["explicit"], allow_automated=True
        ),
    }
    _write(args.directory / "dataset.json", reviewed.model_dump(mode="json"))
    _write(args.directory / "assessments.json", assessment)
    _write(args.directory / "review-pack.json", pack)
    _write(args.directory / "comparisons.json", reports)


if __name__ == "__main__":
    main()
