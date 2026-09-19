"""Complete item lifecycle, revision floors and fenced mutation functions."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.canonical_item
        ADD COLUMN incarnation_generation bigint NOT NULL DEFAULT 1 CHECK (incarnation_generation>0),
        ADD COLUMN deletion_head_revision bigint NOT NULL DEFAULT 0 CHECK (deletion_head_revision>=0),
        ADD COLUMN deleted_at timestamptz,
        ADD CONSTRAINT canonical_item_deletion_floor_check CHECK (
          (lifecycle='tombstoned' AND deleted_at IS NOT NULL
            AND deletion_head_revision=head_revision AND metadata='{}'::jsonb)
          OR (lifecycle<>'tombstoned' AND deleted_at IS NULL
            AND deletion_head_revision<head_revision))""")
    # Receipts/publication evidence retain historical incarnation values. They must
    # not reference the mutable current-incarnation ledger row.
    op.execute("""ALTER TABLE platform.mutation_receipt DROP CONSTRAINT
        mutation_receipt_placement_bucket_tenant_id_source_id_item_fkey""")
    op.execute("""ALTER TABLE platform.publication_item DROP CONSTRAINT
        publication_item_placement_bucket_tenant_id_source_id_item_fkey""")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_state_check")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_completion_check")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_state_check CHECK
        (state IN ('pending','processing','retry_wait','completed','superseded'))""")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_completion_check CHECK (
        (state='completed' AND completed_at IS NOT NULL AND projected_revision>0
          AND projected_head_revision>=target_head_revision)
        OR (state='superseded' AND completed_at IS NOT NULL AND projected_revision IS NULL
          AND projected_head_revision>=target_head_revision)
        OR (state NOT IN ('completed','superseded') AND completed_at IS NULL
          AND projected_revision IS NULL AND projected_head_revision IS NULL))""")
    op.execute(
        "ALTER TABLE platform.projection_transition DROP CONSTRAINT projection_transition_state_check"
    )
    op.execute("""ALTER TABLE platform.projection_transition ADD CONSTRAINT
        projection_transition_state_check CHECK
        (state IN ('pending','processing','retry_wait','completed','superseded'))""")
    op.execute("""CREATE FUNCTION platform.lock_canonical_item(
        p_tenant text,p_source text,p_scope text,p_item text)
        RETURNS TABLE (incarnation uuid,incarnation_generation bigint,head_revision bigint,
          domain_revision bigint,lifecycle text,metadata jsonb,authority_generation bigint,
          scope_epoch bigint,deletion_head_revision bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
        SELECT c.incarnation,c.incarnation_generation,c.head_revision,c.domain_revision,
          c.lifecycle,c.metadata,c.authority_generation,c.scope_epoch,c.deletion_head_revision
        FROM platform.canonical_item c
        WHERE c.tenant_id=p_tenant AND c.source_id=p_source AND c.scope_id=p_scope
          AND c.item_id=p_item
          AND p_tenant=current_setting('app.tenant_id',true)
          AND p_source=current_setting('app.source_id',true)
        FOR UPDATE $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.lock_canonical_item FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.lock_canonical_item TO search_app")
    op.execute("""CREATE FUNCTION platform.apply_canonical_item_mutation(
        p_operation text,p_bucket smallint,p_tenant text,p_source text,p_item text,
        p_old_incarnation uuid,p_new_incarnation uuid,p_old_generation bigint,
        p_new_generation bigint,p_expected_head bigint,p_new_head bigint,
        p_expected_domain bigint,p_new_domain bigint,p_old_lifecycle text,
        p_new_lifecycle text,p_metadata jsonb,p_deletion_floor bigint,p_deleted_at timestamptz)
        RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,platform AS $$
        BEGIN
          IF p_tenant<>current_setting('app.tenant_id',true)
             OR p_source<>current_setting('app.source_id',true) THEN RETURN false; END IF;
          IF NOT (
            (p_operation IN ('replace','patch') AND p_old_lifecycle IN ('active','unpublished')
              AND p_new_lifecycle=p_old_lifecycle AND p_new_incarnation=p_old_incarnation
              AND p_new_generation=p_old_generation AND p_new_head=p_expected_head+1
              AND p_new_domain=p_expected_domain+1 AND p_deletion_floor<p_new_head
              AND p_deleted_at IS NULL AND jsonb_typeof(p_metadata)='object')
            OR
            (p_operation='delete' AND p_old_lifecycle IN ('active','unpublished')
              AND p_new_lifecycle='tombstoned' AND p_new_incarnation=p_old_incarnation
              AND p_new_generation=p_old_generation AND p_new_head=p_expected_head+1
              AND p_new_domain=p_expected_domain AND p_deletion_floor=p_new_head
              AND p_deleted_at IS NOT NULL AND p_metadata='{}'::jsonb)
            OR
            (p_operation='recreate' AND p_old_lifecycle='tombstoned'
              AND p_new_lifecycle='unpublished' AND p_new_incarnation<>p_old_incarnation
              AND p_new_generation=p_old_generation+1 AND p_new_head=p_expected_head+1
              AND p_new_domain=p_expected_domain+1 AND p_deletion_floor=p_expected_head
              AND p_deleted_at IS NULL AND jsonb_typeof(p_metadata)='object')
          ) THEN RETURN false; END IF;
          UPDATE platform.canonical_item SET incarnation=p_new_incarnation,
            incarnation_generation=p_new_generation,head_revision=p_new_head,
            domain_revision=p_new_domain,lifecycle=p_new_lifecycle,metadata=p_metadata,
            deletion_head_revision=p_deletion_floor,deleted_at=p_deleted_at
          WHERE placement_bucket=p_bucket AND tenant_id=p_tenant AND source_id=p_source
            AND item_id=p_item AND incarnation=p_old_incarnation
            AND incarnation_generation=p_old_generation AND head_revision=p_expected_head
            AND domain_revision=p_expected_domain AND lifecycle=p_old_lifecycle;
          RETURN FOUND;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION platform.apply_canonical_item_mutation FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.apply_canonical_item_mutation TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.canonical_item
        WHERE incarnation_generation>1 OR lifecycle='tombstoned') THEN
        RAISE EXCEPTION 'Retain incarnation and tombstone floors before downgrade'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.apply_canonical_item_mutation")
    op.execute("DROP FUNCTION platform.lock_canonical_item")
    op.execute(
        "ALTER TABLE platform.projection_transition DROP CONSTRAINT projection_transition_state_check"
    )
    op.execute("""ALTER TABLE platform.projection_transition ADD CONSTRAINT
        projection_transition_state_check CHECK
        (state IN ('pending','processing','retry_wait','completed'))""")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_completion_check")
    op.execute("ALTER TABLE platform.outbox DROP CONSTRAINT outbox_state_check")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_state_check CHECK
        (state IN ('pending','processing','retry_wait','completed'))""")
    op.execute("""ALTER TABLE platform.outbox ADD CONSTRAINT outbox_completion_check CHECK (
        (state='completed' AND completed_at IS NOT NULL AND projected_revision>0
          AND projected_head_revision>=target_head_revision)
        OR (state<>'completed' AND completed_at IS NULL AND projected_revision IS NULL
          AND projected_head_revision IS NULL))""")
    op.execute("""ALTER TABLE platform.publication_item ADD CONSTRAINT
        publication_item_placement_bucket_tenant_id_source_id_item_fkey
        FOREIGN KEY (placement_bucket,tenant_id,source_id,item_id,incarnation)
        REFERENCES platform.canonical_item(placement_bucket,tenant_id,source_id,item_id,incarnation)""")
    op.execute("""ALTER TABLE platform.mutation_receipt ADD CONSTRAINT
        mutation_receipt_placement_bucket_tenant_id_source_id_item_fkey
        FOREIGN KEY (placement_bucket,tenant_id,source_id,item_id,incarnation)
        REFERENCES platform.canonical_item(placement_bucket,tenant_id,source_id,item_id,incarnation)""")
    op.execute("""ALTER TABLE platform.canonical_item DROP CONSTRAINT
        canonical_item_deletion_floor_check, DROP COLUMN deleted_at,
        DROP COLUMN deletion_head_revision,DROP COLUMN incarnation_generation""")
