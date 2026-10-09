"""Database-fenced tenant/global query rate and leased concurrency admission."""

from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE platform.search_budget_policy (
      singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
      global_rate integer NOT NULL DEFAULT 1000 CHECK(global_rate BETWEEN 1 AND 10000),
      tenant_rate integer NOT NULL DEFAULT 100 CHECK(tenant_rate BETWEEN 1 AND 1000),
      global_capacity integer NOT NULL DEFAULT 256 CHECK(global_capacity BETWEEN 1 AND 1024),
      tenant_capacity integer NOT NULL DEFAULT 16 CHECK(tenant_capacity BETWEEN 1 AND 128),
      tokens double precision NOT NULL DEFAULT 1000 CHECK(tokens>=0),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    op.execute("INSERT INTO platform.search_budget_policy(singleton) VALUES(true)")
    op.execute("""CREATE TABLE platform.search_tenant_budget (
      tenant_id text PRIMARY KEY REFERENCES platform.tenant ON DELETE CASCADE,
      tokens double precision NOT NULL CHECK(tokens>=0),updated_at timestamptz NOT NULL)""")
    op.execute("""CREATE TABLE platform.search_request_lease (
      token uuid PRIMARY KEY,tenant_id text NOT NULL,source_id text NOT NULL,
      principal_id text NOT NULL,credential_version bigint NOT NULL,
      expires_at timestamptz NOT NULL,
      FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE)""")
    op.execute(
        "CREATE INDEX search_request_lease_expiry ON platform.search_request_lease(expires_at)"
    )
    op.execute(
        "CREATE INDEX search_request_lease_tenant ON platform.search_request_lease(tenant_id)"
    )
    for table in ("search_budget_policy", "search_tenant_budget", "search_request_lease"):
        op.execute(f"ALTER TABLE platform.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE platform.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON platform.{table} FROM PUBLIC,search_app,search_worker")
    op.execute("""CREATE FUNCTION platform.acquire_search_budget() RETURNS uuid
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DECLARE t text:=current_setting('app.tenant_id',true);
        s text:=current_setting('app.source_id',true);p text:=current_setting('app.principal_id',true);
        v text:=current_setting('app.credential_version',true);
        policy platform.search_budget_policy; local_budget platform.search_tenant_budget;
        n timestamptz; g_tokens double precision; t_tokens double precision; result uuid;
      BEGIN
        IF NOT EXISTS(SELECT FROM platform.source_registration r
          WHERE r.tenant_id=t AND r.source_id=s AND r.active AND r.principal_id=p
          AND r.credential_version::text=v) THEN RETURN NULL; END IF;
        SELECT * INTO STRICT policy FROM platform.search_budget_policy WHERE singleton FOR UPDATE;
        n:=clock_timestamp();
        DELETE FROM platform.search_request_lease WHERE expires_at<=n;
        IF (SELECT count(*) FROM platform.search_request_lease)>=policy.global_capacity
          OR (SELECT count(*) FROM platform.search_request_lease WHERE tenant_id=t)>=policy.tenant_capacity
          THEN RETURN NULL; END IF;
        INSERT INTO platform.search_tenant_budget(tenant_id,tokens,updated_at)
          VALUES(t,policy.tenant_rate,n) ON CONFLICT DO NOTHING;
        SELECT * INTO STRICT local_budget FROM platform.search_tenant_budget WHERE tenant_id=t FOR UPDATE;
        g_tokens:=least(policy.global_rate,policy.tokens+
          greatest(0,extract(epoch FROM n-policy.updated_at))*policy.global_rate);
        t_tokens:=least(policy.tenant_rate,local_budget.tokens+
          greatest(0,extract(epoch FROM n-local_budget.updated_at))*policy.tenant_rate);
        IF g_tokens<1 OR t_tokens<1 THEN RETURN NULL; END IF;
        UPDATE platform.search_budget_policy SET tokens=g_tokens-1,updated_at=n WHERE singleton;
        UPDATE platform.search_tenant_budget SET tokens=t_tokens-1,updated_at=n WHERE tenant_id=t;
        result:=gen_random_uuid();
        INSERT INTO platform.search_request_lease VALUES(result,t,s,p,v::bigint,n+interval '300 seconds');
        RETURN result;
      END $$""")
    op.execute("""CREATE FUNCTION platform.release_search_budget(p_token uuid) RETURNS void
      LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,platform AS $$
      DELETE FROM platform.search_request_lease WHERE token=p_token
        AND tenant_id=current_setting('app.tenant_id',true)
        AND source_id=current_setting('app.source_id',true)
        AND principal_id=current_setting('app.principal_id',true)
        AND credential_version::text=current_setting('app.credential_version',true)
      $$""")
    for function in ("acquire_search_budget()", "release_search_budget(uuid)"):
        op.execute(f"REVOKE ALL ON FUNCTION platform.{function} FROM PUBLIC,search_worker")
        op.execute(f"GRANT EXECUTE ON FUNCTION platform.{function} TO search_app")


def downgrade() -> None:
    op.execute("""DO $$ BEGIN IF EXISTS(SELECT FROM platform.search_request_lease)
      OR EXISTS(SELECT FROM platform.search_budget_policy WHERE
        (global_rate,tenant_rate,global_capacity,tenant_capacity)!=(1000,100,256,16))
      THEN RAISE EXCEPTION 'Retain active search leases or operator admission policy'; END IF; END $$""")
    op.execute("DROP FUNCTION platform.release_search_budget(uuid)")
    op.execute("DROP FUNCTION platform.acquire_search_budget()")
    for table in ("search_request_lease", "search_tenant_budget", "search_budget_policy"):
        op.execute(f"DROP TABLE platform.{table}")
