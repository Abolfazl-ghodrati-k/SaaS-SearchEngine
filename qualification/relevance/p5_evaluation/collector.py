"""Paired Config A / Config B search capture and category-predictor introspection."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import jwt

from qualification.relevance.category_evidence import direct_ids
from qualification.relevance.p5_evaluation.contracts import (
    CapturedResultItem,
    CapturedSearchRun,
    FrozenDataset,
    PredictorCandidateRecord,
    PredictorOutput,
)
from search_platform.category_intelligence.contracts import (
    CalibratedConfidence,
    CategoryBinding,
    CategoryCandidate,
    CategoryQuery,
    HeuristicConfidence,
)
from search_platform.category_intelligence.lexical_resolver import PersianCategoryResolver
from search_platform.category_intelligence.profile_store import load_profile_bundle
from search_platform.category_intelligence.profiles import LoadedCategoryProfiles
from search_platform.category_intelligence.ranking import _confident
from search_platform.category_intelligence.resolver import CategoryResolverRunner
from search_platform.tenancy.authentication import Claims


def _check_loopback(origin: str) -> None:
    parsed = urlsplit(origin)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.username is not None
    ):
        raise ValueError(f"Qualification capture requires owned loopback HTTP API: {origin}")


def _catalog_lookup(
    sample_path: Path,
    taxonomy_path: Path,
) -> dict[str, dict[str, Any]]:
    sample = json.loads(sample_path.read_bytes())
    taxonomy = json.loads(taxonomy_path.read_bytes())
    node_path_str: dict[str, str] = {}
    nodes = taxonomy.get("nodes", taxonomy if isinstance(taxonomy, list) else [])
    by_id = {n["category_id"]: n for n in nodes}

    def _resolve_path_str(cid: str) -> str:
        node = by_id[cid]
        if "path" in node and node["path"]:
            return " > ".join(by_id[p]["label"] for p in node["path"])
        labels: list[str] = []
        cur: str | None = cid
        seen: set[str] = set()
        while cur is not None and cur in by_id and cur not in seen:
            seen.add(cur)
            labels.append(str(by_id[cur]["label"]))
            cur = by_id[cur].get("parent_id")
        return " > ".join(reversed(labels))

    for cid in by_id:
        node_path_str[cid] = _resolve_path_str(cid)

    lookup: dict[str, dict[str, Any]] = {}
    for row in sample:
        attrs = dict(row.get("attributes") or {})
        for attr in row.get("source_attributes") or []:
            key = attr.get("key")
            val = attr.get("text")
            if key and val is not None and key not in attrs:
                attrs[key] = str(val)
        cids = direct_ids(row)
        cpaths: list[str] = []
        for cid in cids:
            if cid in node_path_str:
                cpaths.append(node_path_str[cid])
            elif cid in by_id:
                cpaths.append(str(by_id[cid]["label"]))
        if not cpaths:
            for path in row.get("source_category_paths") or []:
                cpaths.append(" > ".join(seg["label"] for seg in path))
        lookup[row["item_id"]] = {
            "brand": attrs.get("brand"),
            "identifiers": list(row.get("identifiers") or []),
            "category_ids": cids,
            "category_paths": cpaths,
            "attributes": {str(k): str(v) for k, v in attrs.items()},
        }
    return lookup


def _candidate_record(
    candidate: CategoryCandidate,
    bundle: LoadedCategoryProfiles,
) -> PredictorCandidateRecord:
    by_id = bundle.snapshot.taxonomy.by_id
    path_labels = [by_id[nid].label for nid in candidate.path]
    if isinstance(candidate.confidence, HeuristicConfidence):
        return PredictorCandidateRecord(
            category_id=candidate.category_id,
            confidence_kind="heuristic",
            heuristic_strength=candidate.confidence.strength,
            probability=None,
            evidence_reasons=list(candidate.reasons),
            path_ids=list(candidate.path),
            path_labels=path_labels,
        )
    assert isinstance(candidate.confidence, CalibratedConfidence)
    return PredictorCandidateRecord(
        category_id=candidate.category_id,
        confidence_kind="calibrated",
        heuristic_strength=None,
        probability=float(candidate.confidence.probability),
        evidence_reasons=list(candidate.reasons),
        path_ids=list(candidate.path),
        path_labels=path_labels,
    )


async def capture_predictions(
    dataset: FrozenDataset,
    profiles_dir: Path,
    binding_summary_path: Path,
) -> dict[str, PredictorOutput]:
    """Run PersianCategoryResolver on the exact production catalog bundle for every query."""
    summary_raw = json.loads(binding_summary_path.read_bytes())
    summary = summary_raw.get("live_fixture", summary_raw)
    binding = CategoryBinding.model_validate_json(json.dumps(summary["catalog"]["binding"]))
    bundle = load_profile_bundle(profiles_dir / "catalog", binding)
    resolver = PersianCategoryResolver([bundle])
    runner = CategoryResolverRunner(resolver)
    scope = bundle.snapshot.profiles.scope
    claim = Claims(
        sub="p5-step6-eval",
        tenant_id=scope.tenant_id,
        source_id=scope.source_ids[0],
        credential_version=1,
        exp=1900000900,
        iat=1900000000,
        nbf=1900000000,
    )
    outputs: dict[str, PredictorOutput] = {}
    try:
        for query in dataset.queries:
            cquery = CategoryQuery(text=query.text)
            started = time.perf_counter()
            res = await runner.resolve(claim, cquery, bundle.snapshot.binding, bundle.snapshot)
            elapsed_ms = 1000.0 * (time.perf_counter() - started)
            replay = await runner.resolve(claim, cquery, bundle.snapshot.binding, bundle.snapshot)
            members = res.family.members if res.family else res.candidates
            cand_records = [_candidate_record(c, bundle) for c in members]
            by_id = bundle.snapshot.taxonomy.by_id
            pred_ids = [c.category_id for c in members]
            pred_paths = [" > ".join(by_id[p].label for p in c.path) for c in members]
            h_strength = next(
                (c.heuristic_strength for c in cand_records if c.heuristic_strength), None
            )
            prob = min(
                (c.probability for c in cand_records if c.probability is not None), default=None
            )
            outputs[query.query_id] = PredictorOutput(
                query_id=query.query_id,
                text=query.text,
                status=res.status,
                reason=res.reason,
                ranking_boost_applied=_confident(res),
                heuristic_strength=h_strength,
                probability=prob,
                predicted_category_ids=pred_ids,
                predicted_category_paths=pred_paths,
                family_label=res.family.label if res.family else None,
                family_member_ids=list(pred_ids) if res.family else [],
                candidates=cand_records,
                elapsed_ms=round(elapsed_ms, 4),
                deterministic_replay=(replay == res),
            )
    finally:
        if not await runner.aclose():
            raise RuntimeError("CategoryResolverRunner left unfinished background work")
    return outputs


class _CustomerSession:
    """Minimal loopback HTTP auth session that never requires server Settings secrets."""

    def __init__(self, login_client: httpx.Client, credential: dict[str, Any]) -> None:
        self._login_client = login_client
        self._credential = dict(credential)
        self._login()

    def _login(self) -> None:
        resp = self._login_client.post(
            "/v1/auth/login",
            json={"email": self._credential["email"], "password": self._credential["password"]},
            timeout=30.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        self._credential["access_token"] = payload["access_token"]
        self._credential["refresh_token"] = payload["refresh_token"]

    def ensure_token(self) -> str:
        token = self._credential.get("access_token")
        if isinstance(token, str) and token:
            claims = jwt.decode(token, options={"verify_signature": False})
            if float(claims.get("exp", 0)) > time.time() + 90:
                return token
        resp = self._login_client.post(
            "/v1/auth/refresh",
            json={"refresh_token": self._credential["refresh_token"]},
            timeout=30.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            self._credential["access_token"] = payload["access_token"]
            self._credential["refresh_token"] = payload["refresh_token"]
        else:
            self._login()
        return str(self._credential["access_token"])


def _post_json(
    client: httpx.Client,
    session: _CustomerSession,
    path: str,
    payload: dict[str, Any],
    *,
    key: str | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": "Bearer " + session.ensure_token()}
    if key:
        headers["Idempotency-Key"] = key
    resp = client.post(path, json=payload, headers=headers, timeout=30.0)
    if resp.status_code not in (200, 201, 202):
        raise RuntimeError(f"POST {path} -> HTTP {resp.status_code}")
    return dict(resp.json())


def _capture_single_search(
    client: httpx.Client,
    session: _CustomerSession,
    snapshot: dict[str, Any],
    lookup: dict[str, dict[str, Any]],
    *,
    query_id: str,
    text: str,
    config_name: Literal["A_lexical", "B_category"],
    size: int = 25,
) -> CapturedSearchRun:
    items: list[CapturedResultItem] = []
    context_token: str | None = None
    cursor: str | None = None
    item_total = 0
    pages = 0
    policy_digest: str | None = None
    generation_id: str | None = None
    replay_equal = True
    payload: dict[str, Any] = {"q": text, "size": size, "facet_groups": []}
    search_ms = 0.0
    try:
        while len(items) < size:
            key = str(uuid4())
            t0 = time.perf_counter()
            value = _post_json(client, session, "/v2/search", payload, key=key)
            search_ms += 1000.0 * (time.perf_counter() - t0)
            replay = _post_json(client, session, "/v2/search", payload, key=key)
            replay_equal &= value == replay
            if value["generation_id"] != snapshot["generation_id"]:
                raise RuntimeError("Generation ID drifted during paired capture")
            if value["total_scope"] != "indexed_pit_matches" or value["total_relation"] != "exact":
                raise RuntimeError("Unexpected total scope or relation during capture")
            policy_digest = str(value["policy"]["digest"])
            generation_id = str(value["generation_id"])
            item_total = int(value["item_total"])
            pages += 1
            context_token = (value.get("context") or {}).get("token") or context_token
            for raw_item in value["items"]:
                iid = str(raw_item["item_id"])
                meta = lookup.get(iid, {})
                items.append(
                    CapturedResultItem(
                        rank=len(items) + 1,
                        item_id=iid,
                        title=str(raw_item["title"]),
                        brand=meta.get("brand"),
                        identifiers=list(meta.get("identifiers") or []),
                        category_ids=list(meta.get("category_ids") or []),
                        category_paths=list(meta.get("category_paths") or []),
                        attributes=dict(meta.get("attributes") or {}),
                    )
                )
                if len(items) >= size:
                    break
            cursor = value.get("next_cursor")
            if not cursor:
                break
            payload = {"cursor": cursor}
        return CapturedSearchRun(
            query_id=query_id,
            text=text,
            config=config_name,
            item_total=item_total,
            returned_count=len(items),
            items=items,
            elapsed_ms=round(search_ms, 3),
            pages=pages,
            exhausted=not cursor,
            replay_equal=replay_equal,
            status_code=200,
            error=None,
            policy_digest=policy_digest,
            generation_id=generation_id,
        )
    except Exception as exc:  # noqa: BLE001 - record failed queries instead of dropping run
        return CapturedSearchRun(
            query_id=query_id,
            text=text,
            config=config_name,
            item_total=item_total,
            returned_count=len(items),
            items=items,
            elapsed_ms=round(search_ms, 3),
            pages=max(1, pages),
            exhausted=False,
            replay_equal=False,
            status_code=500,
            error=str(exc)[:300],
            policy_digest=policy_digest,
            generation_id=generation_id,
        )
    finally:
        if context_token:
            released = client.post(
                "/v2/search/contexts/release",
                json={"context": context_token},
                headers={"Authorization": "Bearer " + session.ensure_token()},
                timeout=30.0,
            )
            if released.status_code != 204:
                raise RuntimeError("Failed to release contextual search PIT context")


def capture_paired_runs(
    dataset: FrozenDataset,
    fixture_dir: Path,
    profiles_dir: Path,
    baseline_api: str,
    candidate_api: str,
    *,
    size: int = 25,
    transport_a: httpx.BaseTransport | None = None,
    transport_b: httpx.BaseTransport | None = None,
) -> tuple[
    dict[str, CapturedSearchRun],
    dict[str, CapturedSearchRun],
    dict[str, PredictorOutput],
]:
    """Capture paired lexical (A) & category-aware (B) searches plus predictor decisions."""
    _check_loopback(baseline_api)
    _check_loopback(candidate_api)

    snapshot = json.loads((fixture_dir / "snapshot.json").read_bytes())
    raw_cred = json.loads((fixture_dir / "customer.json").read_bytes())
    lookup = _catalog_lookup(
        fixture_dir / "sample.json", profiles_dir / "catalog" / "taxonomy.json"
    )

    predictions = asyncio.run(
        capture_predictions(dataset, profiles_dir, profiles_dir / "summary.json")
    )

    runs_a: dict[str, CapturedSearchRun] = {}
    runs_b: dict[str, CapturedSearchRun] = {}
    with (
        httpx.Client(base_url=baseline_api, trust_env=False, transport=transport_a) as client_a,
        httpx.Client(base_url=candidate_api, trust_env=False, transport=transport_b) as client_b,
    ):
        session = _CustomerSession(client_a, raw_cred)
        for query in dataset.queries:
            runs_a[query.query_id] = _capture_single_search(
                client_a,
                session,
                snapshot,
                lookup,
                query_id=query.query_id,
                text=query.text,
                config_name="A_lexical",
                size=size,
            )
            runs_b[query.query_id] = _capture_single_search(
                client_b,
                session,
                snapshot,
                lookup,
                query_id=query.query_id,
                text=query.text,
                config_name="B_category",
                size=size,
            )
    return runs_a, runs_b, predictions
