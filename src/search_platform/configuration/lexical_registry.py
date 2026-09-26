"""Pure normalization and digest construction for lexical registry preview."""

import hashlib
import json

from search_platform.contracts.lexical_registry import (
    LexicalFieldPreview,
    LexicalRegistryCandidate,
    LexicalRegistryPreview,
)


def preview(tenant_id: str, candidate: LexicalRegistryCandidate) -> LexicalRegistryPreview:
    fields = [
        LexicalFieldPreview(
            name=field.name,
            path=field.path,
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
            filter_operators=["equals", "in", "exists"] if field.filterable else [],
            facetable=field.facetable,
            facet_bucket_limit=field.facet_bucket_limit,
            sortable=field.sortable,
            sort_directions=["asc", "desc"] if field.sortable else [],
        )
        for field in sorted(candidate.fields, key=lambda value: value.name)
    ]
    normalized = {
        "schema_version": candidate.schema_version,
        "registry_id": candidate.registry_id,
        "revision": candidate.revision,
        "surface": candidate.surface,
        "fields": [field.model_dump(mode="json") for field in fields],
        "pagination": candidate.pagination.model_dump(mode="json"),
        "deterministic_tie_break": "item_id:asc",
    }
    encoded = json.dumps(
        normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return LexicalRegistryPreview(
        tenant_id=tenant_id,
        **normalized,
        registry_digest="sha256:" + hashlib.sha256(encoded).hexdigest(),
    )
