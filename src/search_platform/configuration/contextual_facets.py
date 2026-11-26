"""Deterministic companion compiler. No lexical artifact mutation or engine I/O."""

import hashlib
import json
from typing import Any

from search_platform.configuration.query_aliases import compile_aliases
from search_platform.contracts.contextual_facets import ContextualFacetPolicy
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.indexing.document import canonical_json


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


def jsonb_bound(value: Any) -> int:
    # ASCII escapes bound PostgreSQL UTF-8 output too, including JSONB's spaces.
    return len(json.dumps(value, ensure_ascii=True, allow_nan=False).encode())


def invalid(message: str) -> AcceptanceError:
    return AcceptanceError(422, "INVALID_CONTEXTUAL_POLICY", message)


def unique(values: list[Any]) -> None:
    if len(values) != len(set(values)):
        raise invalid("Duplicate policy identity or priority.")


def compile_policy(
    policy: ContextualFacetPolicy, artifact: CompiledLexicalRegistry
) -> dict[str, Any]:
    raw = policy.model_dump(mode="json")
    if raw["taxonomy"]:
        raw["taxonomy"]["nodes"].sort(key=lambda n: (n["priority"], n["id"]))
    raw["global_facets"].sort(key=lambda f: f["priority"])
    raw["scopes"].sort(key=lambda s: s["id"])
    for s in raw["scopes"]:
        s["facets"].sort(key=lambda f: f["priority"])
        s["attribute_filter_fields"].sort()

    def strings(value: Any) -> None:
        if isinstance(value, str):
            try:
                byte_length = len(value.encode("utf-8"))
            except UnicodeError as exc:
                raise invalid("Policy must contain valid UTF-8.") from exc
            if any(ord(c) < 32 or ord(c) == 127 for c in value) or byte_length > 512:
                raise invalid("Policy IDs must be control-free UTF-8 and at most 512 bytes.")
        elif isinstance(value, dict):
            for v in value.values():
                strings(v)
        elif isinstance(value, list):
            for v in value:
                strings(v)

    strings(raw)
    if policy.schema_version == "1.1":
        raw["query_aliases"] = compile_aliases(policy.query_aliases)
    registry = {f.name: f for f in artifact.registry_fields}
    filters = {f.name: f for f in artifact.filter_contract}
    facets = {f.name: f for f in artifact.facet_contract}
    properties = {f.path: f for f in artifact.index_contract.properties}
    nodes = {n.id: n for n in policy.taxonomy.nodes} if policy.taxonomy else {}
    unique([n.id for n in policy.taxonomy.nodes] if policy.taxonomy else [])
    unique([n.priority for n in nodes.values()])
    for node in nodes.values():
        seen: set[str] = set()
        current = node
        while True:
            if current.id in seen or len(seen) >= 32:
                raise invalid("Taxonomy cycle or depth exceeds 32.")
            seen.add(current.id)
            if current.parent is None:
                break
            if current.parent not in nodes:
                raise invalid("Taxonomy parent is absent.")
            current = nodes[current.parent]
    if policy.scopes or policy.category_field:
        field = registry.get(policy.category_field or "")
        prop = properties.get("category_direct_ids")
        if (
            not nodes
            or field is None
            or field.path != "category_direct_ids"
            or field.indexed_type != "keyword"
            or field.name not in filters
            or field.name not in facets
            or prop is None
            or not prop.indexed
            or not prop.doc_values
        ):
            raise invalid(
                "Scoped policy requires indexed direct category filter and facet capabilities."
            )
    unique([s.id for s in policy.scopes])
    unique([s.root_category_id for s in policy.scopes])
    unique([s.profile_id for s in policy.scopes if s.profile_id is not None])
    members: dict[str, list[str]] = {}
    for member_scope in policy.scopes:
        if member_scope.root_category_id not in nodes:
            raise invalid("Scope root is absent.")
        ids = {member_scope.root_category_id}
        if member_scope.include_descendants:
            for node in nodes.values():
                current = node
                while current.parent is not None:
                    if current.parent == member_scope.root_category_id:
                        ids.add(node.id)
                        break
                    current = nodes[current.parent]
        members[member_scope.id] = sorted(ids)
        if len(ids) > 256:
            raise invalid("Scope membership exceeds 256.")
        if member_scope.profile_id is None and (
            member_scope.facets
            or member_scope.default_facets
            or member_scope.attribute_filter_fields
        ):
            raise invalid("Unavailable profile must have empty attribute configuration.")
        unique(member_scope.attribute_filter_fields)
        for name in member_scope.attribute_filter_fields:
            f = registry.get(name)
            if (
                f is None
                or not f.path.startswith("attributes.")
                or (
                    name not in filters
                    and not any(v.name == name for v in artifact.sort_contract.fields)
                )
            ):
                raise invalid("Attribute eligibility requires registered filter/sort capabilities.")
    if sum(map(len, members.values())) > 2048:
        raise invalid("Total scope memberships exceed 2048.")
    descriptors: dict[str, Any] = {}
    for scope in [None, *policy.scopes]:
        definitions = policy.global_facets if scope is None else scope.facets
        for definition in definitions:
            if definition.id == "attributes" or definition.id in descriptors:
                raise invalid("Facet IDs must be unique across the bundle.")
            f = registry.get(definition.field)
            ff = facets.get(definition.field)
            fl = filters.get(definition.field)
            if f is None or ff is None or fl is None:
                raise invalid("Facet requires registered filter and facet capabilities.")

            def selector(x: Any) -> tuple[Any, ...]:
                return (x.path, x.attribute_key, x.attribute_unit, x.attribute_scale)

            if selector(f) != selector(ff) or selector(f) != selector(fl):
                raise invalid("Typed selector mismatch.")
            if scope is None and f.path not in ("brand_id", "category_direct_ids"):
                raise invalid("Only direct category and brand may be global.")
            if scope is not None and (
                f.path not in ("attributes.value_ids", "attributes.boolean_value")
                or f.name not in scope.attribute_filter_fields
            ):
                raise invalid("Attribute facets require eligible categorical or boolean fields.")
            domain = definition.domain
            if domain.kind == "fixed_scopes":
                if (
                    f.path != "category_direct_ids"
                    or f.name != policy.category_field
                    or any(v not in members for v in domain.scope_ids)
                ):
                    raise invalid("Category navigation requires configured scopes.")
                unique(domain.scope_ids)
                values: list[Any] = list(domain.scope_ids)
            elif domain.kind == "fixed":
                if f.path == "category_direct_ids":
                    raise invalid("Category navigation uses explicit scopes.")
                values = list(domain.values)
                unique(values)
                for value in values:
                    if (
                        (
                            f.indexed_type == "keyword"
                            and (type(value) is not str or not 1 <= len(value) <= 128)
                        )
                        or (f.indexed_type == "boolean" and type(value) is not bool)
                        or f.indexed_type not in ("keyword", "boolean")
                    ):
                        raise invalid("Fixed value type does not match field.")
            else:
                values = []
                if f.indexed_type != "keyword" or f.path == "category_direct_ids":
                    raise invalid("Open domain requires a keyword brand/attribute.")
            if len(values) > definition.initial_limit:
                raise invalid("Fixed domain must fit initial_limit.")
            descriptors[definition.id] = {
                **definition.model_dump(mode="json"),
                "selector": f.model_dump(mode="json"),
                "scope": scope.id if scope else None,
            }
    if len(descriptors) > 16:
        raise invalid("At most 16 facet IDs are supported.")
    for scope in [None, *policy.scopes]:
        applicable = policy.global_facets + (scope.facets if scope else [])
        unique([f.priority for f in applicable])
        defaults = policy.default_global_facets + (scope.default_facets if scope else [])
        unique(defaults)
        if len(defaults) > 4 or any(v not in {f.id for f in applicable} for v in defaults):
            raise invalid("Invalid default facet set.")
    bundle = {
        "compiler_version": policy.schema_version,
        "normalized": raw,
        "members": members,
        "facets": descriptors,
    }
    if jsonb_bound(bundle) > 262144:
        raise invalid("Policy bundle exceeds 256 KiB.")
    return bundle
