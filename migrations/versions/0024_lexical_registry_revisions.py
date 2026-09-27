"""Durable immutable lexical registry revisions and tenant-scoped CAS heads."""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def secure(table: str) -> None:
    op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_scope ON platform.{table} TO search_app "
        "USING (tenant_id=current_setting('app.tenant_id',true)) "
        "WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.lexical_registry_revision (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
        revision bigint NOT NULL CHECK (revision>0),
        schema_version text NOT NULL CHECK (schema_version='1.0'),
        surface text NOT NULL CHECK (surface='catalog'),
        semantic_digest text NOT NULL CHECK (semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        normalized_configuration jsonb NOT NULL
          CHECK (jsonb_typeof(normalized_configuration)='object')
          CHECK (normalized_configuration->>'registry_id'=registry_id)
          CHECK ((normalized_configuration->>'revision')::bigint=revision)
          CHECK (normalized_configuration->>'schema_version'=schema_version)
          CHECK (normalized_configuration->>'surface'=surface),
        publication_id text NOT NULL CHECK (length(publication_id) BETWEEN 1 AND 128),
        expected_head_revision bigint CHECK (expected_head_revision>0),
        principal_id text NOT NULL,
        source_id text NOT NULL,
        request_id text NOT NULL,
        published_at timestamptz NOT NULL,
        PRIMARY KEY (tenant_id,registry_id,revision),
        UNIQUE (tenant_id,registry_id,publication_id),
        UNIQUE (tenant_id,registry_id,revision,semantic_digest)
    )""")
    op.execute("""CREATE TABLE platform.lexical_registry_head (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
        revision bigint NOT NULL CHECK (revision>0),
        semantic_digest text NOT NULL CHECK (semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        publication_id text NOT NULL CHECK (length(publication_id) BETWEEN 1 AND 128),
        published_at timestamptz NOT NULL,
        PRIMARY KEY (tenant_id,registry_id),
        FOREIGN KEY (tenant_id,registry_id,revision,semantic_digest)
          REFERENCES platform.lexical_registry_revision
            (tenant_id,registry_id,revision,semantic_digest)
    )""")
    for table in ("lexical_registry_revision", "lexical_registry_head"):
        secure(table)
    op.execute("GRANT SELECT,INSERT ON platform.lexical_registry_revision TO search_app")
    op.execute("GRANT SELECT,INSERT,UPDATE ON platform.lexical_registry_head TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.lexical_registry_revision) THEN
          RAISE EXCEPTION 'Retain lexical registry history; remove it explicitly before downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.lexical_registry_head")
    op.execute("DROP TABLE platform.lexical_registry_revision")
