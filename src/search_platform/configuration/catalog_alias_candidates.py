"""Bounded explicit catalog evidence; names never imply equivalence by themselves."""

from typing import Any

from sqlalchemy import Connection, text


def load_brand_candidates(connection: Connection, tenant: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        text("""SELECT b.entity_id AS id,b.name,b.aliases
          FROM platform.catalog_brand b JOIN platform.catalog_identity i
            USING(tenant_id,entity_type,entity_id)
          WHERE b.tenant_id=:tenant AND i.lifecycle='active'
          ORDER BY b.entity_id LIMIT 128"""),
        {"tenant": tenant},
    ).mappings()
    return [dict(row) for row in rows]
