"""Self-service accounts, prepaid IRR wallets and immutable financial evidence."""

from pathlib import Path

from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


TABLES = (
    "customer_account",
    "account_session",
    "account_challenge",
    "agreement_acceptance",
    "customer_wallet",
    "payment_intent",
    "wallet_transaction",
    "financial_receipt",
    "billed_search",
    "billing_cursor",
)


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.customer_account (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant ON DELETE CASCADE,
      account_id uuid NOT NULL UNIQUE, source_id text NOT NULL, principal_id text NOT NULL,
      email text NOT NULL UNIQUE CHECK(length(email) BETWEEN 3 AND 254 AND email=lower(email)),
      display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 128),
      password_hash text NOT NULL, verified_at timestamptz,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    op.execute("""CREATE TABLE platform.account_session (
      token_hash text PRIMARY KEY, tenant_id text NOT NULL REFERENCES platform.customer_account
        ON DELETE CASCADE, family_id uuid NOT NULL, credential_version bigint NOT NULL,
      expires_at timestamptz NOT NULL, revoked boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("CREATE INDEX account_session_tenant ON platform.account_session(tenant_id)")
    op.execute("""CREATE TABLE platform.account_challenge (
      token_hash text PRIMARY KEY, tenant_id text NOT NULL REFERENCES platform.customer_account
        ON DELETE CASCADE, purpose text NOT NULL CHECK(purpose IN ('verify','reset')),
      expires_at timestamptz NOT NULL, used boolean NOT NULL DEFAULT false)""")
    op.execute("CREATE INDEX account_challenge_tenant ON platform.account_challenge(tenant_id)")
    op.execute("""CREATE TABLE platform.auth_rate_window (
      key text NOT NULL, window_id bigint NOT NULL, attempts integer NOT NULL,
      PRIMARY KEY(key,window_id))""")
    op.execute("REVOKE ALL ON platform.auth_rate_window FROM PUBLIC,search_app,search_worker")
    op.execute("""CREATE TABLE platform.agreement_acceptance (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      contract_id uuid NOT NULL, version text NOT NULL, digest text NOT NULL,
      agreement_text text NOT NULL, legal_name text NOT NULL CHECK(length(legal_name) BETWEEN 1 AND 256),
      principal_id text NOT NULL, request_id text NOT NULL, remote_address text,
      accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,contract_id), UNIQUE(tenant_id,version))""")
    op.execute("""CREATE TABLE platform.customer_wallet (
      tenant_id text PRIMARY KEY REFERENCES platform.customer_account ON DELETE CASCADE,
      currency text NOT NULL DEFAULT 'IRR' CHECK(currency='IRR'),
      balance bigint NOT NULL DEFAULT 0 CHECK(balance>=0))""")
    op.execute("""CREATE TABLE platform.payment_intent (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      payment_id uuid NOT NULL, idempotency_key text NOT NULL,
      amount bigint NOT NULL CHECK(amount BETWEEN 1000 AND 1000000000),
      status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','refunded')),
      refunded_amount bigint NOT NULL DEFAULT 0 CHECK(refunded_amount BETWEEN 0 AND amount),
      provider text NOT NULL DEFAULT 'mock' CHECK(provider='mock'),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(), paid_at timestamptz,
      PRIMARY KEY(tenant_id,payment_id), UNIQUE(tenant_id,idempotency_key))""")
    op.execute("""CREATE TABLE platform.wallet_transaction (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      transaction_id uuid NOT NULL, operation_key text NOT NULL,
      kind text NOT NULL CHECK(kind IN ('topup','search','search_refund','payment_refund')),
      amount bigint NOT NULL CHECK(amount<>0), balance_after bigint NOT NULL CHECK(balance_after>=0),
      reference_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,transaction_id), UNIQUE(tenant_id,operation_key))""")
    op.execute("""CREATE TABLE platform.financial_receipt (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      receipt_id uuid NOT NULL, reference_id uuid NOT NULL, kind text NOT NULL,
      document jsonb NOT NULL, issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,receipt_id), UNIQUE(tenant_id,reference_id,kind))""")
    op.execute("""CREATE TABLE platform.billed_search (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      operation_id uuid NOT NULL, source_id text NOT NULL, principal_id text NOT NULL,
      idempotency_key text NOT NULL, request_hash text NOT NULL, price bigint NOT NULL CHECK(price>0),
      quote jsonb NOT NULL, state text NOT NULL CHECK(state IN ('pending','succeeded','refunded')),
      response_body text, response_status integer, response_type text,
      expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '120 seconds',
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(tenant_id,operation_id), UNIQUE(tenant_id,source_id,idempotency_key))""")
    op.execute("""CREATE TABLE platform.billing_cursor (
      tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
      source_id text NOT NULL, token_hash text NOT NULL, quote jsonb NOT NULL,
      expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '2 hours',
      PRIMARY KEY(tenant_id,source_id,token_hash))""")
    for table in TABLES:
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
        policy = (
            "tenant_id=current_setting('app.tenant_id',true) "
            "AND principal_id=current_setting('app.principal_id',true)"
            if table == "customer_account"
            else "tenant_id=current_setting('app.tenant_id',true) AND EXISTS(SELECT FROM "
            "platform.customer_account a WHERE a.tenant_id=" + table + ".tenant_id "
            "AND a.principal_id=current_setting('app.principal_id',true))"
        )
        op.execute(f"CREATE POLICY customer_owner ON platform.{table} USING({policy})")
    op.execute("""GRANT SELECT(tenant_id,account_id,source_id,principal_id,email,display_name,
      verified_at,created_at) ON platform.customer_account TO search_app""")
    for table in TABLES[3:]:
        op.execute(f"GRANT SELECT ON platform.{table} TO search_app")
    op.execute("GRANT INSERT ON platform.agreement_acceptance TO search_app")
    op.execute(Path(__file__).with_suffix(".sql").read_text())


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.customer_account)
      THEN RAISE EXCEPTION 'Preserve customer accounts and financial history before downgrade';
      END IF; END $$""")
    # Functions are confined to this migration's customer_* namespace.
    op.execute("""DO $$ DECLARE f record; BEGIN FOR f IN
      SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n
        ON n.oid=p.pronamespace WHERE n.nspname='platform' AND p.proname LIKE 'customer\\_%'
      LOOP EXECUTE 'DROP FUNCTION ' || f.signature; END LOOP; END $$""")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE platform.{table}")
    op.execute("DROP TABLE platform.auth_rate_window")
