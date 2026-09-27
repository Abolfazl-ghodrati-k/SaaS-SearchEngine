"""Durable deterministic lexical registry compilation artifacts."""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.lexical_registry_compilation (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        compilation_id text NOT NULL CHECK (length(compilation_id) BETWEEN 1 AND 128),
        registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
        registry_revision bigint NOT NULL CHECK (registry_revision>0),
        registry_semantic_digest text NOT NULL
          CHECK (registry_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        compiler_version text NOT NULL CHECK (compiler_version='1.0'),
        artifact_schema_version text NOT NULL CHECK (artifact_schema_version='1.0'),
        compiled_semantic_digest text NOT NULL
          CHECK (compiled_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        compiled_artifact jsonb NOT NULL
          CHECK (jsonb_typeof(compiled_artifact)='object')
          CHECK (compiled_artifact->>'artifact_schema_version'=artifact_schema_version)
          CHECK (compiled_artifact->>'registry_schema_version'='1.0')
          CHECK (compiled_artifact->>'surface'='catalog'),
        principal_id text NOT NULL,
        source_id text NOT NULL,
        request_id text NOT NULL,
        created_at timestamptz NOT NULL,
        PRIMARY KEY (tenant_id,compilation_id),
        FOREIGN KEY
          (tenant_id,registry_id,registry_revision,registry_semantic_digest)
          REFERENCES platform.lexical_registry_revision
            (tenant_id,registry_id,revision,semantic_digest)
    )""")
    op.execute("""CREATE INDEX lexical_registry_compilation_revision_idx
        ON platform.lexical_registry_compilation
          (tenant_id,registry_id,registry_revision,created_at)""")
    op.execute("ALTER TABLE platform.lexical_registry_compilation ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.lexical_registry_compilation FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY tenant_scope
        ON platform.lexical_registry_compilation TO search_app
        USING (tenant_id=current_setting('app.tenant_id',true))
        WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute("GRANT SELECT,INSERT ON platform.lexical_registry_compilation TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.lexical_registry_compilation) THEN
          RAISE EXCEPTION 'Retain registry compilation history; remove it explicitly before downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.lexical_registry_compilation")
