"""One typed offer predicate drives matching, selected offers and facet buckets."""

from datetime import datetime
from typing import Any

from search_platform.catalog.projection import ATTRIBUTE_TYPES, OFFER_TYPES, ROOT_TYPES
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.contracts.profile_search import NumericRange, ProfileSearchRequest


def invalid() -> AcceptanceError:
    return AcceptanceError(
        400, "INVALID_SEARCH_REQUEST", "Search request does not match its compiled profile."
    )


def field_type(path: str) -> str:
    if path in ("title", "item_id"):
        return "text" if path == "title" else "keyword"
    if path.startswith("attributes."):
        return ATTRIBUTE_TYPES[path.removeprefix("attributes.")]
    return (
        OFFER_TYPES[path.removeprefix("offers.")]
        if path.startswith("offers.")
        else ROOT_TYPES[path]
    )


def filter_clause(path: str, operator: str, value: Any) -> dict[str, Any]:
    kind = field_type(path)
    expected = {"keyword": str, "long": int, "boolean": bool}.get(kind)
    if operator == "exists":
        if type(value) is not bool:
            raise invalid()
        return (
            {"exists": {"field": path}}
            if value
            else {"bool": {"must_not": [{"exists": {"field": path}}]}}
        )
    if operator == "range":
        if kind != "long" or not isinstance(value, NumericRange):
            raise invalid()
        return {"range": {path: value.model_dump(exclude_none=True)}}
    values = value if isinstance(value, list) else [value]
    if expected is None or any(type(v) is not expected for v in values):
        raise invalid()
    enums = {
        "offers.stock_state": {"in_stock", "out_of_stock", "unknown"},
        "offers.condition": {"new", "used", "refurbished"},
    }
    if path in enums and any(v not in enums[path] for v in values):
        raise invalid()
    if path in (
        "offers.price_amount",
        "offers.discount_amount",
        "offers.delivery_days",
        "offers.amount_scale",
    ) and any(v < 0 for v in values):
        raise invalid()
    if operator == "in":
        return {"terms": {path: sorted(set(values))}}
    return {"term": {path: value}}


