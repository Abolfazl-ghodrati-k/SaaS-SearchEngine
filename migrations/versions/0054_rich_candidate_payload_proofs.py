"""Bounded tenant-authorized exact rich materialization evidence."""

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.catalog_candidate_payloads(p_tenant text,p_items text[])
      RETURNS TABLE(item_id text,source_id text,catalog jsonb,dependencies_current boolean)
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true) OR cardinality(p_items)>100
        OR NOT EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
          AND s.source_id=current_setting('app.source_id',true) AND s.active
          AND s.principal_id=current_setting('app.principal_id',true)
          AND s.credential_version::text=current_setting('app.credential_version',true)) THEN RETURN; END IF;
      RETURN QUERY SELECT c.item_id,c.source_id,m.document->'catalog',
        platform.catalog_dependency_proofs(p_tenant,COALESCE(m.document#>'{catalog,dependencies}','[]'::jsonb))
        AND platform.catalog_offer_set_proof(p_tenant,c.item_id,COALESCE((m.document#>>'{catalog,catalog_offer_set_revision}')::bigint,0))
        FROM platform.canonical_item c JOIN platform.item_materialization m
          USING(placement_bucket,tenant_id,item_id) WHERE c.tenant_id=p_tenant AND c.item_id=ANY(p_items)
          AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision;
      END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.catalog_candidate_payloads FROM PUBLIC,search_worker"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.catalog_candidate_payloads TO search_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.catalog_candidate_payloads")
