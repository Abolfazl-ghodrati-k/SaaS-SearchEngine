"""Validate candidates without recompiling the existing policy for every pair."""

import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from search_platform.configuration.query_aliases import ALIAS_SECTION_BYTES, compile_aliases
from search_platform.contracts.contextual_facets import QueryAliasRule
from search_platform.contracts.errors import AcceptanceError


def checker(rules: list[dict[str, Any]]) -> Callable[[dict[str, Any]], bool]:
    try:
        models = [QueryAliasRule.model_validate(rule) for rule in rules]
        normalized = compile_aliases(models)
    except (AcceptanceError, ValidationError, UnicodeError):
        return lambda _: False
    if len(rules) >= 256:
        return lambda _: False
    ids = {rule["id"] for rule in normalized}
    graph = {rule["source"]: rule["alternatives"] for rule in normalized}

    def size(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=True, allow_nan=False).encode())

    raw_size = size([model.model_dump(mode="json") for model in models])
    compiled_size = size(normalized)
    separator = 2 if rules else 0

    def valid(candidate: dict[str, Any]) -> bool:
        try:
            model = QueryAliasRule.model_validate(candidate)
            compiled = compile_aliases([model])[0]
        except (AcceptanceError, ValidationError, UnicodeError):
            return False
        if compiled["id"] in ids or compiled["source"] in graph:
            return False
        if (
            raw_size + separator + size(model.model_dump(mode="json")) > ALIAS_SECTION_BYTES
            or compiled_size + separator + size(compiled) > ALIAS_SECTION_BYTES
        ):
            return False
        # The verified old graph is acyclic. A new source creates a cycle only
        # if one of its targets can reach it through existing mappings.
        stack = list(compiled["alternatives"])
        visited: set[str] = set()
        while stack:
            value = stack.pop()
            if value == compiled["source"]:
                return False
            if value not in visited:
                visited.add(value)
                stack.extend(graph.get(value, []))
        return True

    return valid
