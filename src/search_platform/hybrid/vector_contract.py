"""Generation-specific vector mapping and monotonic document envelopes."""

import math
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.contracts.lexical_registry import CompiledLexicalRegistry
from search_platform.evaluation.contracts import hash_document
from search_platform.hybrid.contracts import CapturedVector, EmbeddingManifest
from search_platform.indexing.compiled_index import construction_body
from search_platform.indexing.document import convert

VECTOR_FIELD = "hybrid_vector"
HASH_FIELD = "hybrid_document_sha256"
INPUT_FIELD = "hybrid_input_sha256"
SOURCE_FIELD = "hybrid_source_id"


@dataclass(frozen=True)
class VectorTarget:
    tenant_id: str
    placement_bucket: int
    generation_id: UUID
    generation_version: int
    generation_epoch: int
    control_epoch: int
    manifest: EmbeddingManifest
    artifact: CompiledLexicalRegistry

    @property
    def ownership(self) -> dict[str, str | int]:
        return {
            "ownership_schema_version": "hybrid-vector/1.0",
            "tenant_id": self.tenant_id,
            "generation_id": str(self.generation_id),
            "generation_version": self.generation_version,
            "generation_epoch": self.generation_epoch,
            "control_epoch": self.control_epoch,
            "space_id": self.manifest.space_id,
            "compiled_semantic_digest": compiled_digest(self.artifact),
        }

    @property
    def name(self) -> str:
        return f"sp-hybrid-v1-{self.generation_id.hex}-" + hash_document(self.ownership)[7:31]

    @property
    def mapping(self) -> dict[str, Any]:
        body = construction_body(self.artifact, self.ownership)
        body["settings"]["knn"] = True
        body["mappings"]["_meta"] = self.ownership
        body["mappings"]["_source"] = {"excludes": [VECTOR_FIELD]}
        body["mappings"]["properties"].update(
            {
                VECTOR_FIELD: {
                    "type": "knn_vector",
                    "dimension": self.manifest.dimensions,
                    "method": {
                        "name": "hnsw",
                        "engine": "lucene",
                        "space_type": "cosinesimil",
                        "parameters": {"m": 16, "ef_construction": 128},
                    },
                },
                HASH_FIELD: {"type": "keyword"},
                INPUT_FIELD: {"type": "keyword"},
                SOURCE_FIELD: {"type": "keyword"},
            }
        )
        return body

    @property
    def mapping_digest(self) -> str:
        return hash_document(self.mapping)


def document_version(revision: int, vector_ready: bool) -> int:
    if type(revision) is not int or not 1 <= revision <= (2**63 - 2) // 2:
        raise ValueError("projection revision exceeds vector publication limits")
    return 2 * revision + int(vector_ready)


def document(target: VectorTarget, row: dict[str, Any]) -> dict[str, Any]:
    if row["tenant_id"] != target.tenant_id or row["placement_bucket"] != target.placement_bucket:
        raise ValueError("vector document tenant or placement mismatch")
    artifact = target.artifact
    body = convert(
        row["document"],
        row["tenant_id"],
        row["item_id"],
        row["incarnation"],
        row["source_head_revision"],
        row["projection_revision"],
        row["content_hash"],
        include_catalog=artifact.index_contract.schema_version.startswith("catalog-index-"),
        source_id=row["source_id"],
        catalog_schema=artifact.index_contract.schema_version,
        grouping=artifact.grouping.model_dump(mode="json") if artifact.grouping else None,
    )
    body[SOURCE_FIELD] = row["source_id"]
    if row.get("vector") is not None and body["searchable"]:
        checked = CapturedVector(
            id=row["item_id"], input_sha256=row["input_sha256"], vector=row["vector"]
        )
        if len(checked.vector) != target.manifest.dimensions or not math.isclose(
            math.hypot(*checked.vector), 1.0, abs_tol=1e-5
        ):
            raise ValueError("incompatible vector for index generation")
        body[VECTOR_FIELD] = checked.vector
        body[INPUT_FIELD] = row["input_sha256"]
    body[HASH_FIELD] = hash_document(body)
    return body
