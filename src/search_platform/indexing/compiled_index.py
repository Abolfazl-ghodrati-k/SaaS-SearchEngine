"""Translate the closed compiled index contract into one owned OpenSearch index."""

import hashlib
from typing import Any

from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.indexing.document import canonical_json

OWNERSHIP_SCHEMA_VERSION = "compiled-index-ownership/1.0"


def contract_digest(artifact: CompiledLexicalRegistry) -> str:
    value = artifact.index_contract.model_dump(mode="json")
    return "sha256:" + hashlib.sha256(canonical_json(value).encode()).hexdigest()


def construction_body(
    artifact: CompiledLexicalRegistry, ownership: dict[str, str | int]
) -> dict[str, Any]:
    """Build only from typed artifact semantics plus immutable ownership evidence."""
    properties: dict[str, dict[str, Any]] = {}
    for field in artifact.index_contract.properties:
        value: dict[str, Any] = {
            "type": field.indexed_type,
            "index": field.indexed,
        }
        if field.indexed_type != "text":
            value["doc_values"] = field.doc_values
        if field.analyzer is not None:
            value["analyzer"] = field.analyzer
        properties[field.path] = value

    settings: dict[str, Any] = {
        "number_of_shards": artifact.index_contract.settings.number_of_shards,
        "number_of_replicas": artifact.index_contract.settings.number_of_replicas,
    }
    analyzers = artifact.index_contract.settings.analyzers
    if analyzers:
        char_filter_names = {name for analyzer in analyzers for name in analyzer.char_filters}
        settings["analysis"] = {
            "char_filter": {
                name: {"type": "mapping", "mappings": ["\u200c=>\u0020"]}
                for name in sorted(char_filter_names)
            },
            "analyzer": {
                analyzer.name: {
                    "type": "custom",
                    "char_filter": analyzer.char_filters,
                    "tokenizer": analyzer.tokenizer,
                    "filter": analyzer.token_filters,
                }
                for analyzer in analyzers
            },
        }
    return {
        "settings": settings,
        "mappings": {
            "dynamic": artifact.index_contract.dynamic,
            "properties": properties,
            "_meta": {
                "ownership_schema_version": OWNERSHIP_SCHEMA_VERSION,
                **ownership,
            },
        },
    }
