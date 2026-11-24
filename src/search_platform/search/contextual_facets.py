"""Bounded exact aggregation construction, resolution and atomic parsing for v2."""

from typing import Any

from search_platform.configuration.contextual_facets import digest, jsonb_bound
from search_platform.contracts.contextual_facets import ContextualFirst
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    CompiledLexicalRegistry,
    CompiledRegistryField,
)
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.contracts.text_matching import TextMode
from search_platform.infrastructure.opensearch import EngineFailure
from search_platform.search.catalog_profile import attribute_selector
from search_platform.search.profile import compile_query
from search_platform.search.text_matching import expansion as text_expansion


def fail(code: str) -> AcceptanceError:
    return AcceptanceError(422, code, "Request does not match the contextual policy.")


def limit(stage: str, maximum: int) -> AcceptanceError:
    return AcceptanceError(
        422,
        "SEARCH_RESPONSE_LIMIT",
        "Response exceeds its byte limit.",
        details={"stage": stage, "limit": maximum},
    )


def bound(value: Any, maximum: int, stage: str) -> None:
    if jsonb_bound(value) > maximum:
        raise limit(stage, maximum)


def resolve(
    artifact: CompiledLexicalRegistry, bundle: dict[str, Any], request: ContextualFirst
) -> tuple[ProfileSearchRequest, dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    policy = bundle["normalized"]
    scopes = {s["id"]: s for s in policy["scopes"]}
    if any(s not in scopes for s in request.category_scopes):
        raise fail("FACET_CATEGORY_INVALID")
    scope = scopes[request.category_scopes[0]] if len(request.category_scopes) == 1 else None
    profile = scope["profile_id"] if scope else None
    if request.profile_id is not None and request.profile_id != profile:
        raise fail("FACET_PROFILE_MISMATCH")
    fields = {f.name: f for f in artifact.registry_fields}
    for name in [f.field for f in request.filters] + ([request.sort.field] if request.sort else []):
        field = fields.get(name)
        if field is None:
            raise fail("FACET_PROFILE_MISMATCH")
        if field.path in ("category_ids", "category_direct_ids") and any(
            f.field == name for f in request.filters
        ):
            raise fail("FACET_CATEGORY_INVALID")
        if field.path.startswith("attributes."):
            if profile is None:
                raise fail("FACET_CATEGORY_REQUIRED")
            assert scope is not None
            if name not in scope["attribute_filter_fields"]:
                raise fail("FACET_PROFILE_MISMATCH")
    applicable = {
        k: v
        for k, v in bundle["facets"].items()
        if v["scope"] is None or scope and v["scope"] == scope["id"] and profile is not None
    }
    requested = (
        {f.id: f.limit for f in request.facet_groups}
        if request.facet_groups is not None
        else dict.fromkeys(
            policy["default_global_facets"] + (scope["default_facets"] if scope and profile else [])
        )
    )
    if len(requested) > 4:
        raise fail("INVALID_SEARCH_REQUEST")
    groups = []
    selected_count = 0
    for name, requested_limit in requested.items():
        if name not in bundle["facets"]:
            raise fail("FACET_PROFILE_MISMATCH")
        definition = bundle["facets"][name]
        if name not in applicable:
            raise fail("FACET_CATEGORY_REQUIRED" if profile is None else "FACET_PROFILE_MISMATCH")
        definition = {**definition, "limit": requested_limit or definition["initial_limit"]}
        domain = definition["domain"]
        values = domain.get("values", domain.get("scope_ids", []))
        if len(values) > definition["limit"]:
            raise fail("INVALID_SEARCH_REQUEST")
        selected: set[Any] = set()
        if domain["kind"] == "fixed_scopes":
            selected.update(request.category_scopes)
        for f in request.filters:
            if f.field == definition["field"] and f.operator in ("equals", "in"):
                selected.update(f.value if isinstance(f.value, list) else [f.value])
        expected_type = bool if definition["selector"]["indexed_type"] == "boolean" else str
        for value in selected:
            if type(value) is not expected_type:
                raise fail("FACET_PROFILE_MISMATCH")
            if isinstance(value, str):
                try:
                    valid = (
                        1 <= len(value) <= 128
                        and len(value.encode("utf-8")) <= 512
                        and not any(ord(c) < 32 or ord(c) == 127 for c in value)
                    )
                except UnicodeError:
                    valid = False
                if not valid:
                    raise fail("FACET_PROFILE_MISMATCH")
        if domain["kind"] != "open_keyword" and any(v not in values for v in selected):
            raise fail("FACET_PROFILE_MISMATCH")
        definition["selected"] = (
            [v for v in values if v in selected] if values else sorted(selected)
        )
        selected_count += len(selected)
        groups.append(definition)
    if selected_count > 32:
        raise fail("INVALID_SEARCH_REQUEST")
    groups.sort(key=lambda g: g["priority"])
    availability = [
        {"id": v["id"], "status": "available" if v["id"] in requested else "not_requested"}
        for v in sorted(applicable.values(), key=lambda g: g["priority"])
    ]
    if profile is None:
        availability.append(
            {
                "id": "attributes",
                "status": "not_applicable",
                "reason": "profile_unavailable" if scope else "single_category_required",
            }
        )
    if len(availability) > 16:
        raise fail("INVALID_SEARCH_REQUEST")
    bound(availability, 8192, "session_state")
    request_values = request.model_dump(mode="json")
    request_values["filters"] = [
        f.model_dump(mode="json", exclude_none=True) for f in request.filters
    ]
    profile_request = ProfileSearchRequest(
        **{
            k: v
            for k, v in request_values.items()
            if k
            in (
                "q",
                "protected_identifiers",
                "filters",
                "sort",
                "size",
                "grouping",
                "currency",
                "amount_scale",
            )
        }
    )
    # Full query validation/construction occurs once in scoped_query before acquire.
    size = profile_request.size or artifact.pagination_contract.default_size
    if size > artifact.pagination_contract.maximum_size:
        from search_platform.search.profile import invalid

        raise invalid()
    members = sorted({v for s in request.category_scopes for v in bundle["members"][s]})
    binding = {
        "profile": profile,
        "taxonomy": policy["taxonomy"],
        "members_digest": digest(members),
        "groups": [{"id": g["id"], "limit": g["limit"]} for g in groups],
        "explore": request.explore_facets,
    }
    # Only taxonomy identity belongs in a session, never the full graph.
    binding["taxonomy"] = (
        {k: policy["taxonomy"][k] for k in ("id", "revision")} if policy["taxonomy"] else None
    )
    normalized = request_values
    normalized.update(size=size, facet_groups=binding["groups"])
    bound(normalized, 16384, "session_state")
    bound(binding, 8192, "session_state")
    return profile_request, normalized, binding, groups


def scoped_query(
    artifact: CompiledLexicalRegistry,
    request: ProfileSearchRequest,
    tenant: str,
    bundle: dict[str, Any],
    normalized: dict[str, Any],
) -> dict[str, Any]:
    mode: TextMode = normalized.get("text_mode", "any_words")
    expansion = text_expansion(
        request.q,
        bundle["normalized"].get("query_aliases", []),
        request.protected_identifiers,
        mode,
    )
    body, _, _ = compile_query(
        artifact, request, tenant, analyzed_alternatives=expansion.queries[1:], text_mode=mode
    )
    if normalized["category_scopes"]:
        members = sorted({v for s in normalized["category_scopes"] for v in bundle["members"][s]})
        body["query"]["bool"]["filter"].append({"terms": {"category_direct_ids": members}})
    return body


def _predicate(group: dict[str, Any], value: Any, members: dict[str, list[str]]) -> dict[str, Any]:
    if group["domain"]["kind"] == "fixed_scopes":
        return {"terms": {"category_direct_ids": members[value]}}
    return {"term": {group["selector"]["path"]: value}}


def aggregation(
    group: dict[str, Any],
    members: dict[str, list[str]],
    *,
    after: dict[str, Any] | None = None,
    more: bool = False,
) -> dict[str, Any]:
    nested = group["selector"]["path"].startswith("attributes.")
    domain = group["domain"]
    if domain["kind"] == "open_keyword":
        composite: dict[str, Any] = {
            "size": group["browse_size"] if more else group["limit"],
            "sources": [{"value": {"terms": {"field": group["selector"]["path"], "order": "asc"}}}],
        }
        if after is not None:
            composite["after"] = after
        window: dict[str, Any] = {"composite": composite}
    else:
        values = domain.get("values", domain.get("scope_ids"))
        window = {
            "filters": {
                "filters": {f"v{i}": _predicate(group, v, members) for i, v in enumerate(values)}
            }
        }
    if nested:
        window["aggs"] = {"items": {"reverse_nested": {}}}
    children: dict[str, Any] = {"window": window}
    if group["selected"] and not more:
        selected: dict[str, Any] = {
            "filters": {
                "filters": {
                    f"v{i}": _predicate(group, v, members) for i, v in enumerate(group["selected"])
                }
            }
        }
        if nested:
            selected["aggs"] = {"items": {"reverse_nested": {}}}
        children["selected"] = selected
    if nested:
        field = CompiledRegistryField.model_validate(group["selector"])
        return {
            "nested": {"path": "attributes"},
            "aggs": {
                "typed": {
                    "filter": {"bool": {"filter": attribute_selector(field)}},
                    "aggs": children,
                }
            },
        }
    return {"filter": {"match_all": {}}, "aggs": children}


def parse(
    group: dict[str, Any],
    payload: Any,
    total: int,
    *,
    after: dict[str, Any] | None = None,
    more: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    def bad() -> None:
        raise EngineFailure("ENGINE_FACET_RESPONSE_INVALID")

    nested = group["selector"]["path"].startswith("attributes.")
    try:
        source = payload["typed"] if nested else payload

        def count(bucket: Any) -> int:
            value = bucket["items"]["doc_count"] if nested else bucket["doc_count"]
            if type(value) is not int or not 0 <= value <= total:
                bad()
            return int(value)

        window = source["window"]
        domain = group["domain"]
        output = None
        if domain["kind"] == "open_keyword":
            raw = window["buckets"]
            if not isinstance(raw, list) or len(raw) > (
                group["browse_size"] if more else group["limit"]
            ):
                bad()
            previous = after["value"] if after else None
            buckets = []
            for bucket in raw:
                if set(bucket["key"]) != {"value"}:
                    bad()
                value = bucket["key"]["value"]
                if (
                    type(value) is not str
                    or not 1 <= len(value) <= 128
                    or len(value.encode()) > 512
                    or any(ord(c) < 32 or ord(c) == 127 for c in value)
                ):
                    bad()
                if previous is not None and value.encode() <= previous.encode():
                    bad()
                buckets.append({"value": value, "count": count(bucket)})
                previous = value
            if "after_key" in window:
                output = window["after_key"]
                if (
                    not isinstance(output, dict)
                    or set(output) != {"value"}
                    or type(output["value"]) is not str
                    or not 1 <= len(output["value"]) <= 128
                    or len(output["value"].encode()) > 512
                    or any(ord(c) < 32 or ord(c) == 127 for c in output["value"])
                ):
                    bad()
                if (
                    after
                    and output["value"].encode() <= after["value"].encode()
                    or buckets
                    and output["value"].encode() < buckets[-1]["value"].encode()
                ):
                    bad()
            complete = not buckets or output is None
            reason = "exhausted" if complete else "window"
        else:
            values = domain.get("values", domain.get("scope_ids"))
            raw = window["buckets"]
            if set(raw) != {f"v{i}" for i in range(len(values))}:
                bad()
            buckets = [{"value": v, "count": count(raw[f"v{i}"])} for i, v in enumerate(values)]
            complete, reason = True, "fixed_domain"
        selected = []
        if group["selected"] and not more:
            raw = source["selected"]["buckets"]
            if set(raw) != {f"v{i}" for i in range(len(group["selected"]))}:
                bad()
            selected = [
                {"value": v, "count": count(raw[f"v{i}"])} for i, v in enumerate(group["selected"])
            ]
        result = {
            "id": group["id"],
            "state": "values" if any(b["count"] for b in buckets + selected) else "empty",
            "buckets": buckets,
            "selected": selected,
            "count_relation": "eq",
            "count_unit": "item",
            "count_scope": "indexed_pit_matches",
            "filter_semantics": "all_selected",
            "domain_scope": "matching_indexed_values"
            if domain["kind"] == "open_keyword"
            else "configured_finite",
            "order": "native_key_asc" if domain["kind"] == "open_keyword" else "configured",
            "complete": complete,
            "completion_reason": reason,
            "more_cursor": None,
        }
        return result, output
    except (KeyError, TypeError, AttributeError, UnicodeError, ValueError) as exc:
        raise EngineFailure("ENGINE_FACET_RESPONSE_INVALID") from exc
