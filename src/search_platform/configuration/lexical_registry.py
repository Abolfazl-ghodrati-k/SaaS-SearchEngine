"""Pure normalization and digest construction for lexical registry preview."""

import hashlib
import json

from search_platform.contracts.lexical_registry import (
    LexicalFieldPreview,
    LexicalRegistryCandidate,
    LexicalRegistryPreview,
    NormalizedLexicalRegistry,
)


def normalize(candidate: LexicalRegistryCandidate) -> NormalizedLexicalRegistry:
    fields = [
        LexicalFieldPreview(
            name=field.name,
            path=field.path,
            attribute_key=field.attribute_key,
            attribute_unit=field.attribute_unit,
            attribute_scale=field.attribute_scale,
            type=field.type,
            searchable=field.searchable,
            lexical_mode=(
                "analyzed"
                if field.searchable and field.type == "text"
                else "exact"
                if field.searchable
                else "disabled"
            ),
            weight=field.weight,
            filterable=field.filterable,
            filter_operators=(
                ["equals", "in", "exists", "range"]
                if field.type == "long"
                else ["equals", "exists"]
                if field.type == "boolean"
                else ["equals", "in", "exists"]
            )
            if field.filterable
            else [],
            facetable=field.facetable,
            facet_bucket_limit=field.facet_bucket_limit,
            sortable=field.sortable,
            sort_directions=["asc", "desc"] if field.sortable else [],
        )
        for field in sorted(candidate.fields, key=lambda value: value.name)
    ]
    return NormalizedLexicalRegistry(
        schema_version=candidate.schema_version,
        registry_id=candidate.registry_id,
        revision=candidate.revision,
        surface=candidate.surface,
        fields=fields,
        pagination=candidate.pagination,
        grouping=candidate.grouping,
        replicas=candidate.replicas,
    )


def digest(normalized: NormalizedLexicalRegistry) -> str:
    # Revision identity is bound alongside this digest; it is not semantic content.
    semantic = normalized.model_dump(mode="json", exclude={"registry_id", "revision"})
    encoded = json.dumps(
        semantic, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def preview(tenant_id: str, candidate: LexicalRegistryCandidate) -> LexicalRegistryPreview:
    normalized = normalize(candidate)
    return LexicalRegistryPreview(
        tenant_id=tenant_id,
        **normalized.model_dump(mode="python"),
        registry_digest=digest(normalized),
    )
