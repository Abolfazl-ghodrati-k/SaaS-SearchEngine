"""Verify rich dependencies once per bounded candidate batch, not once per item."""

from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The primary key already covers (tenant, type, ID). The measured problem is
    # repeated hash joins over the entire tenant, not a missing identity index.
    # Materialize only this request's canonical evidence, deduplicate shared
    # dependencies, and retain the same missing/head/incarnation/lifecycle proof.
    op.execute("""CREATE OR REPLACE FUNCTION platform.catalog_candidate_payloads(p_tenant text,p_items text[])
      RETURNS TABLE(item_id text,source_id text,catalog jsonb,dependencies_current boolean)
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$ BEGIN
      IF p_tenant IS DISTINCT FROM current_setting('app.tenant_id',true) OR cardinality(p_items)>100
        OR NOT EXISTS(SELECT FROM platform.source_registration s WHERE s.tenant_id=p_tenant
          AND s.source_id=current_setting('app.source_id',true) AND s.active
          AND s.principal_id=current_setting('app.principal_id',true)
          AND s.credential_version::text=current_setting('app.credential_version',true)) THEN RETURN; END IF;
      RETURN QUERY
        WITH wanted AS MATERIALIZED (
          SELECT c.item_id,c.source_id,m.document->'catalog' AS catalog,
            COALESCE(m.document#>'{catalog,dependencies}','[]'::jsonb) AS dependencies,
            COALESCE((m.document#>>'{catalog,catalog_offer_set_revision}')::bigint,0) AS offer_revision
          FROM platform.canonical_item c JOIN platform.item_materialization m
            USING(placement_bucket,tenant_id,item_id)
          WHERE c.tenant_id=p_tenant AND c.item_id=ANY(p_items)
            AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision
        ), dependencies AS MATERIALIZED (
          SELECT DISTINCT d.value FROM wanted w CROSS JOIN LATERAL jsonb_array_elements(
            CASE WHEN jsonb_typeof(w.dependencies)='array' THEN w.dependencies ELSE '[]'::jsonb END) d
        ), invalid AS MATERIALIZED (
          SELECT d.value FROM dependencies d LEFT JOIN platform.catalog_identity c
            ON c.tenant_id=p_tenant AND c.entity_type=d.value->>'type' AND c.entity_id=d.value->>'id'
          WHERE CASE WHEN d.value->>'missing'='true' THEN c.entity_id IS NOT NULL ELSE
            c.entity_id IS NULL OR c.incarnation::text IS DISTINCT FROM d.value->>'incarnation'
            OR c.head_revision::text IS DISTINCT FROM d.value->>'head'
            OR c.lifecycle IS DISTINCT FROM d.value->>'lifecycle' END
        )
        SELECT w.item_id,w.source_id,w.catalog,
          jsonb_typeof(w.dependencies)='array'
          AND jsonb_array_length(CASE WHEN jsonb_typeof(w.dependencies)='array'
            THEN w.dependencies ELSE '[]'::jsonb END)<=256
          AND NOT EXISTS(SELECT FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(w.dependencies)='array' THEN w.dependencies ELSE '[]'::jsonb END) d
            JOIN invalid i ON i.value=d.value)
          AND COALESCE(o.revision,0)=w.offer_revision
        FROM wanted w LEFT JOIN platform.catalog_offer_set o
          ON o.tenant_id=p_tenant AND o.item_id=w.item_id;
      END $$""")


def downgrade() -> None:
    op.execute("""CREATE OR REPLACE FUNCTION platform.catalog_candidate_payloads(p_tenant text,p_items text[])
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
