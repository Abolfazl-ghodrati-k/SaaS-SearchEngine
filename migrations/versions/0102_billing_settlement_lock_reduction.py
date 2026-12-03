"""Add lock-free settlement function for 0102 and repair 0098/0099 from 0101 lineage."""

from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Forward-repair databases stamped 0100/0101 under the pre-merge lineage (f469797)
    # without acquiring a table lock on platform.billed_search when the valid index exists.
    op.execute("""DO $$
      BEGIN
        IF NOT EXISTS (
          SELECT 1
          FROM pg_index ix
          JOIN pg_class c ON c.oid = ix.indexrelid
          JOIN pg_class t ON t.oid = ix.indrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE n.nspname = 'platform'
            AND t.relname = 'billed_search'
            AND c.relname = 'billed_search_pending_expiry'
            AND ix.indisvalid
            AND ix.indisready
        ) THEN
          CREATE INDEX billed_search_pending_expiry
            ON platform.billed_search (tenant_id, expires_at)
            WHERE state = 'pending';
        END IF;
      END $$""")
    op.execute("""CREATE OR REPLACE FUNCTION platform.customer_recover_locked_searches(t text, maximum integer)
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
    op.execute("""CREATE OR REPLACE FUNCTION platform.customer_recover_expired_searches(t text, maximum integer)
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

    # Preserve platform.customer_finish_search (0101 immediate-refund contract) and
    # provide platform.customer_settle_search with explicit outcomes for 0102 callers.
    op.execute("""CREATE FUNCTION platform.customer_settle_search(
      id uuid, ok boolean, body text, status integer, mime text, cursors jsonb
    ) RETURNS jsonb
      LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      DECLARE t text:=current_setting('app.tenant_id',true); r platform.billed_search; b bigint; c jsonb;
      BEGIN
        IF ok IS NULL THEN
          RAISE EXCEPTION 'Settlement outcome is required' USING ERRCODE='22004';
        END IF;
        -- Only refunds mutate or serialize against the wallet balance.
        IF NOT ok THEN
          PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
        END IF;
        SELECT * INTO r FROM platform.billed_search WHERE tenant_id=t AND operation_id=id
          AND principal_id=current_setting('app.principal_id',true)
          AND source_id=current_setting('app.source_id',true) FOR UPDATE;
        IF NOT FOUND THEN RETURN jsonb_build_object('outcome','not_found'); END IF;
        IF r.state<>'pending' THEN
          RETURN jsonb_build_object('outcome','unchanged','state',r.state);
        END IF;
        IF ok AND r.expires_at<=clock_timestamp() THEN
          RETURN jsonb_build_object('outcome','expired');
        END IF;
        IF ok THEN
          UPDATE platform.billed_search SET state='succeeded',response_body=body,
            response_status=status,response_type=mime WHERE tenant_id=t AND operation_id=id;
          FOR c IN SELECT * FROM jsonb_array_elements(cursors) LOOP
            INSERT INTO platform.billing_cursor(tenant_id,source_id,token_hash,quote)
              VALUES(t,r.source_id,c->>'hash',c->'quote') ON CONFLICT DO NOTHING;
          END LOOP;
          RETURN jsonb_build_object('outcome','succeeded');
        END IF;
        UPDATE platform.customer_wallet SET balance=balance+r.price WHERE tenant_id=t RETURNING balance INTO b;
        INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'search-refund:'||id,
          'search_refund',r.price,b,id,clock_timestamp());
        UPDATE platform.billed_search SET state='refunded' WHERE tenant_id=t AND operation_id=id;
        RETURN jsonb_build_object('outcome','refunded');
      END $$""")
    op.execute("""REVOKE ALL ON FUNCTION platform.customer_settle_search(uuid,boolean,text,integer,text,jsonb)
      FROM PUBLIC,search_app,search_worker""")
    op.execute("""GRANT EXECUTE ON FUNCTION platform.customer_settle_search(uuid,boolean,text,integer,text,jsonb)
      TO search_app""")


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION platform.customer_settle_search(uuid,boolean,text,integer,text,jsonb)"
    )
