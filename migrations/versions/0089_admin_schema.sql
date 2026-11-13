CREATE TABLE platform.administrator (
 admin_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text NOT NULL UNIQUE,
 display_name text NOT NULL, password_hash text NOT NULL, active boolean NOT NULL DEFAULT true,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE platform.administrator_session (
 token_hash text PRIMARY KEY, admin_id uuid NOT NULL REFERENCES platform.administrator,
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '8 hours',
 revoked boolean NOT NULL DEFAULT false);
CREATE TABLE platform.administrator_audit (
 audit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), admin_id uuid NOT NULL REFERENCES platform.administrator,
 action text NOT NULL, target text NOT NULL, details jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE platform.administrator_adjustment (
 operation_id uuid PRIMARY KEY, tenant_id text NOT NULL REFERENCES platform.customer_wallet,
 admin_id uuid NOT NULL REFERENCES platform.administrator, amount bigint NOT NULL,
 reason text NOT NULL, balance_after bigint NOT NULL);
ALTER TABLE platform.wallet_transaction DROP CONSTRAINT wallet_transaction_kind_check;
ALTER TABLE platform.wallet_transaction ADD CONSTRAINT wallet_transaction_kind_check
 CHECK(kind IN ('topup','search','search_refund','payment_refund','admin_adjustment'));
REVOKE ALL ON platform.administrator,platform.administrator_session,
 platform.administrator_audit,platform.administrator_adjustment FROM PUBLIC,search_app,search_worker;
