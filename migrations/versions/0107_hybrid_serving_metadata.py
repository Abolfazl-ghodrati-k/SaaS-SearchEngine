"""Scoped read access to verified hybrid query metadata."""

from alembic import op

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None

COLUMNS = {
    "hybrid_generation": "placement_bucket,tenant_id,generation_id,manifest,space_id,enabled,control_epoch",
    "hybrid_vector_index": "placement_bucket,tenant_id,generation_id,physical_index,physical_uuid,mapping_digest",
    "hybrid_embedding_work": (
        "placement_bucket,tenant_id,generation_id,generation_version,generation_epoch,control_epoch,"
        "item_id,state,incarnation,projection_revision,input_sha256"
    ),
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        op.execute(f"GRANT SELECT ({columns}) ON platform.{table} TO search_app")
        op.execute(f"""CREATE POLICY api_hybrid_metadata ON platform.{table}
          FOR SELECT TO search_app USING (
            tenant_id=current_setting('app.tenant_id',true) AND
            (SELECT EXISTS (
              SELECT FROM platform.source_registration s
              WHERE s.tenant_id=current_setting('app.tenant_id',true)
                AND s.source_id=current_setting('app.source_id',true)
                AND s.principal_id=current_setting('app.principal_id',true)
                AND s.credential_version::text=current_setting('app.credential_version',true)
                AND s.active
            ))
          )""")


def downgrade() -> None:
    for table, columns in COLUMNS.items():
        op.execute(f"DROP POLICY api_hybrid_metadata ON platform.{table}")
        op.execute(f"REVOKE SELECT ({columns}) ON platform.{table} FROM search_app")
