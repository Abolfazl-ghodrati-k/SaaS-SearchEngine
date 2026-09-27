"""Durable tenant-scoped lexical registry activation intent."""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.lexical_registry_activation_intent (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        activation_id text NOT NULL CHECK (length(activation_id) BETWEEN 1 AND 128),
        registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
        registry_revision bigint NOT NULL CHECK (registry_revision>0),
        state text NOT NULL CHECK (state='requested'),
        principal_id text NOT NULL,
        source_id text NOT NULL,
        request_id text NOT NULL,
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL CHECK (updated_at>=created_at),
        PRIMARY KEY (tenant_id,activation_id),
        FOREIGN KEY (tenant_id,registry_id,registry_revision)
          REFERENCES platform.lexical_registry_revision (tenant_id,registry_id,revision)
    )""")
    op.execute(
        "CREATE INDEX lexical_registry_activation_target_idx "
        "ON platform.lexical_registry_activation_intent "
        "(tenant_id,registry_id,registry_revision,created_at)"
    )
    op.execute("ALTER TABLE platform.lexical_registry_activation_intent ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.lexical_registry_activation_intent FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_scope
        ON platform.lexical_registry_activation_intent TO search_app
        USING (tenant_id=current_setting('app.tenant_id',true))
        WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.lexical_registry_activation_intent TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.lexical_registry_activation_intent) THEN
          RAISE EXCEPTION 'Retain lexical registry activation history; remove it explicitly before downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.lexical_registry_activation_intent")
