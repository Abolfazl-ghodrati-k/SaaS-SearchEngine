"""Durable deterministic lexical registry compatibility analyses."""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""ALTER TABLE platform.lexical_registry_activation_intent
        ADD CONSTRAINT lexical_registry_activation_target_key
        UNIQUE (tenant_id,registry_id,activation_id,registry_revision)""")
    op.execute("""CREATE TABLE platform.lexical_registry_compatibility_analysis (
        tenant_id text NOT NULL REFERENCES platform.tenant(tenant_id),
        analysis_id text NOT NULL CHECK (length(analysis_id) BETWEEN 1 AND 128),
        activation_id text NOT NULL CHECK (length(activation_id) BETWEEN 1 AND 128),
        registry_id text NOT NULL CHECK (length(registry_id) BETWEEN 1 AND 128),
        baseline_revision bigint CHECK (baseline_revision>0),
        baseline_semantic_digest text
          CHECK (baseline_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        target_revision bigint NOT NULL CHECK (target_revision>0),
        target_semantic_digest text NOT NULL
          CHECK (target_semantic_digest ~ '^sha256:[0-9a-f]{64}$'),
        algorithm_version text NOT NULL CHECK (algorithm_version='1.0'),
        classification text NOT NULL CHECK (classification IN
          ('initial_configuration','no_change','query_compatible',
           'rebuild_required','unsupported')),
        differences jsonb NOT NULL CHECK (jsonb_typeof(differences)='array'),
        principal_id text NOT NULL,
        source_id text NOT NULL,
        request_id text NOT NULL,
        created_at timestamptz NOT NULL,
        PRIMARY KEY (tenant_id,analysis_id),
        CHECK ((baseline_revision IS NULL)=(baseline_semantic_digest IS NULL)),
        FOREIGN KEY (tenant_id,registry_id,activation_id,target_revision)
          REFERENCES platform.lexical_registry_activation_intent
            (tenant_id,registry_id,activation_id,registry_revision),
        FOREIGN KEY (tenant_id,registry_id,target_revision,target_semantic_digest)
          REFERENCES platform.lexical_registry_revision
            (tenant_id,registry_id,revision,semantic_digest),
        FOREIGN KEY (tenant_id,registry_id,baseline_revision,baseline_semantic_digest)
          REFERENCES platform.lexical_registry_revision
            (tenant_id,registry_id,revision,semantic_digest)
    )""")
    op.execute("""CREATE INDEX lexical_registry_compatibility_activation_idx
        ON platform.lexical_registry_compatibility_analysis
          (tenant_id,registry_id,activation_id,created_at)""")
    op.execute(
        "ALTER TABLE platform.lexical_registry_compatibility_analysis ENABLE ROW LEVEL SECURITY"
    )
    op.execute(
        "ALTER TABLE platform.lexical_registry_compatibility_analysis FORCE ROW LEVEL SECURITY"
    )
    op.execute("""CREATE POLICY tenant_scope
        ON platform.lexical_registry_compatibility_analysis TO search_app
        USING (tenant_id=current_setting('app.tenant_id',true))
        WITH CHECK (tenant_id=current_setting('app.tenant_id',true))""")
    op.execute(
        "GRANT SELECT,INSERT ON platform.lexical_registry_compatibility_analysis TO search_app"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM platform.lexical_registry_compatibility_analysis) THEN
          RAISE EXCEPTION 'Retain registry compatibility history; remove it explicitly before downgrade';
        END IF;
    END $$""")
    op.execute("DROP TABLE platform.lexical_registry_compatibility_analysis")
    op.execute("""ALTER TABLE platform.lexical_registry_activation_intent
        DROP CONSTRAINT lexical_registry_activation_target_key""")