def clauses(
    artifact: CompiledLexicalRegistry, request: ProfileSearchRequest
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    configured = {f.name: f for f in artifact.filter_contract}
    root: list[dict[str, Any]] = []
    offer: list[dict[str, Any]] = []
    for f in request.filters:
        definition = configured.get(f.field)
        if definition is None or f.operator not in definition.operators:
            raise invalid()
        clause = filter_clause(definition.path, f.operator, f.value)
        if definition.path.startswith("attributes."):
            selector = attribute_selector(definition)
            if f.operator == "exists" and f.value is False:
                root.append(
                    {
                        "bool": {
                            "must_not": [
                                {
                                    "nested": {
                                        "path": "attributes",
                                        "query": {
                                            "bool": {
                                                "filter": selector
                                                + [{"exists": {"field": definition.path}}]
                                            }
                                        },
                                    }
                                }
                            ]
                        }
                    }
                )
            else:
                root.append(
                    {
                        "nested": {
                            "path": "attributes",
                            "query": {"bool": {"filter": selector + [clause]}},
                        }
                    }
                )
        else:
            (offer if definition.path.startswith("offers.") else root).append(clause)
        if definition.path == "offers.stock_state" and f.operator != "exists":
            offer.append({"range": {"offers.stock_verified_until": {"gt": "now"}}})
    offer.append({"term": {"offers.eligible": True}})
    offer.append({"range": {"offers.valid_until": {"gt": "now"}}})
    if artifact.index_contract.schema_version == "catalog-index-v2":
        offer.append({"range": {"offers.commercial_verified_until": {"gt": "now"}}})
        offer.append(
            {
                "bool": {
                    "should": [
                        {
                            "bool": {
                                "must_not": [{"exists": {"field": "offers.commercial_valid_from"}}]
                            }
                        },
                        {"range": {"offers.commercial_valid_from": {"lte": "now"}}},
                    ],
                    "minimum_should_match": 1,
                }
            }
        )
    price_used = any(
        configured[f.field].path in ("offers.price_amount", "offers.discount_amount")
        for f in request.filters
    ) or (
        request.sort is not None
        and any(
            f.name == request.sort.field
            and f.path in ("offers.price_amount", "offers.discount_amount")
            for f in artifact.sort_contract.fields
        )
    )
    if price_used and (request.currency is None or request.amount_scale is None):
        raise invalid()
    if request.currency is not None:
        offer.append({"term": {"offers.currency": request.currency}})
    if request.amount_scale is not None:
        offer.append({"term": {"offers.amount_scale": request.amount_scale}})
    return root, offer


def offer_scope_required(artifact: CompiledLexicalRegistry, request: ProfileSearchRequest) -> bool:
    fields = {f.name: f.path for f in artifact.registry_fields}
    return (
        any(fields.get(f.field, "").startswith("offers.") for f in request.filters)
        or any(fields.get(f, "").startswith("offers.") for f in request.facets)
        or (request.sort is not None and fields.get(request.sort.field, "").startswith("offers."))
    )


def matches(value: Any, operator: str, expected: Any) -> bool:
    if operator == "exists":
        return bool((value is not None and value != []) == expected)
    if value is None:
        return False
    values = value if isinstance(value, list) else [value]
    if operator == "equals":
        return expected in values
    if operator == "in":
        return any(v in expected for v in values)
    bounds = (
        expected.model_dump(exclude_none=True) if isinstance(expected, NumericRange) else expected
    )
    return any(
        all(
            {
                "gt": lambda v, b: v > b,
                "gte": lambda v, b: v >= b,
                "lt": lambda v, b: v < b,
                "lte": lambda v, b: v <= b,
            }[k](v, b)
            for k, b in bounds.items()
        )
        for v in values
    )


def qualifying_offers(
    hit: dict[str, Any],
    artifact: CompiledLexicalRegistry,
    request: ProfileSearchRequest,
    now: datetime,
) -> list[dict[str, Any]]:
    configured = {f.name: f.path for f in artifact.filter_contract}
    results = []
    for offer in hit.get("offers", []):
        if (
            not offer.get("eligible")
            or datetime.fromisoformat(offer["valid_until"].replace("Z", "+00:00")) <= now
        ):
            continue
        if (
            request.currency is not None
            and offer["currency"] != request.currency
            or request.amount_scale is not None
            and offer["amount_scale"] != request.amount_scale
        ):
            continue
        if artifact.index_contract.schema_version == "catalog-index-v2" and (
            offer.get("commercial_verified_until") is None
            or datetime.fromisoformat(offer["commercial_verified_until"].replace("Z", "+00:00"))
            <= now
            or offer.get("commercial_valid_from") is not None
            and datetime.fromisoformat(offer["commercial_valid_from"].replace("Z", "+00:00")) > now
        ):
            continue
        valid = True
        for f in request.filters:
            path = configured[f.field]
            if not path.startswith("offers."):
                continue
            key = path[7:]
            if not matches(offer.get(key), f.operator, f.value):
                valid = False
            if (
                key == "stock_state"
                and f.operator != "exists"
                and (
                    "stock_verified_until" not in offer
                    or datetime.fromisoformat(offer["stock_verified_until"].replace("Z", "+00:00"))
                    <= now
                )
            ):
                valid = False
        if valid:
            results.append(offer)
    return results


def values(
    hit: dict[str, Any], path: str, offers: list[dict[str, Any]], definition: Any = None
) -> set[str]:
    if path.startswith("attributes."):
        return attribute_values(hit, definition)
    raw = (
        [offer.get(path[7:]) for offer in offers]
        if path.startswith("offers.")
        else hit.get(path, [])
    )
    if not isinstance(raw, list):
        raw = [raw]
    flattened = [
        value for entry in raw for value in (entry if isinstance(entry, list) else [entry])
    ]
    return {str(v).lower() if isinstance(v, bool) else str(v) for v in flattened if v is not None}


def attribute_selector(definition: Any) -> list[dict[str, Any]]:
    kind = {
        "attributes.value_ids": "categorical",
        "attributes.numeric_scaled": "numeric",
        "attributes.boolean_value": "boolean",
        "attributes.text": "text",
    }[definition.path]
    clauses = [
        {"term": {"attributes.key": definition.attribute_key}},
        {"term": {"attributes.kind": kind}},
    ]
    if definition.attribute_unit is not None:
        clauses.extend(
            [
                {"term": {"attributes.unit": definition.attribute_unit}},
                {"term": {"attributes.numeric_scale": definition.attribute_scale}},
            ]
        )
    return clauses


def attribute_values(hit: dict[str, Any], definition: Any) -> set[str]:
    results = set()
    key = definition.path.removeprefix("attributes.")
    for attribute in hit.get("attributes", []):
        if (
            attribute["key"] != definition.attribute_key
            or definition.attribute_unit is not None
            and (
                attribute.get("unit") != definition.attribute_unit
                or attribute.get("numeric_scale") != definition.attribute_scale
            )
        ):
            continue
        raw = attribute.get(key)
        for value in raw if isinstance(raw, list) else [raw]:
            if value is not None:
                results.add(str(value).lower() if isinstance(value, bool) else str(value))
    return results
