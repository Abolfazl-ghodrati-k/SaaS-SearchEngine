"""Fenced catalog outbox origins and bounded canonical dependency proof."""

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE platform.outbox ADD COLUMN catalog_fanout_id uuid")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_origin_check")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_origin_check CHECK (
      (receipt_id IS NOT NULL)::int+(publication_id IS NOT NULL)::int+
      (reconciliation_id IS NOT NULL)::int+(catalog_fanout_id IS NOT NULL)::int=1)""")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_catalog_fkey
      FOREIGN KEY(tenant_id,catalog_fanout_id) REFERENCES platform.catalog_fanout(tenant_id,work_id)""")
    op.execute(
        "CREATE UNIQUE INDEX catalog_outbox_origin ON platform.outbox(placement_bucket,tenant_id,catalog_fanout_id,item_id) WHERE catalog_fanout_id IS NOT NULL"
    )
    op.execute("REVOKE INSERT ON platform.outbox FROM search_worker")
    op.execute("""GRANT INSERT(placement_bucket,tenant_id,source_id,work_id,reconciliation_id,catalog_fanout_id,
      kind,item_id,incarnation,target_head_revision,placement_epoch,created_at) ON platform.outbox TO search_worker""")
    op.execute("""CREATE FUNCTION platform.catalog_dependency_proofs(p_tenant text,p_dependencies jsonb)
      RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      BEGIN
        IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
          OR jsonb_typeof(p_dependencies)<>'array' OR jsonb_array_length(p_dependencies)>256
          OR NOT EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
            AND s.source_id=current_setting('app.source_id',true) AND s.active
            AND s.principal_id=current_setting('app.principal_id',true)
            AND s.credential_version::text=current_setting('app.credential_version',true)) THEN RETURN false; END IF;
        RETURN NOT EXISTS(SELECT FROM jsonb_array_elements(p_dependencies) d
          LEFT JOIN platform.catalog_identity c ON c.tenant_id=p_tenant
            AND c.entity_type=d->>'type' AND c.entity_id=d->>'id'
          WHERE CASE WHEN d->>'missing'='true' THEN c.entity_id IS NOT NULL ELSE
            c.entity_id IS NULL OR c.incarnation::text IS DISTINCT FROM d->>'incarnation'
            OR c.head_revision::text IS DISTINCT FROM d->>'head'
            OR c.lifecycle IS DISTINCT FROM d->>'lifecycle' END);
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.catalog_dependency_proofs FROM PUBLIC,search_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.catalog_dependency_proofs TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.outbox WHERE catalog_fanout_id IS NOT NULL)
      THEN RAISE EXCEPTION 'Retain catalog projection evidence'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.catalog_dependency_proofs")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_origin_check")
    op.execute("ALTER TABLE platform.outbox DROP COLUMN catalog_fanout_id CASCADE")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_origin_check CHECK (
      (receipt_id IS NOT NULL)::int+(publication_id IS NOT NULL)::int+(reconciliation_id IS NOT NULL)::int=1)""")
