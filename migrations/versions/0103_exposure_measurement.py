"""Opt-in, source-scoped search measurement and event attribution."""

from alembic import op

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.measurement_search (
      tenant_id text NOT NULL, source_id text NOT NULL, search_id uuid NOT NULL,
      session_id uuid NOT NULL, pilot text NOT NULL CHECK(length(pilot) BETWEEN 1 AND 64),
      variant text NOT NULL CHECK(length(variant) BETWEEN 1 AND 32),
      request_digest text NOT NULL CHECK(request_digest ~ '^[a-f0-9]{64}$'),
      registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL,
      reference_expires_at timestamptz NOT NULL,
      response_status integer CHECK(response_status BETWEEN 100 AND 599),
      result_count integer CHECK(result_count BETWEEN 0 AND 100),
      result_digest text CHECK(result_digest ~ '^[a-f0-9]{64}$'),
      receipt_at timestamptz,
      PRIMARY KEY(tenant_id,source_id,search_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE,
      CHECK(expires_at>registered_at AND expires_at<=registered_at+interval '30 days'),
      CHECK(reference_expires_at>registered_at AND reference_expires_at<=expires_at)
    )""")
    op.execute("""CREATE TABLE platform.measurement_event (
      tenant_id text NOT NULL, source_id text NOT NULL, event_id uuid NOT NULL,
      search_id uuid NOT NULL, session_id uuid NOT NULL,
      event_type text NOT NULL CHECK(event_type IN ('impression','click','cart_add','purchase')),
      item_id text NOT NULL CHECK(length(item_id) BETWEEN 1 AND 200),
      position integer NOT NULL CHECK(position BETWEEN 1 AND 100),
      generation_id uuid NOT NULL,
      compiled_semantic_digest text NOT NULL CHECK(compiled_semantic_digest ~ '^sha256:[a-f0-9]{64}$'),
      policy_digest text NOT NULL CHECK(policy_digest ~ '^sha256:[a-f0-9]{64}$'),
      occurred_at timestamptz NOT NULL, received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      reference_digest text NOT NULL CHECK(reference_digest ~ '^[a-f0-9]{64}$'),
      reference_issued_at timestamptz NOT NULL, reference_expires_at timestamptz NOT NULL,
      payload_digest text NOT NULL CHECK(payload_digest ~ '^[a-f0-9]{64}$'),
      business_key uuid,
      expires_at timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,event_id),
      FOREIGN KEY(tenant_id,source_id,search_id)
        REFERENCES platform.measurement_search ON DELETE CASCADE,
      CHECK((event_type='purchase')=(business_key IS NOT NULL)),
      CHECK(reference_expires_at>reference_issued_at),
      CHECK(occurred_at<=reference_expires_at AND reference_expires_at<=expires_at)
    )""")
    op.execute("""CREATE TABLE platform.measurement_duplicate (
      tenant_id text NOT NULL, source_id text NOT NULL,
      receipt_id uuid NOT NULL DEFAULT gen_random_uuid(), event_id uuid NOT NULL,
      received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL,
      PRIMARY KEY(tenant_id,source_id,receipt_id),
      FOREIGN KEY(tenant_id,source_id,event_id)
        REFERENCES platform.measurement_event ON DELETE CASCADE
    )""")
    op.execute("""CREATE TABLE platform.measurement_deleted_session (
      tenant_id text NOT NULL, source_id text NOT NULL, session_id uuid NOT NULL,
      deleted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '31 days',
      PRIMARY KEY(tenant_id,source_id,session_id),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
    )""")
    for table in (
        "measurement_search",
        "measurement_event",
        "measurement_duplicate",
        "measurement_deleted_session",
    ):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
        op.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON platform.{table} TO search_app")
        op.execute(f"""CREATE POLICY measurement_owner ON platform.{table}
          USING(tenant_id=current_setting('app.tenant_id',true)
            AND source_id=current_setting('app.source_id',true))
          WITH CHECK(tenant_id=current_setting('app.tenant_id',true)
            AND source_id=current_setting('app.source_id',true))""")
    op.execute("""CREATE INDEX measurement_search_time ON platform.measurement_search
      (tenant_id,source_id,registered_at,search_id)""")
    op.execute("""CREATE INDEX measurement_search_session ON platform.measurement_search
      (tenant_id,source_id,session_id,pilot)""")
    op.execute("""CREATE INDEX measurement_search_expiry ON platform.measurement_search
      (tenant_id,source_id,expires_at,search_id)""")
    op.execute("""CREATE UNIQUE INDEX measurement_purchase_business ON platform.measurement_event
      (tenant_id,source_id,business_key) WHERE business_key IS NOT NULL""")
    op.execute("""CREATE INDEX measurement_event_time ON platform.measurement_event
      (tenant_id,source_id,received_at,event_id)""")
    op.execute("""CREATE INDEX measurement_event_search ON platform.measurement_event
      (tenant_id,source_id,search_id)""")
    op.execute("""CREATE INDEX measurement_event_join ON platform.measurement_event
      (tenant_id,source_id,session_id,item_id,occurred_at,event_id)""")
    op.execute("""CREATE INDEX measurement_duplicate_time ON platform.measurement_duplicate
      (tenant_id,source_id,received_at,receipt_id)""")
    op.execute("""CREATE INDEX measurement_duplicate_event ON platform.measurement_duplicate
      (tenant_id,source_id,event_id)""")
    op.execute("""CREATE INDEX measurement_deleted_expiry ON platform.measurement_deleted_session
      (tenant_id,source_id,expires_at,session_id)""")
    op.execute(
        """ALTER TABLE platform.customer_api_key DROP CONSTRAINT customer_api_key_scopes_check"""
    )
    op.execute("""ALTER TABLE platform.customer_api_key ADD CONSTRAINT customer_api_key_scopes_check
      CHECK(cardinality(scopes) BETWEEN 1 AND 5 AND scopes <@
        ARRAY['search:read','catalog:read','catalog:write','events:read','events:write']::text[]
        AND array_position(scopes,NULL) IS NULL)""")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
      IF EXISTS(SELECT FROM platform.measurement_search)
        OR EXISTS(SELECT FROM platform.measurement_deleted_session)
        OR EXISTS(SELECT FROM platform.customer_api_key
          WHERE scopes && ARRAY['events:read','events:write']::text[]) THEN
        RAISE EXCEPTION 'Preserve measurement history, deletion fences, and event integration keys before downgrade';
      END IF;
    END $$""")
    op.execute(
        "ALTER TABLE platform.customer_api_key DROP CONSTRAINT customer_api_key_scopes_check"
    )
    op.execute("""ALTER TABLE platform.customer_api_key ADD CONSTRAINT customer_api_key_scopes_check
      CHECK(cardinality(scopes) BETWEEN 1 AND 3 AND scopes <@
        ARRAY['search:read','catalog:read','catalog:write']::text[]
        AND array_position(scopes,NULL) IS NULL)""")
    for table in (
        "measurement_duplicate",
        "measurement_event",
        "measurement_deleted_session",
        "measurement_search",
    ):
        op.execute(f"DROP TABLE platform.{table}")
