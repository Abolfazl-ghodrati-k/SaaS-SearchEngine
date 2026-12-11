"""Read-only private query proofs using existing application and worker-role contracts.

Two separately supplied engines preserve existing grants: application authority/
proofs and internal vector metadata. No schema change or public API uses this SDK.
"""

import asyncio
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from typing import Any, TypeVar

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.configuration.lexical_registry_compilation import compiled_digest
from search_platform.configuration.lexical_registry_compilation_store import (
    _response,
    verify_registry_row,
)
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid import store
from search_platform.hybrid.query_contract import (
    Candidate,
    QueryContext,
    SemanticWitnessStatus,
    Verification,
)
from search_platform.hybrid.vector_contract import VectorTarget
from search_platform.indexing.document import catalog_index_fields
from search_platform.projection.store import worker_transaction
from search_platform.search.catalog_profile import matches, offer_scope_required, qualifying_offers
from search_platform.search.indexed import _authority
from search_platform.search.profile import _candidate_proofs, compile_query
from search_platform.search.protected_identifiers import namespaced_sku
from search_platform.tenancy.authentication import Claims, authenticated_transaction

T = TypeVar("T")


class BoundedBlocking:
    """No unbounded executor queue; canceled running SQL retains its capacity slot."""

    def __init__(self, maximum: int) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=maximum, thread_name_prefix="hybrid-query-sql"
        )
        self._slots = threading.BoundedSemaphore(maximum)
        self._lock = threading.Lock()
        self._pending: set[Future[Any]] = set()
        self._closed = False

    async def call(self, operation: Callable[..., T], *args: Any) -> T:
        if self._closed or not self._slots.acquire(blocking=False):
            raise AcceptanceError(
                429, "HYBRID_PROOF_BUSY", "Hybrid proof concurrency is exhausted."
            )
        try:
            future = self._executor.submit(operation, *args)
        except BaseException:
            self._slots.release()
            raise
        with self._lock:
            self._pending.add(future)

        def finished(value: Future[T]) -> None:
            with self._lock:
                self._pending.discard(value)
            self._slots.release()

        future.add_done_callback(finished)
        return await asyncio.wrap_future(future)

    async def aclose(self) -> None:
        self._closed = True
        while True:
            with self._lock:
                pending = list(self._pending)
            if not pending:
                break
            await asyncio.gather(
                *(asyncio.wrap_future(value) for value in pending), return_exceptions=True
            )
        self._executor.shutdown(wait=True, cancel_futures=True)


def authority(
    connection: Connection, claims: Claims
) -> tuple[dict[str, Any], tuple[str, ...], tuple[str, ...]]:
    generation, suppressed = _authority(connection, claims, metadata=True)
    compiled_index_construction.verify_plan_binding(generation, generation["plan_row"])
    compilation = generation["compilation_row"]
    if compilation is None:
        raise ValueError("compiled generation metadata is unavailable")
    verify_registry_row(compilation, generation["registry_row"])
    compiled_index_construction.verify_artifact_binding(
        generation, compilation, _response(compilation).compiled_artifact
    )
    sources = tuple(
        connection.execute(
            text("""SELECT source_id FROM platform.source_registration
      WHERE tenant_id=:tenant AND active ORDER BY source_id LIMIT 65"""),
            {"tenant": claims.tenant_id},
        ).scalars()
    )
    if not sources or len(sources) > 64:
        raise AcceptanceError(
            429, "HYBRID_SOURCE_SCOPE_LIMIT", "Private hybrid source scope exceeds its bound."
        )
    return generation, tuple(suppressed), sources


def hard_matches(
    catalog: dict[str, Any],
    item: str,
    title: str,
    source: str,
    context: QueryContext,
    request: ProfileSearchRequest,
    now: Any,
) -> bool:
    artifact = context.artifact
    expected = {
        "item_id": item,
        "title": title,
        **catalog_index_fields(
            catalog,
            context.tenant_id,
            item,
            source,
            artifact.index_contract.schema_version,
            artifact.grouping.model_dump(mode="json") if artifact.grouping else None,
        ),
    }
    fields = {value.name: value for value in artifact.filter_contract}
    for constraint in request.filters:
        definition = fields[constraint.field]
        path = definition.path
        if path.startswith("offers."):
            continue
        if path.startswith("attributes."):
            leaf = path.split(".", 1)[1]
            values = [
                value.get(leaf)
                for value in expected.get("attributes", [])
                if value["key"] == definition.attribute_key
                and (
                    definition.attribute_unit is None
                    or value.get("unit") == definition.attribute_unit
                    and value.get("numeric_scale") == definition.attribute_scale
                )
            ]
            raw: Any = [
                v
                for value in values
                for v in (value if isinstance(value, list) else [value])
                if v is not None
            ]
        else:
            raw = expected.get(path)
        if not matches(raw, constraint.operator, constraint.value):
            return False
    configured = {value.name: value for value in artifact.registry_fields}
    for protected in request.protected_identifiers:
        if not matches(expected.get(configured[protected.field].path), "equals", protected.value):
            return False
    if (
        offer_scope_required(artifact, request)
        or request.currency is not None
        or request.amount_scale is not None
    ) and not qualifying_offers(expected, artifact, request, now):
        return False
    return True


