"""Narrow snapshot epoch advancement and source-removal artifact ordering."""

from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.bulk_chunk ALTER CONSTRAINT bulk_chunk_tenant_id_source_id_object_id_fkey DEFERRABLE INITIALLY DEFERRED"
    )
    op.execute("""CREATE FUNCTION platform.advance_snapshot_item_epoch(p_tenant text,p_source text,p_snapshot text,p_item text,p_epoch bigint)
      RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
        OR p_source IS DISTINCT FROM current_setting('app.source_id',true) THEN RETURN false; END IF;
      UPDATE platform.canonical_item c SET scope_epoch=p_epoch FROM platform.snapshot s
      JOIN platform.ownership_scope o ON o.tenant_id=s.tenant_id AND o.source_id=s.source_id AND o.scope_id=s.scope_id
      WHERE s.tenant_id=p_tenant AND s.source_id=p_source AND s.snapshot_id=p_snapshot AND s.status='ready'
        AND o.authority_generation=s.authority_generation AND o.scope_epoch=s.scope_epoch AND p_epoch=o.scope_epoch+1
        AND c.tenant_id=p_tenant AND c.source_id=p_source AND c.scope_id=o.scope_id AND c.item_id=p_item
        AND c.scope_epoch IN (o.scope_epoch,p_epoch);
      RETURN FOUND; END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.advance_snapshot_item_epoch FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.advance_snapshot_item_epoch TO search_app,search_worker"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.advance_snapshot_item_epoch")
    op.execute(
        "ALTER TABLE platform.bulk_chunk ALTER CONSTRAINT bulk_chunk_tenant_id_source_id_object_id_fkey NOT DEFERRABLE"
    )
