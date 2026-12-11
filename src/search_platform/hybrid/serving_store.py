"""Application-role proofs for public hybrid search."""

from collections.abc import Iterator
from contextlib import contextmanager

from psycopg.errors import QueryCanceled
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from search_platform.configuration.hybrid_query import QuerySettings
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.hybrid.query_contract import (
    Candidate,
    QueryContext,
    SemanticWitnessStatus,
    Verification,
)
from search_platform.hybrid.query_store import PostgresRepository
from search_platform.hybrid.vector_contract import VectorTarget
from search_platform.tenancy.authentication import Claims, authenticated_transaction


class ServingRepository(PostgresRepository):
    def __init__(self, application: Engine, settings: QuerySettings) -> None:
        super().__init__(application, application, settings)

    def _load_binding(
        self, claims: Claims, context: QueryContext
    ) -> tuple[VectorTarget | None, str | None]:
        with authenticated_transaction(self.application, claims, compact=True) as (connection, _):
            return self._binding_on(connection, context)

    @contextmanager
    def _verification_transaction(self, claims: Claims) -> Iterator[Connection]:
        with self.application.connect().execution_options(isolation_level="REPEATABLE READ") as c:
            with authenticated_transaction(c, claims, compact=True) as (connection, _):
                yield connection

    def _final_witness(
        self,
        connection: Connection,
        context: QueryContext,
        semantic: tuple[Candidate, ...],
        witness: SemanticWitnessStatus,
        inputs: dict[str, str],
    ) -> tuple[SemanticWitnessStatus, dict[str, str]]:
        # A savepoint bounds optional metadata SQL and restores the canonical
        # proof's statement timeout, including after a metadata query fails.
        timeout = min(
            self.settings.search_hybrid_metadata_timeout_ms,
            self.settings.search_hybrid_verification_reserve_ms // 4,
        )
        try:
            with connection.begin_nested() as optional:
                connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{max(1, timeout)}ms"},
                )
                target, physical_uuid = self._binding_on(connection, context)
                current = (
                    target is not None
                    and context.target is not None
                    and target.name == context.target.name
                    and physical_uuid == context.physical_uuid
                )
                inputs = self._inputs_on(connection, target, semantic) if current and target else {}
                optional.rollback()
                return ("current" if current else "stale"), inputs
        except DBAPIError as exc:
            return ("timeout" if isinstance(exc.orig, QueryCanceled) else "unavailable"), {}
        except (SQLAlchemyError, ValueError, AcceptanceError):
            return "unavailable", {}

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
        return await self.blocking.call(
            self._verify, claims, request, context, lexical, semantic, "current", {}
        )
