"""Two top-five searches on one PIT, with no persisted cursor or wallet mutation."""

from typing import Any

from sqlalchemy import Engine

from search_platform.configuration.settings import Settings
from search_platform.contracts.search_tuning import AliasPreview
from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch
from search_platform.search import indexed
from search_platform.search.admission import execution_deadline
from search_platform.search.candidates import complete_shards, freeze_time
from search_platform.search.contextual_facets import bound
from search_platform.search.offer_retrieval import parse_page
from search_platform.search.tuning_preview_diagnostics import diagnostics
from search_platform.search.tuning_preview_state import prepare
from search_platform.tenancy.authentication import Claims


def _page(
    adapter: OpenSearch,
    settings: Settings,
    state: dict[str, Any],
    tenant: str,
    pit: str,
    name: str,
) -> dict[str, Any]:
    body = freeze_time(state[name], state["now"].isoformat())
    if state["suppressed"]:
        body["query"]["bool"].setdefault("must_not", []).append(
            {"terms": {"item_id": state["suppressed"]}}
        )
    query = {
        **body,
        "pit": {"id": pit},
        "size": state["size"],
        "track_total_hits": True,
        "_source": state["source_fields"],
    }
    bound(query, min(settings.search_batch_bytes, settings.search_memory_bytes // 64), "engine")
    payload = indexed._json(adapter, settings, query)
    hits = parse_page(
        adapter, payload, body, tenant, state["size"], winner_sorts=state["winner_sorts"]
    )
    total = payload["hits"].get("total")
    if (
        not isinstance(total, dict)
        or total.get("relation") != "eq"
        or type(total.get("value")) is not int
        or total["value"] < len(hits)
    ):
        raise EngineFailure("ENGINE_TOTAL_INEXACT")
    return {
        "item_total": total["value"],
        "items": [{"item_id": hit["item_id"], "title": hit["title"]} for hit in hits],
    }


def compare(
    engine: Engine, adapter: OpenSearch, settings: Settings, claims: Claims, request: AliasPreview
) -> dict[str, Any]:
    pit = None
    try:
        with (
            execution_deadline(settings.search_execution_seconds),
            indexed._budget(engine) as budget,
        ):
            state = prepare(engine, settings, claims, request, budget)
            response = adapter.request(
                "POST",
                f"/{state['generation']['physical_index']}/_search/point_in_time",
                params={
                    "keep_alive": f"{min(120, settings.search_cursor_seconds)}s",
                    "allow_partial_pit_creation": "false",
                },
                max_response_bytes=32768,
            )
            if response.status_code != 200:
                raise EngineFailure("ENGINE_PIT_UNAVAILABLE")
            payload = response.json()
            if (
                not isinstance(payload, dict)
                or not isinstance(payload.get("pit_id"), str)
                or not 1 <= len(payload["pit_id"]) <= 16384
            ):
                raise EngineFailure("ENGINE_PIT_INVALID")
            pit = payload["pit_id"]
            complete_shards(payload)
            result = {
                "q": request.q,
                "before": _page(adapter, settings, state, claims.tenant_id, pit, "before"),
                "after": _page(adapter, settings, state, claims.tenant_id, pit, "after"),
                "applied_rule_ids": state["applied_rule_ids"],
                "policy_revision": state["generation"]["policy_row"]["revision"],
                "active_compilation_id": state["generation"]["compilation_id"],
            }
            result["diagnostics"] = diagnostics(request, state, result)
            indexed._finalize(engine, budget, None)
            budget["released"] = True
            return result
    finally:
        if pit is not None:
            indexed._close(adapter, pit)
