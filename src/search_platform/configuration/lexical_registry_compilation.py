"""Pure deterministic compiler for immutable lexical registry schema 1.0."""

import hashlib
import json

from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import (
    CompiledAnalyzer,
    CompiledFacetField,
    CompiledFilterField,
    CompiledIndexContract,
    CompiledIndexProperty,
    CompiledIndexSettings,
    CompiledLexicalRegistry,
    CompiledMandatoryFilter,
    CompiledPaginationContract,
    CompiledPlatformField,
    CompiledRegistryField,
    CompiledSearchContract,
    CompiledSearchField,
    CompiledSortContract,
    CompiledSortField,
    LexicalFieldPreview,
    NormalizedLexicalRegistry,
    PaginationPolicy,
)

COMPILER_VERSION = "1.1"
ARTIFACT_SCHEMA_VERSION = "1.0"

SUPPORTED_REGISTRY_PROPERTIES = {
    "schema_version",
    "grouping",
    "replicas",
    "registry_id",
    "revision",
    "surface",
    "fields",
    "pagination",
    "deterministic_tie_break",
}
SUPPORTED_FIELD_PROPERTIES = {
    "name",
    "path",
    "attribute_key",
    "attribute_unit",
    "attribute_scale",
    "type",
    "searchable",
    "lexical_mode",
    "weight",
    "filterable",
    "filter_operators",
    "facetable",
    "facet_bucket_limit",
    "sortable",
    "sort_directions",
}
SUPPORTED_PAGINATION_PROPERTIES = {"mode", "default_size", "maximum_size"}


def _unsupported(message: str) -> AcceptanceError:
    return AcceptanceError(422, "COMPILER_INPUT_UNSUPPORTED", message)


def _platform_fields() -> list[CompiledPlatformField]:
    definitions = (
        ("schema_version", "keyword", "schema_marker"),
        ("tenant_id", "keyword", "tenant_isolation"),
        ("item_id", "keyword", "item_identity"),
        ("incarnation", "keyword", "incarnation_fence"),
        ("canonical_revision", "long", "canonical_revision_fence"),
        ("projection_revision", "long", "projection_revision_fence"),
        ("projection_hash", "keyword", "projection_integrity"),
        ("lifecycle", "keyword", "lifecycle_eligibility"),
        ("searchable", "boolean", "search_eligibility"),
    )
    return [
        CompiledPlatformField(path=path, indexed_type=indexed_type, responsibility=responsibility)
        for path, indexed_type, responsibility in sorted(definitions)
    ]


def _registry_field(field: LexicalFieldPreview) -> CompiledRegistryField:
    return CompiledRegistryField(
        name=field.name,
        path=field.path,
        attribute_key=field.attribute_key,
        attribute_unit=field.attribute_unit,
        attribute_scale=field.attribute_scale,
        indexed_type=field.type,
        lexical_mode=field.lexical_mode,
        analyzer="catalog_text_v1" if field.lexical_mode == "analyzed" else None,
        searchable=field.searchable,
        boost=field.weight,
        filterable=field.filterable,
        filter_operators=field.filter_operators,
        facetable=field.facetable,
        facet_bucket_limit=field.facet_bucket_limit,
        sortable=field.sortable,
        sort_directions=field.sort_directions,
    )


def _index_properties(fields: list[LexicalFieldPreview]) -> list[CompiledIndexProperty]:
    title = next((field for field in fields if field.path == "title"), None)
    definitions: list[tuple[str, str, bool, bool, str | None]] = [
        ("schema_version", "keyword", True, True, None),
        ("tenant_id", "keyword", True, True, None),
        ("item_id", "keyword", True, True, None),
        ("incarnation", "keyword", True, True, None),
        ("canonical_revision", "long", True, True, None),
        ("projection_revision", "long", True, True, None),
        ("projection_hash", "keyword", True, True, None),
        ("lifecycle", "keyword", True, True, None),
        ("searchable", "boolean", True, True, None),
        (
            "title",
            "text",
            title is not None and title.searchable,
            False,
            "catalog_text_v1" if title is not None and title.searchable else None,
        ),
    ]
    return [
        CompiledIndexProperty(
            path=path,
            indexed_type=indexed_type,
            indexed=indexed,
            doc_values=doc_values,
            analyzer=analyzer,
        )
        for path, indexed_type, indexed, doc_values, analyzer in sorted(definitions)
    ]


