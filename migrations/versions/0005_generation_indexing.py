"""Generation-bound work, indexed coverage and append-only lifecycle evidence."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.search_generation (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
        physical_index text NOT NULL,
        schema_version text NOT NULL DEFAULT 'title-index-v1' CHECK (schema_version='title-index-v1'),
        state text NOT NULL DEFAULT 'creating' CHECK (state IN ('creating','building','active','retired')),
        version bigint NOT NULL DEFAULT 1 CHECK (version>0),
        epoch bigint NOT NULL DEFAULT 1 CHECK (epoch>0),
        seed_cursor text, seeding_complete boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        activated_at timestamptz, retired_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,generation_id),
        FOREIGN KEY (tenant_id,placement_bucket) REFERENCES platform.tenant(tenant_id,placement_bucket),
        CHECK (physical_index='sp-title-v1-' || replace(generation_id::text,'-',''))
    )""")
    op.execute(
        "CREATE UNIQUE INDEX one_active_generation ON platform.search_generation (tenant_id) WHERE state='active'"
    )
    op.execute("""CREATE TABLE platform.generation_transition (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
        version bigint NOT NULL, state text NOT NULL, actor text NOT NULL,
        happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,version),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id) REFERENCES platform.search_generation
    )""")
    op.execute("""CREATE TABLE platform.index_work (
        placement_bucket smallint NOT NULL, tenant_id text NOT NULL, generation_id uuid NOT NULL,
        item_id text NOT NULL, projection_revision bigint NOT NULL CHECK (projection_revision>0),
        generation_epoch bigint NOT NULL, incarnation uuid NOT NULL, canonical_revision bigint NOT NULL,
        materialization jsonb NOT NULL, materialization_hash text NOT NULL,
        state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','processing','retry_wait','completed','cancelled','quarantined')),
        worker_id text, lease_token uuid, lease_until timestamptz,
        attempts bigint NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        last_error_code text, completed_at timestamptz,
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id) REFERENCES platform.search_generation,
        FOREIGN KEY (placement_bucket,tenant_id,item_id) REFERENCES platform.item_materialization,
        CHECK ((state='processing' AND worker_id IS NOT NULL AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
            OR (state<>'processing' AND worker_id IS NULL AND lease_token IS NULL AND lease_until IS NULL)),
        CHECK ((state='completed')=(completed_at IS NOT NULL))
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute(
        "CREATE INDEX index_work_due ON platform.index_work (tenant_id,next_attempt_at) WHERE state IN ('pending','retry_wait')"
    )
    op.execute(
        "CREATE INDEX index_work_expired ON platform.index_work (tenant_id,lease_until) WHERE state='processing'"
    )
    op.execute("""CREATE TABLE platform.index_progress (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,item_id text NOT NULL,
        projection_revision bigint NOT NULL, canonical_revision bigint NOT NULL, incarnation uuid NOT NULL,
        materialization_hash text NOT NULL,indexed_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id) REFERENCES platform.search_generation,
        FOREIGN KEY (placement_bucket,tenant_id,item_id) REFERENCES platform.item_materialization
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute("""CREATE TABLE platform.index_transition (
        placement_bucket smallint NOT NULL,tenant_id text NOT NULL,generation_id uuid NOT NULL,item_id text NOT NULL,
        projection_revision bigint NOT NULL,attempt bigint NOT NULL,state text NOT NULL,actor text NOT NULL,
        reason text NOT NULL,happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision,attempt,state),
        FOREIGN KEY (placement_bucket,tenant_id,generation_id,item_id,projection_revision) REFERENCES platform.index_work
    ) PARTITION BY HASH (placement_bucket)""")
    for table in (
        "search_generation",
        "generation_transition",
        "index_work",
        "index_progress",
        "index_transition",
    ):
        children = [table]
        if table in ("index_work", "index_progress", "index_transition"):
            for i in range(4):
                child = f"{table}_b{i}"
                op.execute(
                    f"CREATE TABLE platform.{child} PARTITION OF platform.{table} FOR VALUES WITH (MODULUS 4,REMAINDER {i})"
                )
                children.append(child)
        for child in children:
            op.execute(f"ALTER TABLE platform.{child} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE platform.{child} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY worker_tenant ON platform.{child} TO search_worker USING (tenant_id=current_setting('app.tenant_id',true)) WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
            )
        op.execute(f"GRANT SELECT,INSERT ON platform.{table} TO search_worker")
    op.execute(
        "GRANT UPDATE ON platform.search_generation,platform.index_work,platform.index_progress TO search_worker"
    )
    for table in ("search_generation", "index_progress", "index_work"):
        op.execute(f"GRANT SELECT ON platform.{table} TO search_app")
        op.execute(
            f"CREATE POLICY api_tenant ON platform.{table} FOR SELECT TO search_app USING (tenant_id=current_setting('app.tenant_id',true))"
        )
    op.execute(
        "ALTER TABLE platform.item_materialization DROP CONSTRAINT item_materialization_indexing_state_check"
    )
    op.execute(
        "ALTER TABLE platform.item_materialization ADD CONSTRAINT item_materialization_indexing_state_check CHECK (indexing_state IN ('pending','indexed'))"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM platform.search_generation) THEN
        RAISE EXCEPTION 'Retain generation history; reconcile explicitly before downgrade'; END IF; END $$""")
    for table in (
        "index_transition",
        "index_progress",
        "index_work",
        "generation_transition",
        "search_generation",
    ):
        op.execute(f"DROP TABLE platform.{table}")
    op.execute(
        "ALTER TABLE platform.item_materialization DROP CONSTRAINT item_materialization_indexing_state_check"
    )
    op.execute(
        "ALTER TABLE platform.item_materialization ADD CONSTRAINT item_materialization_indexing_state_check CHECK (indexing_state='pending')"
    )
