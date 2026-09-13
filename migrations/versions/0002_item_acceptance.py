"""Item-create acceptance: partitioned truth, immutable evidence and durable intent.

Four local hash partitions are not a production sizing claim. All unique keys include
bucket and tenant; composite foreign keys pin each row to the tenant's single mapping.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


TENANT_POLICY = "tenant_id = current_setting('app.tenant_id', true)"
SOURCE_POLICY = TENANT_POLICY + " AND source_id = current_setting('app.source_id', true)"


def secure(table: str, policy: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY isolation ON platform.{table} USING ({policy}) WITH CHECK ({policy})"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.source_registration (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        source_id text NOT NULL CHECK (length(source_id) BETWEEN 1 AND 128),
        principal_id text NOT NULL,
        active boolean NOT NULL DEFAULT true,
        credential_version bigint NOT NULL DEFAULT 1 CHECK (credential_version > 0),
        ordering_mode text NOT NULL DEFAULT 'platform_cas' CHECK (ordering_mode = 'platform_cas'),
        PRIMARY KEY (tenant_id, source_id)
    )""")
    secure("source_registration", SOURCE_POLICY)
    op.execute("GRANT SELECT ON platform.source_registration TO search_app")
    op.execute("""CREATE TABLE platform.ownership_scope (
        tenant_id text NOT NULL,
        source_id text NOT NULL,
        scope_id text NOT NULL DEFAULT 'items',
        entity_type text NOT NULL DEFAULT 'item' CHECK (entity_type = 'item'),
        domain text NOT NULL DEFAULT 'metadata' CHECK (domain = 'metadata'),
        lifecycle_allowed boolean NOT NULL DEFAULT true,
        authority_generation bigint NOT NULL DEFAULT 1 CHECK (authority_generation > 0),
        scope_epoch bigint NOT NULL DEFAULT 1 CHECK (scope_epoch > 0),
        mutation_revision bigint NOT NULL DEFAULT 0 CHECK (mutation_revision >= 0),
        PRIMARY KEY (tenant_id, scope_id),
        UNIQUE (tenant_id, entity_type, domain),
        FOREIGN KEY (tenant_id, source_id) REFERENCES platform.source_registration
    )""")
    secure("ownership_scope", SOURCE_POLICY)
    op.execute("GRANT SELECT, UPDATE(mutation_revision) ON platform.ownership_scope TO search_app")
    common = """placement_bucket smallint NOT NULL, tenant_id text NOT NULL,
        source_id text NOT NULL,
        FOREIGN KEY (tenant_id, placement_bucket) REFERENCES platform.tenant(tenant_id, placement_bucket),
        FOREIGN KEY (tenant_id, source_id) REFERENCES platform.source_registration(tenant_id, source_id)"""
    op.execute(f"""CREATE TABLE platform.canonical_item (
        {common}, item_id text NOT NULL CHECK (length(item_id) BETWEEN 1 AND 128),
        incarnation uuid NOT NULL, head_revision bigint NOT NULL CHECK (head_revision > 0),
        domain_revision bigint NOT NULL CHECK (domain_revision > 0),
        lifecycle text NOT NULL DEFAULT 'unpublished' CHECK (lifecycle = 'unpublished'),
        metadata jsonb NOT NULL CHECK (jsonb_typeof(metadata) = 'object'),
        scope_id text NOT NULL, authority_generation bigint NOT NULL CHECK (authority_generation > 0),
        scope_epoch bigint NOT NULL CHECK (scope_epoch > 0),
        created_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket, tenant_id, item_id),
        UNIQUE (placement_bucket, tenant_id, source_id, item_id, incarnation),
        FOREIGN KEY (tenant_id, scope_id) REFERENCES platform.ownership_scope(tenant_id, scope_id)
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute(f"""CREATE TABLE platform.mutation_receipt (
        {common}, receipt_id uuid NOT NULL, event_id text NOT NULL,
        normalized_hash text NOT NULL CHECK (normalized_hash ~ '^sha256:[0-9a-f]{{64}}$'),
        item_id text NOT NULL, incarnation uuid NOT NULL,
        head_revision bigint NOT NULL CHECK (head_revision > 0),
        domain_revision bigint NOT NULL CHECK (domain_revision > 0),
        scope_epoch bigint NOT NULL CHECK (scope_epoch > 0),
        accepted_at timestamptz NOT NULL, request_id text NOT NULL, principal_id text NOT NULL,
        acceptance text NOT NULL DEFAULT 'accepted' CHECK (acceptance = 'accepted'),
        PRIMARY KEY (placement_bucket, tenant_id, source_id, event_id),
        UNIQUE (placement_bucket, tenant_id, receipt_id),
        UNIQUE (placement_bucket, tenant_id, source_id, receipt_id),
        FOREIGN KEY (placement_bucket, tenant_id, source_id, item_id, incarnation)
            REFERENCES platform.canonical_item(placement_bucket, tenant_id, source_id, item_id, incarnation)
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute(f"""CREATE TABLE platform.mutation_journal (
        {common}, receipt_id uuid NOT NULL, accepted_at timestamptz NOT NULL,
        normalized_request jsonb NOT NULL, normalized_hash text NOT NULL,
        principal_id text NOT NULL, request_id text NOT NULL,
        PRIMARY KEY (placement_bucket, tenant_id, source_id, receipt_id, accepted_at),
        FOREIGN KEY (placement_bucket, tenant_id, source_id, receipt_id)
            REFERENCES platform.mutation_receipt(placement_bucket, tenant_id, source_id, receipt_id)
    ) PARTITION BY HASH (placement_bucket)""")
    op.execute(f"""CREATE TABLE platform.outbox (
        {common}, work_id uuid NOT NULL, receipt_id uuid NOT NULL,
        kind text NOT NULL CHECK (kind = 'item_projection_requested'),
        item_id text NOT NULL, incarnation uuid NOT NULL,
        target_head_revision bigint NOT NULL CHECK (target_head_revision > 0),
        placement_epoch bigint NOT NULL CHECK (placement_epoch > 0),
        state text NOT NULL DEFAULT 'pending' CHECK (state = 'pending'),
        created_at timestamptz NOT NULL,
        PRIMARY KEY (placement_bucket, tenant_id, work_id),
        UNIQUE (placement_bucket, tenant_id, source_id, receipt_id),
        FOREIGN KEY (placement_bucket, tenant_id, source_id, receipt_id)
            REFERENCES platform.mutation_receipt(placement_bucket, tenant_id, source_id, receipt_id)
    ) PARTITION BY HASH (placement_bucket)""")
    for table in ("canonical_item", "mutation_receipt", "mutation_journal", "outbox"):
        secure(table, SOURCE_POLICY)
        op.execute(f"GRANT SELECT, INSERT ON platform.{table} TO search_app")
        for partition in range(4):
            child = f"{table}_b{partition}"
            suffix = " PARTITION BY RANGE (accepted_at)" if table == "mutation_journal" else ""
            op.execute(
                f"CREATE TABLE platform.{child} PARTITION OF platform.{table} "
                f"FOR VALUES WITH (MODULUS 4, REMAINDER {partition}){suffix}"
            )
            secure(child, SOURCE_POLICY)
            if table == "mutation_journal":
                op.execute(
                    f"CREATE TABLE platform.{child}_local PARTITION OF platform.{child} DEFAULT"
                )
                secure(f"{child}_local", SOURCE_POLICY)
            # No direct child grants: app queries through secured partition parents.
    op.execute(
        "CREATE INDEX outbox_pending ON platform.outbox (tenant_id, created_at) WHERE state = 'pending'"
    )


def downgrade() -> None:
    for table in (
        "outbox",
        "mutation_journal",
        "mutation_receipt",
        "canonical_item",
        "ownership_scope",
        "source_registration",
    ):
        op.execute(f"DROP TABLE platform.{table}")
