"""Narrow whole-scope authority commit; no API-wide epoch update grant."""

from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.commit_snapshot_scope(p_tenant text,p_source text,p_snapshot text,p_changed bigint)
      RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE s platform.snapshot; o platform.ownership_scope;
      BEGIN
        IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true)
          OR p_source IS DISTINCT FROM current_setting('app.source_id',true) OR p_changed<0 OR p_changed>2000
          THEN RETURN false; END IF;
        SELECT * INTO s FROM platform.snapshot WHERE tenant_id=p_tenant AND source_id=p_source
          AND snapshot_id=p_snapshot AND status='ready'; IF NOT FOUND THEN RETURN false; END IF;
        SELECT * INTO o FROM platform.ownership_scope WHERE tenant_id=p_tenant AND source_id=p_source AND scope_id=s.scope_id FOR UPDATE;
        IF NOT FOUND OR NOT o.lifecycle_allowed OR o.authority_generation<>s.authority_generation
          OR o.scope_epoch<>s.scope_epoch OR o.mutation_revision<>s.expected_mutation_revision
          OR EXISTS(SELECT FROM platform.canonical_item c WHERE c.tenant_id=p_tenant AND c.source_id=p_source
            AND c.scope_id=s.scope_id AND c.scope_epoch<>o.scope_epoch+1) THEN RETURN false; END IF;
        UPDATE platform.ownership_scope SET scope_epoch=scope_epoch+1,mutation_revision=mutation_revision+p_changed
          WHERE tenant_id=p_tenant AND source_id=p_source AND scope_id=o.scope_id;
        RETURN true;
      END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.commit_snapshot_scope FROM PUBLIC,search_worker")
    op.execute("GRANT EXECUTE ON FUNCTION platform.commit_snapshot_scope TO search_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.commit_snapshot_scope")
