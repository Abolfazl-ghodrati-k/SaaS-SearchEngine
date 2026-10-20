"""Fresh-content reuse must never hide altered bytes or leak mutable models."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from test_lexical_registry import candidate

from search_platform.configuration import lexical_registry_compilation_store as store
from search_platform.configuration.lexical_registry import digest, normalize
from search_platform.configuration.lexical_registry_compilation import (
    compile_registry,
    compiled_digest,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.lexical_registry import LexicalRegistryCandidate


def rows():
    normalized = normalize(LexicalRegistryCandidate.model_validate(candidate()))
    artifact = compile_registry(normalized, "1.1")
    registry = {
        "normalized_configuration": normalized.model_dump(mode="json"),
        "semantic_digest": digest(normalized),
    }
    compilation = {
        "tenant_id": "tenant-a",
        "compilation_id": "same-id",
        "registry_id": normalized.registry_id,
        "registry_revision": normalized.revision,
        "registry_semantic_digest": digest(normalized),
        "compiler_version": "1.1",
        "artifact_schema_version": "1.0",
        "compiled_semantic_digest": compiled_digest(artifact),
        "compiled_artifact": artifact.model_dump(mode="json"),
        "principal_id": "principal",
        "source_id": "source",
        "request_id": "request",
        "created_at": datetime.now(timezone.utc),
    }
    return registry, compilation


def test_warm_content_keeps_current_identity_and_returns_independent_models():
    registry, compilation = rows()
    store._validated_artifact.cache_clear()
    store._registry_configuration_cached.cache_clear()
    store.verify_registry_row(compilation, registry)
    response = store._response(compilation)
    original = response.compiled_artifact.search_contract.fields[0].boost
    response.compiled_artifact.search_contract.fields[0].boost = 99
    foreign = store._response({**compilation, "tenant_id": "tenant-b", "principal_id": "other"})
    assert foreign.tenant_id == "tenant-b" and foreign.principal_id == "other"
    assert foreign.compiled_artifact.search_contract.fields[0].boost == original
    assert store._validated_artifact.cache_info().hits == 1
    registry["normalized_configuration"]["fields"][0]["weight"] = 17
    with pytest.raises(AcceptanceError, match="REGISTRY_INTEGRITY_FAILURE"):
        store.verify_registry_row(compilation, registry)
    compilation["compiled_artifact"]["search_contract"]["fields"][0]["boost"] = 17
    with pytest.raises(AcceptanceError, match="COMPILED_ARTIFACT_INTEGRITY_FAILURE"):
        store._response(compilation)


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("compiler_version", "future", "COMPILER_VERSION_UNSUPPORTED"),
        ("artifact_schema_version", "future", "COMPILED_ARTIFACT_SCHEMA_UNSUPPORTED"),
        ("compiled_semantic_digest", "sha256:" + "0" * 64, "COMPILED_ARTIFACT_INTEGRITY_FAILURE"),
    ],
)
def test_warm_versions_and_digest_are_part_of_interpretation(field, value, code):
    _, compilation = rows()
    store._response(compilation)
    with pytest.raises(AcceptanceError) as failure:
        store._response({**compilation, field: value})
    assert failure.value.error.code == code


def test_content_cache_concurrency_eviction_and_oversize_bypass(monkeypatch):
    registry, compilation = rows()
    store._validated_artifact.cache_clear()
    store._registry_configuration_cached.cache_clear()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: store._response(compilation), range(64)))
    assert all(result == results[0] for result in results)
    assert len({id(result.compiled_artifact) for result in results}) == 64
    content = json.dumps(compilation["compiled_artifact"])
    registry_content = json.dumps(registry["normalized_configuration"])
    for number in range(70):
        store._validated_artifact(
            content + " " * number, "1.1", "1.0", compilation["compiled_semantic_digest"]
        )
        store._registry_configuration(registry_content + " " * number, registry["semantic_digest"])
    assert store._validated_artifact.cache_info().currsize == 64
    assert store._registry_configuration_cached.cache_info().currsize == 64
    misses = store._validated_artifact.cache_info().misses
    store._validated_artifact(content, "1.1", "1.0", compilation["compiled_semantic_digest"])
    assert store._validated_artifact.cache_info().misses == misses + 1
    before = store._validated_artifact.cache_info()
    registry_before = store._registry_configuration_cached.cache_info()
    monkeypatch.setattr(store, "CACHE_CONTENT_BYTES", 1)
    store._response(compilation)
    store.verify_registry_row(compilation, registry)
    assert store._validated_artifact.cache_info() == before
    assert store._registry_configuration_cached.cache_info() == registry_before
