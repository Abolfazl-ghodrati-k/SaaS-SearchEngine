"""Default-off, source-scoped durable controlled routing and privacy cleanup."""

from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = None
depends_on = None


TABLES = (
    "routing_policy_revision",
    "routing_policy_audit",
    "routing_policy_current",
    "routing_assignment",
    "routing_request",
    "routing_token",
)


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.routing_policy_revision (
      tenant_id text NOT NULL, source_id text NOT NULL, revision bigint NOT NULL CHECK(revision>0),
      policy jsonb NOT NULL CHECK(jsonb_typeof(policy)='object'),
      policy_digest text NOT NULL CHECK(policy_digest ~ '^[a-f0-9]{64}$'),
      created_at timestamptz NOT NULL, retain_until timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,revision),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      CHECK(retain_until>created_at AND retain_until<=created_at+interval '30 days')
    )""")
    op.execute("""CREATE TABLE platform.routing_policy_audit (
      tenant_id text NOT NULL, source_id text NOT NULL, revision bigint NOT NULL,
      expected_revision bigint NOT NULL CHECK(expected_revision>=0),
      actor text NOT NULL CHECK(length(actor) BETWEEN 1 AND 200),
      reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 256),
      changed_at timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,revision),
      FOREIGN KEY(tenant_id,source_id,revision)
        REFERENCES platform.routing_policy_revision ON DELETE CASCADE
    )""")
    op.execute("""CREATE TABLE platform.routing_policy_current (
      tenant_id text NOT NULL, source_id text NOT NULL, revision bigint NOT NULL,
      PRIMARY KEY(tenant_id,source_id),
      FOREIGN KEY(tenant_id,source_id,revision)
        REFERENCES platform.routing_policy_revision ON DELETE CASCADE
    )""")
    # Source deletion reaches revisions and assignments through separate cascades.
    # Check revision references after those cascades have removed requests.
    op.execute("""CREATE TABLE platform.routing_assignment (
      tenant_id text NOT NULL, source_id text NOT NULL,
      experiment_id text NOT NULL CHECK(length(experiment_id) BETWEEN 1 AND 64),
      session_id uuid NOT NULL, revision bigint,
      arm text NOT NULL CHECK(arm IN ('control','treatment','excluded')),
      target text NOT NULL CHECK(target IN ('incumbent','candidate')),
      bucket integer CHECK(bucket BETWEEN 0 AND 9999), eligible boolean NOT NULL,
      reason text NOT NULL CHECK(reason IN ('disabled','bot','ineligible','control','treatment')),
      created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
      retain_until timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,experiment_id,session_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      FOREIGN KEY(tenant_id,source_id,revision)
        REFERENCES platform.routing_policy_revision DEFERRABLE INITIALLY DEFERRED,
      CHECK(expires_at>created_at AND expires_at<=created_at+interval '1 day'),
      CHECK(retain_until>=expires_at AND retain_until<=created_at+interval '30 days'),
      CHECK(eligible=(arm<>'excluded')),
      CHECK((arm='excluded')=(bucket IS NULL))
    )""")
    op.execute("""CREATE TABLE platform.routing_request (
      tenant_id text NOT NULL, source_id text NOT NULL, request_id uuid NOT NULL,
      journey_id uuid NOT NULL, session_id uuid NOT NULL, experiment_id text NOT NULL,
      revision bigint, key_hash text NOT NULL CHECK(key_hash ~ '^[a-f0-9]{64}$'),
      body_hash text NOT NULL CHECK(body_hash ~ '^[a-f0-9]{64}$'),
      search_digest text NOT NULL CHECK(search_digest ~ '^[a-f0-9]{64}$'),
      arm text NOT NULL CHECK(arm IN ('control','treatment','excluded')),
      target text NOT NULL CHECK(target IN ('incumbent','candidate')),
      bucket integer CHECK(bucket BETWEEN 0 AND 9999), eligible boolean NOT NULL,
      reason text NOT NULL CHECK(reason IN ('disabled','bot','ineligible','control','treatment','continuation')),
      created_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
      retain_until timestamptz NOT NULL, measurement_search_id uuid,
      response_status integer CHECK(response_status BETWEEN 100 AND 599),
      generation_id uuid, receipt_at timestamptz,
      PRIMARY KEY(tenant_id,source_id,request_id),
      UNIQUE(tenant_id,source_id,key_hash),
      FOREIGN KEY(tenant_id,source_id,experiment_id,session_id)
        REFERENCES platform.routing_assignment ON DELETE CASCADE,
      FOREIGN KEY(tenant_id,source_id,revision)
        REFERENCES platform.routing_policy_revision DEFERRABLE INITIALLY DEFERRED,
      FOREIGN KEY(tenant_id,source_id,journey_id)
        REFERENCES platform.routing_request ON DELETE CASCADE,
      CHECK(expires_at>created_at AND retain_until>=expires_at),
      CHECK(retain_until<=created_at+interval '30 days'),
      CHECK(eligible=(arm<>'excluded')),
      CHECK((arm='excluded')=(bucket IS NULL))
    )""")
    op.execute("""CREATE TABLE platform.routing_token (
      tenant_id text NOT NULL, source_id text NOT NULL, journey_id uuid NOT NULL,
      kind text NOT NULL CHECK(kind IN ('cursor','context')),
      token_hash text NOT NULL CHECK(token_hash ~ '^[a-f0-9]{64}$'),
      expires_at timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,journey_id,kind,token_hash),
      FOREIGN KEY(tenant_id,source_id,journey_id)
        REFERENCES platform.routing_request ON DELETE CASCADE
    )""")
    for table in TABLES:
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
        op.execute(f"GRANT SELECT ON platform.{table} TO search_app")
        op.execute(f"""CREATE POLICY routing_owner ON platform.{table}
          USING(tenant_id=current_setting('app.tenant_id',true)
            AND source_id=current_setting('app.source_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true)
            AND source_id=current_setting('app.source_id',true))""")
    for table in ("routing_assignment", "routing_request", "routing_token"):
        op.execute(f"GRANT INSERT,DELETE ON platform.{table} TO search_app")
    op.execute(
        "GRANT UPDATE(response_status,generation_id,receipt_at) ON platform.routing_request TO search_app"
    )
    for table in ("routing_policy_revision", "routing_assignment", "routing_request"):
        op.execute(
            f"CREATE INDEX {table}_retention ON platform.{table}(tenant_id,source_id,retain_until)"
        )
    op.execute(
        "CREATE INDEX routing_request_session ON platform.routing_request(tenant_id,source_id,session_id)"
    )
    op.execute(
        "CREATE INDEX routing_request_assignment ON platform.routing_request(tenant_id,source_id,experiment_id,session_id)"
    )
    op.execute(
        "CREATE INDEX routing_request_journey ON platform.routing_request(tenant_id,source_id,journey_id)"
    )
    op.execute(
        "CREATE INDEX routing_request_measurement ON platform.routing_request(tenant_id,source_id,measurement_search_id)"
    )
    op.execute(
        "CREATE INDEX routing_assignment_revision ON platform.routing_assignment(tenant_id,source_id,revision)"
    )
    op.execute(
        "CREATE INDEX routing_request_revision ON platform.routing_request(tenant_id,source_id,revision)"
    )
    op.execute(
        "CREATE INDEX routing_assignment_session ON platform.routing_assignment(tenant_id,source_id,session_id)"
    )
    op.execute(
        "CREATE INDEX routing_token_expiry ON platform.routing_token(tenant_id,source_id,expires_at)"
    )
    op.execute("""CREATE INDEX routing_policy_experiment ON platform.routing_policy_revision
      (tenant_id,source_id,(policy->>'experiment_id'),(policy->>'mode'))""")
    op.execute("""CREATE FUNCTION platform.routing_immutable() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
        RAISE EXCEPTION 'Routing policy revisions and audit facts are append-only';
      END $$""")
    for table in ("routing_policy_revision", "routing_policy_audit"):
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE ON platform.{table} FOR EACH ROW EXECUTE FUNCTION platform.routing_immutable()"
        )
    # Existing measurement privacy deletion owns the same advisory source fence.
    # Invoker privileges and forced RLS keep the cleanup within the caller's scope.
    op.execute("""CREATE FUNCTION platform.routing_delete_session() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
        DELETE FROM platform.routing_assignment
          WHERE tenant_id=NEW.tenant_id AND source_id=NEW.source_id AND session_id=NEW.session_id;
        RETURN NEW;
      END $$""")
    op.execute("""CREATE TRIGGER routing_privacy_cleanup
      AFTER INSERT OR UPDATE ON platform.measurement_deleted_session
      FOR EACH ROW EXECUTE FUNCTION platform.routing_delete_session()""")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.routing_immutable() FROM PUBLIC,search_app,search_worker"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION platform.routing_delete_session() FROM PUBLIC,search_app,search_worker"
    )


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.routing_policy_revision)
        OR EXISTS(SELECT FROM platform.routing_assignment) THEN
        RAISE EXCEPTION 'Preserve routing provenance and pinned journeys before downgrade';
      END IF;
    END $$""")
    op.execute("DROP TRIGGER routing_privacy_cleanup ON platform.measurement_deleted_session")
    op.execute("DROP FUNCTION platform.routing_delete_session()")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE platform.{table}")
    op.execute("DROP FUNCTION platform.routing_immutable()")
