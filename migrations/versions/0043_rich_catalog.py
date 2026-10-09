"""Explicit catalog families, reference graph and leased reverse propagation."""

from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

FAMILIES = {
    "brand": "name text NOT NULL",
    "model": "name text NOT NULL, brand jsonb NOT NULL",
    "taxonomy": "name text NOT NULL",
    "category": "name text NOT NULL, taxonomy jsonb NOT NULL, parent jsonb",
    "group": "name text NOT NULL",
    "inventory": "seller_id text NOT NULL, stock_state text NOT NULL CHECK(stock_state IN ('in_stock','out_of_stock','unknown')), quantity text, unit text, verified_until timestamptz NOT NULL",
    "offer": "item jsonb NOT NULL, inventory jsonb, seller_id text NOT NULL, market text NOT NULL, condition text NOT NULL CHECK(condition IN ('new','used','refurbished')), price_amount bigint NOT NULL CHECK(price_amount BETWEEN 0 AND 9007199254740991), currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'), amount_scale integer NOT NULL CHECK(amount_scale BETWEEN 0 AND 6), eligible boolean NOT NULL, valid_until timestamptz NOT NULL, delivery_days integer, discount_amount bigint NOT NULL CHECK(discount_amount>=0)",
}


def secure(table: str, app: str, worker: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    tenant = "tenant_id=current_setting('app.tenant_id',true)"
    source = tenant + " AND source_id=current_setting('app.source_id',true)"
    op.execute(
        f"CREATE POLICY app_scope ON platform.{table} TO search_app USING ({source}) WITH CHECK ({source})"
    )
    op.execute(
        f"CREATE POLICY worker_scope ON platform.{table} TO search_worker USING ({tenant}) WITH CHECK ({tenant})"
    )
    op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC")
    if app:
        op.execute(f"GRANT {app} ON platform.{table} TO search_app")
    if worker:
        op.execute(f"GRANT {worker} ON platform.{table} TO search_worker")


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.catalog_identity (
      tenant_id text NOT NULL, source_id text NOT NULL, entity_type text NOT NULL
        CHECK(entity_type IN ('brand','model','taxonomy','category','group','offer','inventory')),
      entity_id text NOT NULL, incarnation uuid NOT NULL, head_revision bigint NOT NULL CHECK(head_revision>0),
      domain_revision bigint NOT NULL CHECK(domain_revision>0),
      lifecycle text NOT NULL CHECK(lifecycle IN ('active','unpublished','tombstoned')),
      authority_generation bigint NOT NULL CHECK(authority_generation>0),
      scope_epoch bigint NOT NULL CHECK(scope_epoch>0), native_version bigint,
      PRIMARY KEY(tenant_id,entity_type,entity_id),
      UNIQUE(tenant_id,source_id,entity_type,entity_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    secure("catalog_identity", "SELECT,INSERT,UPDATE", "SELECT")
    for kind, columns in FAMILIES.items():
        op.execute(f"""CREATE TABLE platform.catalog_{kind} (
          tenant_id text NOT NULL, source_id text NOT NULL, entity_type text NOT NULL DEFAULT '{kind}' CHECK(entity_type='{kind}'),
          entity_id text NOT NULL, {columns}, PRIMARY KEY(tenant_id,entity_id),
          FOREIGN KEY(tenant_id,source_id,entity_type,entity_id) REFERENCES platform.catalog_identity(tenant_id,source_id,entity_type,entity_id) ON DELETE CASCADE)""")
        secure("catalog_" + kind, "SELECT,INSERT,UPDATE,DELETE", "SELECT")
    op.execute("""CREATE TABLE platform.catalog_edge (
      tenant_id text NOT NULL, source_id text NOT NULL, child_type text NOT NULL, child_id text NOT NULL,
      parent_type text NOT NULL, parent_id text NOT NULL, parent_incarnation uuid NOT NULL,
      PRIMARY KEY(tenant_id,child_type,child_id,parent_type,parent_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    op.execute(
        "CREATE INDEX catalog_reverse_edge ON platform.catalog_edge(tenant_id,parent_type,parent_id,child_type,child_id)"
    )
    secure("catalog_edge", "SELECT,INSERT,DELETE", "SELECT")
    op.execute("""CREATE TABLE platform.catalog_receipt (
      tenant_id text NOT NULL, source_id text NOT NULL, event_id text NOT NULL, request_hash text NOT NULL,
      normalized_request jsonb NOT NULL, result jsonb NOT NULL, accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,source_id,event_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    secure("catalog_receipt", "SELECT,INSERT", "SELECT")
    op.execute("""CREATE TABLE platform.catalog_fanout (
      tenant_id text NOT NULL, source_id text NOT NULL, work_id uuid NOT NULL, root_work uuid NOT NULL,
      entity_type text NOT NULL, entity_id text NOT NULL, cursor_type text NOT NULL DEFAULT '', cursor_id text NOT NULL DEFAULT '',
      state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','completed')),
      token uuid, lease_until timestamptz, attempts integer NOT NULL DEFAULT 0,
      PRIMARY KEY(tenant_id,work_id), UNIQUE(tenant_id,root_work,entity_type,entity_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      CHECK((state='processing')=(token IS NOT NULL AND lease_until IS NOT NULL))
    )""")
    secure("catalog_fanout", "SELECT,INSERT", "SELECT,INSERT,UPDATE")
    op.execute("""CREATE TABLE platform.catalog_ordering (
      tenant_id text NOT NULL, source_id text NOT NULL, entity_type text NOT NULL,
      mode text NOT NULL CHECK(mode IN ('platform_cas','native')), priority integer NOT NULL DEFAULT 0,
      PRIMARY KEY(tenant_id,source_id,entity_type),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    secure("catalog_ordering", "SELECT", "SELECT")
    # The worker already creates normal repair outbox work; it can now refresh
    # dependents with a new work identity and the unchanged canonical revision.
    op.execute("""CREATE FUNCTION platform.catalog_serving_payload(p_tenant text,p_item text)
      RETURNS jsonb LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      SELECT COALESCE(c.metadata->'catalog','{}'::jsonb) FROM platform.canonical_item c
      WHERE c.tenant_id=p_tenant AND c.item_id=p_item AND p_tenant=current_setting('app.tenant_id',true)
      AND EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
        AND s.source_id=current_setting('app.source_id',true) AND s.active
        AND s.principal_id=current_setting('app.principal_id',true)
        AND s.credential_version::text=current_setting('app.credential_version',true)) $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.catalog_serving_payload FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.catalog_serving_payload TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.catalog_identity)
      OR EXISTS(SELECT FROM platform.canonical_item WHERE metadata ? 'catalog')
      OR EXISTS(SELECT FROM platform.catalog_ordering)
      THEN RAISE EXCEPTION 'Rich catalog incarnations and references must be retained'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.catalog_serving_payload")
    for table in (
        "catalog_ordering",
        "catalog_fanout",
        "catalog_receipt",
        "catalog_edge",
        *("catalog_" + k for k in reversed(FAMILIES)),
        "catalog_identity",
    ):
        op.execute(f"DROP TABLE platform.{table}")
