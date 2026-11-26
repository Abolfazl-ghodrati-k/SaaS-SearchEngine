"""Bounded expiry maintenance; engine requests run after returning the SQL connection."""

from sqlalchemy import Engine, text

from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.projection.store import worker_transaction


def recover_search_billing(engine: Engine, tenant: str, limit: int = 100) -> int:
    """Refund expired reservations even when the customer makes no further request."""
    with worker_transaction(engine, tenant) as connection:
        return int(
            connection.execute(
                text("SELECT platform.customer_recover_expired_searches(:tenant,:limit)"),
                {"tenant": tenant, "limit": limit},
            ).scalar_one()
        )


def expire_sessions(engine: Engine, adapter: OpenSearch, tenant: str, limit: int = 100) -> int:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Expiry batch must be 1..100")
    with worker_transaction(engine, tenant) as connection:
        pits = list(
            connection.execute(
                text("SELECT pit_id FROM platform.expire_indexed_sessions(:tenant,:limit)"),
                {"tenant": tenant, "limit": limit},
            ).scalars()
        )
    if pits:
        try:
            adapter.request("DELETE", "/_search/point_in_time", json={"pit_id": pits})
        except Exception:
            # A crash/outage after deleting SQL ownership cannot leak indefinitely:
            # the engine's fixed <=120s keep_alive bounds every orphaned PIT.
            pass
    return len(pits)
