"""Refund expired search reservations through the reconciliation worker."""

from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE FUNCTION platform.customer_recover_locked_searches(t text, maximum integer)
      RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      DECLARE r platform.billed_search; b bigint; recovered integer:=0;
              cutoff timestamptz:=clock_timestamp();
      BEGIN
        -- Both entry points hold the wallet lock before inspecting search rows.
        FOR r IN SELECT * FROM platform.billed_search WHERE tenant_id=t AND state='pending'
          AND expires_at<=cutoff ORDER BY operation_id LIMIT maximum FOR UPDATE LOOP
          UPDATE platform.customer_wallet SET balance=balance+r.price
            WHERE tenant_id=t RETURNING balance INTO b;
          INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),
            'search-refund:'||r.operation_id,'search_refund',r.price,b,r.operation_id,clock_timestamp());
          UPDATE platform.billed_search SET state='refunded'
            WHERE tenant_id=t AND operation_id=r.operation_id;
          recovered:=recovered+1;
        END LOOP;
        RETURN recovered;
      END $$""")
    op.execute("""REVOKE ALL ON FUNCTION platform.customer_recover_locked_searches(text,integer)
      FROM PUBLIC,search_app,search_worker""")
    op.execute("""CREATE OR REPLACE FUNCTION platform.customer_recover_searches(t text)
      RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      BEGIN
        PERFORM platform.customer_recover_locked_searches(t,NULL);
      END $$""")
    op.execute("""CREATE FUNCTION platform.customer_recover_expired_searches(t text, maximum integer)
      RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      BEGIN
        IF t IS NULL OR t IS DISTINCT FROM current_setting('app.tenant_id',true) THEN
          RAISE EXCEPTION 'Billing recovery must be scoped to its tenant' USING ERRCODE='42501';
        END IF;
        IF maximum IS NULL OR maximum NOT BETWEEN 1 AND 100 THEN
          RAISE EXCEPTION 'Billing recovery batch must be 1..100' USING ERRCODE='22023';
        END IF;
        IF NOT EXISTS (SELECT FROM platform.billed_search
          WHERE tenant_id=t AND state='pending' AND expires_at<=statement_timestamp()) THEN
          RETURN 0;
        END IF;
        PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN RETURN 0; END IF;
        RETURN platform.customer_recover_locked_searches(t,maximum);
      END $$""")
    op.execute("""REVOKE ALL ON FUNCTION platform.customer_recover_expired_searches(text,integer)
      FROM PUBLIC,search_app,search_worker""")
    op.execute("""GRANT EXECUTE ON FUNCTION platform.customer_recover_expired_searches(text,integer)
      TO search_worker""")


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.customer_recover_expired_searches(text,integer)")
    op.execute("""CREATE OR REPLACE FUNCTION platform.customer_recover_searches(t text)
      RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      DECLARE r platform.billed_search; b bigint;
      BEGIN
        -- Caller always holds this wallet's lock. It serializes recovery and finalization.
        FOR r IN SELECT * FROM platform.billed_search WHERE tenant_id=t AND state='pending'
          AND expires_at<=clock_timestamp() ORDER BY operation_id FOR UPDATE LOOP
          UPDATE platform.customer_wallet SET balance=balance+r.price
            WHERE tenant_id=t RETURNING balance INTO b;
          INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),
            'search-refund:'||r.operation_id,'search_refund',r.price,b,r.operation_id,clock_timestamp());
          UPDATE platform.billed_search SET state='refunded'
            WHERE tenant_id=t AND operation_id=r.operation_id;
        END LOOP;
      END $$""")
    op.execute("DROP FUNCTION platform.customer_recover_locked_searches(text,integer)")
