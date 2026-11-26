"""Durable tenant review decisions and freshly verified alias policy history."""

from typing import Any

from sqlalchemy import Connection, Engine, text

from search_platform.configuration.contextual_facets_store import verified
from search_platform.configuration.lexical_registry_compilation_store import load_verified
from search_platform.configuration.search_tuning_state import active
from search_platform.contracts.errors import AcceptanceError
from search_platform.contracts.search_tuning import SuggestionDecision, SuggestionReset
from search_platform.tenancy.authentication import Claims, authenticated_transaction


def load_decisions(connection: Connection, tenant_id: str) -> set[str]:
    return set(
        connection.execute(
            text("""SELECT suggestion_id FROM platform.alias_suggestion_decision
          WHERE tenant_id=:tenant AND decision='dismissed'"""),
            {"tenant": tenant_id},
        ).scalars()
    )


def decide(engine: Engine, claims: Claims, body: SuggestionDecision) -> dict[str, str]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        state = active(connection, claims)
        if state.generation is None or state.generation["compilation_id"] != body.compilation_id:
            raise AcceptanceError(
                409, "SEARCH_CONFIGURATION_CHANGED", "Refresh search configuration."
            )
        parameters = {
            "tenant": context.tenant_id,
            **body.model_dump(),
            "principal": claims.sub,
            "source": claims.source_id,
        }
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": "alias-decisions:" + context.tenant_id},
        )
        existing = connection.execute(
            text("""SELECT suggestion_id FROM platform.alias_suggestion_decision
          WHERE tenant_id=:tenant AND suggestion_id=:suggestion_id"""),
            parameters,
        ).scalar_one_or_none()
        if body.decision == "pending":
            connection.execute(
                text("""DELETE FROM platform.alias_suggestion_decision
              WHERE tenant_id=:tenant AND suggestion_id=:suggestion_id"""),
                parameters,
            )
            return {"suggestion_id": body.suggestion_id, "decision": body.decision}
        if existing is None:
            # A local import avoids a module cycle with metadata's decision read.
            from search_platform.configuration.search_tuning import suggestion_candidates

            rules = state.bundle["normalized"].get("query_aliases", []) if state.bundle else []
            if body.suggestion_id not in {
                value["id"] for value in suggestion_candidates(connection, context.tenant_id, rules)
            }:
                raise AcceptanceError(
                    422, "ALIAS_SUGGESTION_NOT_FOUND", "Refresh catalog suggestions."
                )
        count = connection.execute(
            text(
                "SELECT count(*) FROM platform.alias_suggestion_decision WHERE tenant_id=:tenant AND decision='dismissed'"
            ),
            parameters,
        ).scalar_one()
        if existing is None and count >= 256:
            raise AcceptanceError(
                409, "ALIAS_DECISION_LIMIT", "At most 256 suggestion decisions are retained."
            )
        connection.execute(
            text("""INSERT INTO platform.alias_suggestion_decision
          (tenant_id,suggestion_id,compilation_id,decision,principal_id,source_id)
          VALUES(:tenant,:suggestion_id,:compilation_id,:decision,:principal,:source)
          ON CONFLICT(tenant_id,suggestion_id) DO UPDATE SET
            compilation_id=excluded.compilation_id,decision=excluded.decision,
            principal_id=excluded.principal_id,source_id=excluded.source_id,
            updated_at=clock_timestamp()"""),
            parameters,
        )
        return {"suggestion_id": body.suggestion_id, "decision": body.decision}


def history(
    engine: Engine, claims: Claims, compilation_id: str, before_revision: int | None, limit: int
) -> dict[str, Any]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        _, artifact = load_verified(connection, context.tenant_id, compilation_id)
        rows = (
            connection.execute(
                text("""SELECT r.*,h.revision AS current_revision FROM platform.contextual_facet_policy_revision r
          LEFT JOIN platform.contextual_facet_policy_head h USING(tenant_id,compilation_id)
          WHERE r.tenant_id=:tenant AND r.compilation_id=:compilation
            AND (CAST(:before AS bigint) IS NULL OR r.revision<:before)
          ORDER BY r.revision DESC LIMIT :limit"""),
                {
                    "tenant": context.tenant_id,
                    "compilation": compilation_id,
                    "before": before_revision,
                    "limit": limit + 1,
                },
            )
            .mappings()
            .all()
        )
        # Verify the extra pagination row as well: no integrity shortcuts for old revisions.
        items = [
            {
                "revision": row["revision"],
                "publication_id": row["publication_id"],
                "published_at": row["published_at"].isoformat(),
                "restored_from_revision": row["restored_from_revision"],
                "rules": verified(row, artifact)["normalized"].get("query_aliases", []),
                "is_current": row["revision"] == row["current_revision"],
            }
            for row in rows
        ]
        return {
            "items": items[:limit],
            "next_before_revision": items[limit - 1]["revision"] if len(items) > limit else None,
        }


def reset_decisions(engine: Engine, claims: Claims, body: SuggestionReset) -> dict[str, Any]:
    with authenticated_transaction(engine, claims, compact=True) as (connection, context):
        state = active(connection, claims)
        if state.generation is None or state.generation["compilation_id"] != body.compilation_id:
            raise AcceptanceError(
                409, "SEARCH_CONFIGURATION_CHANGED", "Refresh search configuration."
            )
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:identity,0))"),
            {"identity": "alias-decisions:" + context.tenant_id},
        )
        cleared = connection.execute(
            text("""WITH cleared AS (DELETE FROM platform.alias_suggestion_decision
              WHERE tenant_id=:tenant RETURNING 1) SELECT count(*) FROM cleared"""),
            {"tenant": context.tenant_id},
        ).scalar_one()
        return {"status": "reset", "cleared": cleared}
