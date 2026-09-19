"""Atomic bounded-scope publication and durable audit evidence."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TENANT_SOURCE = "tenant_id=current_setting('app.tenant_id',true) AND source_id=current_setting('app.source_id',true)"


def secure(table: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY api_scope ON platform.{table} TO search_app USING ({TENANT_SOURCE}) WITH CHECK ({TENANT_SOURCE})"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.publication (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
        publication_id text NOT NULL CHECK (length(publication_id) BETWEEN 1 AND 128),
        normalized_hash text NOT NULL CHECK (normalized_hash ~ '^sha256:[0-9a-f]{64}$'),
        authority_generation bigint NOT NULL CHECK (authority_generation>0),
        scope_epoch bigint NOT NULL CHECK (scope_epoch>0), scope_id text NOT NULL,
        publication_kind text NOT NULL DEFAULT 'bounded_items' CHECK (publication_kind='bounded_items'),
        affected_scope jsonb NOT NULL CHECK (jsonb_typeof(affected_scope)='object'),
        item_count integer NOT NULL CHECK (item_count>0),
        state text NOT NULL DEFAULT 'published' CHECK (state='published'),
        principal_id text NOT NULL, request_id text NOT NULL,
        published_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket,tenant_id,source_id,publication_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
        FOREIGN KEY (tenant_id,source_id) REFERENCES platform.source_registration,
        FOREIGN KEY (tenant_id,scope_id) REFERENCES platform.ownership_scope(tenant_id,scope_id)
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute("""CREATE TABLE platform.publication_item (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
        publication_id text NOT NULL, item_id text NOT NULL, incarnation uuid NOT NULL,
        prior_head_revision bigint NOT NULL CHECK (prior_head_revision>0),
        resulting_head_revision bigint NOT NULL CHECK (resulting_head_revision=prior_head_revision+1),
        resulting_domain_revision bigint NOT NULL CHECK (resulting_domain_revision>0),
        PRIMARY KEY (placement_bucket,tenant_id,source_id,publication_id,item_id),
        FOREIGN KEY (placement_bucket,tenant_id,source_id,publication_id)
          REFERENCES platform.publication,
        FOREIGN KEY (placement_bucket,tenant_id,source_id,item_id,incarnation)
          REFERENCES platform.canonical_item(placement_bucket,tenant_id,source_id,item_id,incarnation)
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute("""CREATE TABLE platform.publication_journal (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, source_id text NOT NULL,
        publication_id text NOT NULL, published_at timestamptz NOT NULL,
        normalized_request jsonb NOT NULL, normalized_hash text NOT NULL,
        principal_id text NOT NULL, request_id text NOT NULL,
        PRIMARY KEY (placement_bucket,tenant_id,source_id,publication_id,published_at),
        FOREIGN KEY (placement_bucket,tenant_id,source_id,publication_id)
          REFERENCES platform.publication
    ) PARTITION BY HASH (placement_bucket)""")
    for table in ("publication", "publication_item", "publication_journal"):
        secure(table)
        for bucket in range(4):
            child = f"{table}_b{bucket}"
            op.execute(
                f"CREATE TABLE platform.{child} PARTITION OF platform.{table} FOR VALUES WITH (MODULUS 4,REMAINDER {bucket})"
            )
            secure(child)
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_app")
    op.execute("""CREATE FUNCTION platform.lock_staged_item(
        p_tenant text,p_source text,p_scope text,p_item text)
        RETURNS TABLE (incarnation uuid,head_revision bigint,domain_revision bigint,
          lifecycle text,authority_generation bigint,scope_epoch bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT c.incarnation,c.head_revision,c.domain_revision,c.lifecycle,
          c.authority_generation,c.scope_epoch FROM platform.canonical_item c
        WHERE c.tenant_id=p_tenant AND c.source_id=p_source AND c.scope_id=p_scope
          AND c.item_id=p_item
          AND p_tenant=current_setting('app.tenant_id',true)
          AND p_source=current_setting('app.source_id',true)
        FOR UPDATE $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.lock_staged_item FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.lock_staged_item TO search_app")
    op.execute("""CREATE FUNCTION platform.activate_staged_item(
        p_bucket smallint,p_tenant text,p_source text,p_item text,p_incarnation uuid,
        p_prior_head bigint,p_resulting_head bigint) RETURNS boolean
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        UPDATE platform.canonical_item SET lifecycle='active',head_revision=p_resulting_head
        WHERE placement_bucket=p_bucket AND tenant_id=p_tenant AND source_id=p_source
          AND item_id=p_item AND incarnation=p_incarnation AND lifecycle='unpublished'
          AND head_revision=p_prior_head AND p_resulting_head=p_prior_head+1
          AND p_tenant=current_setting('app.tenant_id',true)
          AND p_source=current_setting('app.source_id',true)
        RETURNING true $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.activate_staged_item FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.activate_staged_item TO search_app")
    op.execute("ALTER TABLE platform.outbox ALTER COLUMN receipt_id DROP NOT NULL")
    op.execute("ALTER TABLE platform.outbox ADD COLUMN publication_id text")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_origin_check CHECK (
        (receipt_id IS NOT NULL AND publication_id IS NULL)
        OR (receipt_id IS NULL AND publication_id IS NOT NULL))""")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_publication_fkey
        FOREIGN KEY (placement_bucket,tenant_id,source_id,publication_id)
        REFERENCES platform.publication(placement_bucket,tenant_id,source_id,publication_id)""")
    op.execute("GRANT INSERT (publication_id) ON platform.outbox TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.publication) THEN
        RAISE EXCEPTION 'Retain publication audit history; reconcile explicitly before downgrade';
        END IF; END $$""")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_publication_fkey")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_origin_check")
    op.execute("ALTER TABLE platform.outbox DROP COLUMN publication_id")
    op.execute("ALTER TABLE platform.outbox ALTER COLUMN receipt_id SET NOT NULL")
    op.execute("DROP FUNCTION platform.activate_staged_item")
    op.execute("DROP FUNCTION platform.lock_staged_item")
    for table in ("publication_journal", "publication_item", "publication"):
        op.execute(f"DROP TABLE platform.{table}")
