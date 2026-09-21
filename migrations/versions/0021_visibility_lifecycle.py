"""Add the frozen bidirectional canonical publication lifecycle transition."""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


FUNCTION = """CREATE OR REPLACE FUNCTION platform.apply_canonical_item_mutation(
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
        (p_operation='set_visibility' AND p_old_lifecycle IN ('active','unpublished')
          AND p_new_lifecycle IN ('active','unpublished')
          AND p_new_lifecycle<>p_old_lifecycle AND p_new_incarnation=p_old_incarnation
          AND p_new_generation=p_old_generation AND p_new_head=p_expected_head+1
          AND p_new_domain=p_expected_domain AND p_deletion_floor<p_new_head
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
    END $$"""


VISIBILITY_BRANCH = """        OR
        (p_operation='set_visibility' AND p_old_lifecycle IN ('active','unpublished')
          AND p_new_lifecycle IN ('active','unpublished')
          AND p_new_lifecycle<>p_old_lifecycle AND p_new_incarnation=p_old_incarnation
          AND p_new_generation=p_old_generation AND p_new_head=p_expected_head+1
          AND p_new_domain=p_expected_domain AND p_deletion_floor<p_new_head
          AND p_deleted_at IS NULL AND jsonb_typeof(p_metadata)='object')
"""


def upgrade() -> None:
    op.execute(FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION platform.apply_canonical_item_mutation FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.apply_canonical_item_mutation TO search_app")
    op.execute("GRANT EXECUTE ON FUNCTION platform.apply_canonical_item_mutation TO search_worker")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (
        SELECT FROM platform.mutation_journal
        WHERE normalized_request->>'operation'='set_visibility') THEN
        RAISE EXCEPTION 'Retain visibility mutation evidence before downgrade';
        END IF; END $$""")
    op.execute(FUNCTION.replace(VISIBILITY_BRANCH, ""))