def compile_registry(
    registry: NormalizedLexicalRegistry, compiler_version: str = "1.0"
) -> CompiledLexicalRegistry:
    if set(NormalizedLexicalRegistry.model_fields) != SUPPORTED_REGISTRY_PROPERTIES:
        raise _unsupported("Compiler policy does not cover every registry property.")
    if set(LexicalFieldPreview.model_fields) != SUPPORTED_FIELD_PROPERTIES:
        raise _unsupported("Compiler policy does not cover every registry field property.")
    if set(PaginationPolicy.model_fields) != SUPPORTED_PAGINATION_PROPERTIES:
        raise _unsupported("Compiler policy does not cover every pagination property.")
    if registry.schema_version != "1.0" or registry.surface != "catalog":
        raise _unsupported("Registry schema or surface is not supported by compiler 1.0.")
    if registry.pagination.mode != "cursor" or registry.deterministic_tie_break != "item_id:asc":
        raise _unsupported("Pagination or tie-break contract is not supported by compiler 1.0.")

    if registry.replicas is not None and compiler_version != "1.1":
        raise _unsupported("Replica configuration requires compiler 1.1.")
    fields = sorted(registry.fields, key=lambda value: value.name)
    searchable: list[CompiledSearchField] = []
    for field in fields:
        if not field.searchable:
            continue
        if field.weight is None:
            raise _unsupported("A searchable field must have an explicit normalized weight.")
        searchable.append(
            CompiledSearchField(
                name=field.name,
                path=field.path,
                attribute_key=field.attribute_key,
                attribute_unit=field.attribute_unit,
                attribute_scale=field.attribute_scale,
                query_mode="match" if field.lexical_mode == "analyzed" else "term",
                analyzer="catalog_text_v1" if field.lexical_mode == "analyzed" else None,
                boost=field.weight,
            )
        )
    if not searchable:
        raise _unsupported("Compiler requires at least one searchable field.")

    filters = [
        CompiledFilterField(
            name=field.name,
            path=field.path,
            operators=field.filter_operators,
            attribute_key=field.attribute_key,
            attribute_unit=field.attribute_unit,
            attribute_scale=field.attribute_scale,
        )
        for field in fields
        if field.filterable
    ]
    facets = [
        CompiledFacetField(
            name=field.name,
            path=field.path,
            attribute_key=field.attribute_key,
            attribute_unit=field.attribute_unit,
            attribute_scale=field.attribute_scale,
            bucket_limit=field.facet_bucket_limit,
        )
        for field in fields
        if field.facetable and field.facet_bucket_limit is not None
    ]
    sorts = [
        CompiledSortField(
            name=field.name,
            path=field.path,
            directions=field.sort_directions,
            attribute_key=field.attribute_key,
            attribute_unit=field.attribute_unit,
            attribute_scale=field.attribute_scale,
        )
        for field in fields
        if field.sortable
    ]
    analyzer_required = any(
        field.lexical_mode == "analyzed" for field in fields if field.searchable
    )
    analyzers = (
        [
            CompiledAnalyzer(
                name="catalog_text_v1",
                char_filters=["zwnj_space"],
                tokenizer="standard",
                token_filters=[
                    "lowercase",
                    "decimal_digit",
                    "arabic_normalization",
                    "persian_normalization",
                ],
            )
        ]
        if analyzer_required
        else []
    )
    artifact = CompiledLexicalRegistry(
        registry_schema_version=registry.schema_version,
        grouping=registry.grouping,
        surface=registry.surface,
        platform_fields=_platform_fields(),
        registry_fields=[_registry_field(field) for field in fields],
        search_contract=CompiledSearchContract(
            fields=searchable,
            mandatory_filters=[
                CompiledMandatoryFilter(path="lifecycle", value="active"),
                CompiledMandatoryFilter(path="searchable", value=True),
                CompiledMandatoryFilter(path="tenant_id", value="authenticated_tenant"),
            ],
        ),
        filter_contract=filters,
        facet_contract=facets,
        sort_contract=CompiledSortContract(fields=sorts),
        pagination_contract=CompiledPaginationContract(
            mode=registry.pagination.mode,
            default_size=registry.pagination.default_size,
            maximum_size=registry.pagination.maximum_size,
        ),
        index_contract=CompiledIndexContract(
            settings=CompiledIndexSettings(
                analyzers=analyzers, number_of_replicas=registry.replicas or 0
            ),
            properties=_index_properties(fields),
        ),
    )

    if registry.grouping is not None and compiler_version != "1.1":
        raise _unsupported("Grouping recipes require compiler 1.1.")
    if any(field.path not in ("title", "item_id") for field in fields):
        if compiler_version != "1.1":
            raise _unsupported("Rich catalog profiles require compiler 1.1.")
        from search_platform.catalog.projection import OFFER_TYPES_V1, ROOT_TYPES, ROOT_TYPES_V1

        extended = any(
            field.path.startswith("attributes.")
            or field.path in set(ROOT_TYPES) - set(ROOT_TYPES_V1)
            or field.path.startswith("offers.")
            and field.path[7:] not in OFFER_TYPES_V1
            for field in fields
        )
        artifact.index_contract.schema_version = (
            "catalog-index-v2" if extended else "catalog-index-v1"
        )
        roots = ROOT_TYPES if extended else ROOT_TYPES_V1
        for path, kind in sorted(roots.items()):
            artifact.index_contract.properties.append(
                CompiledIndexProperty(
                    path=path,
                    indexed_type=kind,
                    indexed=True,
                    doc_values=kind != "text",
                    analyzer="catalog_text_v1" if kind == "text" else None,
                )
            )
        for path, kind in [("offers", "nested"), ("catalog_dependencies", "object")] + (
            [("attributes", "nested")] if extended else []
        ):
            artifact.index_contract.properties.append(
                CompiledIndexProperty(
                    path=path,
                    indexed_type=kind,
                    indexed=kind == "nested",
                    doc_values=False,
                    analyzer=None,
                )
            )

    if compiler_version == "1.1":
        for registry_field in artifact.registry_fields:
            if registry_field.analyzer is not None:
                registry_field.analyzer = "catalog_text_v2"
        for search_field in artifact.search_contract.fields:
            if search_field.analyzer is not None:
                search_field.analyzer = "catalog_text_v2"
        for property_field in artifact.index_contract.properties:
            if property_field.analyzer is not None:
                property_field.analyzer = "catalog_text_v2"
        for analyzer in artifact.index_contract.settings.analyzers:
            analyzer.name = "catalog_text_v2"
            analyzer.char_filters = ["zwnj_space_v2"]
        return artifact
    if compiler_version != "1.0":
        raise _unsupported("Unsupported compiler version.")
    return artifact


def canonical_artifact(artifact: CompiledLexicalRegistry) -> str:
    return json.dumps(
        artifact.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def compiled_digest(artifact: CompiledLexicalRegistry) -> str:
    return "sha256:" + hashlib.sha256(canonical_artifact(artifact).encode()).hexdigest()