class PostgresRepository:
    def __init__(self, application: Engine, metadata: Engine, settings: QuerySettings) -> None:
        self.application, self.metadata, self.settings = application, metadata, settings
        self.blocking = BoundedBlocking(min(4, settings.search_hybrid_query_concurrency))
        self.metadata_blocking = BoundedBlocking(min(2, settings.search_hybrid_query_concurrency))

    async def aclose(self) -> None:
        # Supplied engines remain caller-owned; wait for every admitted SQL operation.
        await asyncio.gather(self.blocking.aclose(), self.metadata_blocking.aclose())

    def _binding(self, context: QueryContext) -> tuple[VectorTarget | None, str | None]:
        with worker_transaction(self.metadata, context.tenant_id) as connection:
            return self._binding_on(connection, context)

    def _load_binding(
        self, claims: Claims, context: QueryContext
    ) -> tuple[VectorTarget | None, str | None]:
        return self._binding(context)

    @staticmethod
    def _binding_on(
        connection: Connection, context: QueryContext
    ) -> tuple[VectorTarget | None, str | None]:
        binding = store.generation(connection, context.tenant_id, context.generation_id)
        if (
            not binding["enabled"]
            or binding["generation_state"] != "active"
            or binding["generation_version"] != context.generation_version
            or binding["generation_epoch"] != context.generation_epoch
        ):
            return None, None
        target = VectorTarget(
            context.tenant_id,
            binding["placement_bucket"],
            context.generation_id,
            context.generation_version,
            context.generation_epoch,
            binding["control_epoch"],
            store.verified_manifest(binding),
            context.artifact,
        )
        resource = (
            connection.execute(
                text("""SELECT physical_uuid,mapping_digest FROM platform.hybrid_vector_index
          WHERE tenant_id=:tenant AND generation_id=:generation AND physical_index=:name"""),
                {
                    "tenant": context.tenant_id,
                    "generation": context.generation_id,
                    "name": target.name,
                },
            )
            .mappings()
            .one_or_none()
        )
        if (
            resource is None
            or resource["physical_uuid"] is None
            or resource["mapping_digest"] != target.mapping_digest
        ):
            return None, None
        return target, resource["physical_uuid"]

    def _prepare(self, claims: Claims, request: ProfileSearchRequest) -> QueryContext:
        with authenticated_transaction(self.application, claims, compact=True) as (connection, _):
            generation, suppressed, sources = authority(connection, claims)
            artifact = _response(generation["compilation_row"]).compiled_artifact
            if not artifact.index_contract.schema_version.startswith("catalog-index-"):
                raise AcceptanceError(
                    400,
                    "HYBRID_REQUEST_UNSUPPORTED",
                    "Private hybrid queries require a catalog profile.",
                )
            sku = (
                namespaced_sku(artifact, request.q, self.settings.search_hybrid_exact_sku_prefixes)
                if not request.protected_identifiers
                else None
            )
            effective = (
                request.model_copy(update={"protected_identifiers": [sku]}) if sku else request
            )
            compile_query(artifact, effective, claims.tenant_id)
            context = QueryContext(
                claims.tenant_id,
                generation["generation_id"],
                generation["version"],
                generation["epoch"],
                generation["physical_index"],
                artifact,
                sources,
                suppressed,
                generation["authority_now"],
                inferred_sku=sku,
            )
        return context

    async def prepare(self, claims: Claims, request: ProfileSearchRequest) -> QueryContext:
        context = await self.blocking.call(self._prepare, claims, request)
        if (
            not (
                self.settings.search_hybrid_query_enabled
                and self.settings.search_hybrid_enabled
                and self.settings.search_hybrid_vector_enabled
                and self.settings.search_hybrid_semantic_weight > 0
            )
            or request.protected_identifiers
            or context.inferred_sku is not None
        ):
            return context
        try:
            async with asyncio.timeout(self.settings.search_hybrid_metadata_timeout_ms / 1000):
                target, physical_uuid = await self.metadata_blocking.call(
                    self._load_binding, claims, context
                )
        except (TimeoutError, SQLAlchemyError, ValueError, AcceptanceError):
            target, physical_uuid = None, None
        return replace(context, target=target, physical_uuid=physical_uuid)

    def _semantic_witness(
        self, context: QueryContext, semantic: tuple[Candidate, ...]
    ) -> tuple[bool, dict[str, str]]:
        inputs: dict[str, str] = {}
        target, uuid = self._binding(context)
        semantic_current = (
            target is not None
            and context.target is not None
            and target.name == context.target.name
            and uuid == context.physical_uuid
        )
        if semantic_current and target:
            with worker_transaction(self.metadata, context.tenant_id) as connection:
                inputs = self._inputs_on(connection, target, semantic)
        return semantic_current, inputs

    @staticmethod
    def _inputs_on(
        connection: Connection, target: VectorTarget, semantic: tuple[Candidate, ...]
    ) -> dict[str, str]:
        by_item = {value.item_id: value for value in semantic}
        rows = connection.execute(
            text("""SELECT item_id,input_sha256,incarnation,projection_revision
              FROM platform.hybrid_embedding_work
              WHERE placement_bucket=:bucket AND tenant_id=:tenant
                AND generation_id=:generation AND generation_version=:version
                AND generation_epoch=:epoch AND control_epoch=:control AND state='completed'
                AND item_id=ANY(CAST(:items AS text[]))"""),
            {
                "bucket": target.placement_bucket,
                "tenant": target.tenant_id,
                "generation": target.generation_id,
                "version": target.generation_version,
                "epoch": target.generation_epoch,
                "control": target.control_epoch,
                "items": list(by_item),
            },
        )
        return {
            item: fingerprint
            for item, fingerprint, incarnation, revision in rows
            if (incarnation, revision)
            == (by_item[item].incarnation, by_item[item].projection_revision)
        }

    @contextmanager
    def _verification_transaction(self, claims: Claims) -> Iterator[Connection]:
        with authenticated_transaction(self.application, claims, compact=True) as (connection, _):
            yield connection

    def _final_witness(
        self,
        connection: Connection,
        context: QueryContext,
        semantic: tuple[Candidate, ...],
        witness: SemanticWitnessStatus,
        inputs: dict[str, str],
    ) -> tuple[SemanticWitnessStatus, dict[str, str]]:
        return witness, inputs

    def _verify(
        self,
        claims: Claims,
        request: ProfileSearchRequest,
        context: QueryContext,
        lexical: tuple[Candidate, ...],
        semantic: tuple[Candidate, ...],
        witness: SemanticWitnessStatus,
        inputs: dict[str, str],
    ) -> Verification:
        with self._verification_transaction(claims) as connection:
            generation, suppressed, sources = authority(connection, claims)
            if (
                (
                    generation["generation_id"],
                    generation["version"],
                    generation["epoch"],
                    generation["compiled_semantic_digest"],
                )
                != (
                    context.generation_id,
                    context.generation_version,
                    context.generation_epoch,
                    compiled_digest(context.artifact),
                )
                or suppressed != context.suppressed_items
                or sources != context.source_ids
            ):
                raise AcceptanceError(
                    409,
                    "HYBRID_AUTHORITY_CHANGED",
                    "Search authority changed; start a new operation.",
                )
            if semantic:
                witness, inputs = self._final_witness(
                    connection, context, semantic, witness, inputs
                )
                if witness != "current":
                    semantic = ()
            items = tuple(dict.fromkeys(value.item_id for value in (*lexical, *semantic)))
            proofs = _candidate_proofs(
                connection,
                context.tenant_id,
                context.generation_id,
                [{"item_id": item, "rich_digest": "private-hybrid"} for item in items],
                max_payload_bytes=self.settings.search_hybrid_verification_bytes,
            )
            titles: dict[str, str] = {}

            def valid(candidate: Candidate, is_semantic: bool) -> bool:
                proof = proofs.get(candidate.item_id)
                if (
                    proof is None
                    or candidate.tenant_id != context.tenant_id
                    or candidate.item_id in suppressed
                    or not proof["dependencies_current"]
                    or proof["source_id"] != candidate.source_id
                    or candidate.source_id not in sources
                    or str(proof["incarnation"]) != str(candidate.incarnation)
                    or proof["projection_revision"] != candidate.projection_revision
                    or proof["materialization_hash"] != candidate.projection_hash
                    or not isinstance(proof["title"], str)
                    or is_semantic
                    and inputs.get(candidate.item_id) != candidate.input_sha256
                ):
                    return False
                if not hard_matches(
                    proof["catalog"],
                    candidate.item_id,
                    proof["title"],
                    proof["source_id"],
                    context,
                    request,
                    generation["authority_now"],
                ):
                    return False
                titles[candidate.item_id] = proof["title"]
                return True

            left = tuple(value for value in lexical if valid(value, False))
            right = tuple(value for value in semantic if valid(value, True))
        return Verification(left, right, titles, witness)

    async def verify(
        self,
        claims: Claims,
        request: ProfileSearchRequest,
        context: QueryContext,
        lexical: tuple[Candidate, ...],
        semantic: tuple[Candidate, ...],
    ) -> Verification:
        if claims.tenant_id != context.tenant_id:
            raise AcceptanceError(
                403, "HYBRID_SCOPE_MISMATCH", "Query context belongs to another tenant."
            )
        witness: SemanticWitnessStatus = "current"
        inputs: dict[str, str] = {}
        if semantic:
            try:
                timeout_ms = min(
                    self.settings.search_hybrid_metadata_timeout_ms,
                    self.settings.search_hybrid_verification_reserve_ms / 2,
                )
                async with asyncio.timeout(timeout_ms / 1000):
                    current, inputs = await self.metadata_blocking.call(
                        self._semantic_witness, context, semantic
                    )
                    if not current:
                        witness = "stale"
            except TimeoutError:
                witness = "timeout"
            except (SQLAlchemyError, ValueError, AcceptanceError):
                witness = "unavailable"
        return await self.blocking.call(
            self._verify, claims, request, context, lexical, semantic, witness, inputs
        )
