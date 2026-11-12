-- Every entry point is explicitly granted below. Helpers remain private.
CREATE FUNCTION platform.customer_record(t text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT to_jsonb(a) || jsonb_build_object('credential_version',s.credential_version)
 FROM platform.customer_account a JOIN platform.source_registration s USING(tenant_id,source_id)
 WHERE a.tenant_id=t AND s.active AND a.principal_id=s.principal_id
$$;

CREATE FUNCTION platform.customer_signup(e text,n text,h text,t text,a uuid,p text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 -- Serialize email allocation without granting public tenant creation privileges.
 PERFORM pg_advisory_xact_lock(hashtextextended('signup:'||e,0));
 IF EXISTS(SELECT FROM platform.customer_account WHERE email=e) THEN RETURN NULL; END IF;
 INSERT INTO platform.tenant(tenant_id,placement_bucket) VALUES(t,0);
 INSERT INTO platform.source_registration(tenant_id,source_id,principal_id) VALUES(t,'primary',p);
 INSERT INTO platform.ownership_scope(tenant_id,source_id,scope_id) VALUES(t,'primary','items');
 INSERT INTO platform.customer_account(tenant_id,account_id,source_id,principal_id,email,display_name,password_hash)
 VALUES(t,a,'primary',p,e,n,h);
 INSERT INTO platform.customer_wallet(tenant_id) VALUES(t);
 RETURN platform.customer_record(t)-'password_hash';
END $$;

CREATE FUNCTION platform.customer_by_email(e text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT platform.customer_record(tenant_id) FROM platform.customer_account WHERE email=e
$$;

CREATE FUNCTION platform.customer_rate(k text,lim integer) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE w bigint:=floor(extract(epoch FROM clock_timestamp())/900); n integer;
BEGIN
 DELETE FROM platform.auth_rate_window WHERE window_id<w-4;
 INSERT INTO platform.auth_rate_window VALUES(k,w,1) ON CONFLICT(key,window_id)
 DO UPDATE SET attempts=platform.auth_rate_window.attempts+1 RETURNING attempts INTO n;
 RETURN n<=lim;
END $$;

CREATE FUNCTION platform.customer_challenge(e text,p text,h text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a platform.customer_account;
BEGIN
 SELECT * INTO a FROM platform.customer_account WHERE email=e FOR UPDATE;
 IF NOT FOUND OR (p='verify' AND a.verified_at IS NOT NULL) THEN RETURN false; END IF;
 UPDATE platform.account_challenge SET used=true WHERE tenant_id=a.tenant_id AND purpose=p;
 INSERT INTO platform.account_challenge VALUES(h,a.tenant_id,p,
   clock_timestamp()+CASE WHEN p='verify' THEN interval '24 hours' ELSE interval '30 minutes' END,false);
 RETURN true;
END $$;

CREATE FUNCTION platform.customer_redeem(h text,p text,new_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE c platform.account_challenge; t text;
BEGIN
 -- Account first, then challenge, consistently with issuance and password changes.
 SELECT tenant_id INTO t FROM platform.account_challenge WHERE token_hash=h AND purpose=p;
 IF NOT FOUND THEN RETURN NULL; END IF;
 PERFORM 1 FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO c FROM platform.account_challenge WHERE token_hash=h AND purpose=p FOR UPDATE;
 IF c.used OR c.expires_at<=clock_timestamp() THEN RETURN NULL; END IF;
 UPDATE platform.account_challenge SET used=true WHERE token_hash=h;
 IF p='verify' THEN
   UPDATE platform.customer_account SET verified_at=coalesce(verified_at,clock_timestamp()) WHERE tenant_id=t;
 ELSIF p='reset' AND new_hash IS NOT NULL THEN
   UPDATE platform.customer_account SET password_hash=new_hash WHERE tenant_id=t;
   UPDATE platform.account_session SET revoked=true WHERE tenant_id=t;
   UPDATE platform.account_challenge SET used=true WHERE tenant_id=t AND purpose='reset';
   UPDATE platform.source_registration SET credential_version=credential_version+1
     WHERE tenant_id=t AND source_id='primary';
 ELSE RETURN NULL;
 END IF;
 RETURN platform.customer_record(t)-'password_hash';
END $$;

CREATE FUNCTION platform.customer_login(t text,observed_hash text,h text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a platform.customer_account; r jsonb;
BEGIN
 SELECT * INTO a FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 r:=platform.customer_record(t);
 IF r IS NULL OR a.password_hash<>observed_hash OR a.verified_at IS NULL THEN RETURN NULL; END IF;
 INSERT INTO platform.account_session VALUES(h,t,gen_random_uuid(),
   (r->>'credential_version')::bigint,clock_timestamp()+interval '30 days',false,clock_timestamp());
 RETURN r-'password_hash';
END $$;

CREATE FUNCTION platform.customer_refresh(old_hash text,new_hash text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s platform.account_session; t text; r jsonb;
BEGIN
 SELECT tenant_id INTO t FROM platform.account_session WHERE token_hash=old_hash;
 IF NOT FOUND THEN RETURN NULL; END IF;
 PERFORM 1 FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO s FROM platform.account_session WHERE token_hash=old_hash FOR UPDATE;
 r:=platform.customer_record(t);
 IF s.revoked THEN
   -- Reuse of a rotated/revoked credential invalidates all account credentials.
   UPDATE platform.account_session SET revoked=true WHERE tenant_id=t;
   UPDATE platform.source_registration SET credential_version=credential_version+1
     WHERE tenant_id=t AND source_id='primary';
   RETURN NULL;
 END IF;
 IF r IS NULL OR s.expires_at<=clock_timestamp()
   OR s.credential_version<>(r->>'credential_version')::bigint THEN RETURN NULL; END IF;
 UPDATE platform.account_session SET revoked=true WHERE token_hash=old_hash;
 INSERT INTO platform.account_session VALUES(new_hash,t,s.family_id,s.credential_version,
   s.expires_at,false,clock_timestamp());
 RETURN r-'password_hash';
END $$;

CREATE FUNCTION platform.customer_credentials(new_password text,observed_hash text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=current_setting('app.tenant_id',true); a platform.customer_account;
BEGIN
 SELECT * INTO a FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 IF NOT FOUND OR a.principal_id IS DISTINCT FROM current_setting('app.principal_id',true)
   OR NOT platform.authenticate_source_context(t,a.source_id,a.principal_id,
      current_setting('app.credential_version',true)::bigint) THEN RETURN false; END IF;
 IF new_password IS NOT NULL THEN
   IF a.password_hash<>observed_hash THEN RETURN false; END IF;
   UPDATE platform.customer_account SET password_hash=new_password WHERE tenant_id=t;
   UPDATE platform.account_challenge SET used=true WHERE tenant_id=t AND purpose='reset';
 END IF;
 UPDATE platform.account_session SET revoked=true WHERE tenant_id=t;
 UPDATE platform.source_registration SET credential_version=credential_version+1
   WHERE tenant_id=t AND source_id=a.source_id;
 RETURN true;
END $$;

-- Financial mutation entry points revalidate the owner, in addition to API authorization.
CREATE FUNCTION platform.customer_owner() RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=current_setting('app.tenant_id',true); a platform.customer_account;
BEGIN
 SELECT * INTO a FROM platform.customer_account WHERE tenant_id=t;
 IF NOT FOUND OR a.verified_at IS NULL
   OR a.principal_id IS DISTINCT FROM current_setting('app.principal_id',true)
   OR a.source_id IS DISTINCT FROM current_setting('app.source_id',true)
   OR NOT platform.authenticate_source_context(t,a.source_id,a.principal_id,
     current_setting('app.credential_version',true)::bigint) THEN
   RAISE EXCEPTION 'Customer owner required' USING ERRCODE='42501'; END IF;
 RETURN t;
END $$;

CREATE FUNCTION platform.customer_payment(k text,amt bigint,agreement text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); r platform.payment_intent;
BEGIN
 IF NOT EXISTS(SELECT FROM platform.agreement_acceptance WHERE tenant_id=t AND version=agreement)
   THEN RETURN jsonb_build_object('error','AGREEMENT_REQUIRED'); END IF;
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO r FROM platform.payment_intent WHERE tenant_id=t AND idempotency_key=k;
 IF FOUND THEN
   IF r.amount<>amt THEN RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
 ELSE
   INSERT INTO platform.payment_intent(tenant_id,payment_id,idempotency_key,amount)
     VALUES(t,gen_random_uuid(),k,amt) RETURNING * INTO r;
 END IF;
 RETURN to_jsonb(r);
END $$;

CREATE FUNCTION platform.customer_confirm_payment(id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); r platform.payment_intent;
 b bigint; receipt uuid; doc jsonb;
BEGIN
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO r FROM platform.payment_intent WHERE tenant_id=t AND payment_id=id FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 IF r.status='pending' THEN
   UPDATE platform.customer_wallet SET balance=balance+r.amount WHERE tenant_id=t RETURNING balance INTO b;
   UPDATE platform.payment_intent SET status='paid',paid_at=clock_timestamp()
     WHERE tenant_id=t AND payment_id=id RETURNING * INTO r;
   INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'topup:'||id,
     'topup',r.amount,b,id,clock_timestamp());
   receipt:=gen_random_uuid();
   doc:=jsonb_build_object('receipt_id',receipt,'payment_id',id,'amount_rial',r.amount,
     'currency','IRR','status','paid','provider','mock','is_mock',true,
     'tax_invoice',false,'tax_rial',0,'fee_rial',0,'issued_at',clock_timestamp());
   INSERT INTO platform.financial_receipt VALUES(t,receipt,id,'topup',doc,clock_timestamp());
 END IF;
 SELECT document INTO doc FROM platform.financial_receipt
   WHERE tenant_id=t AND reference_id=id AND kind='topup';
 RETURN jsonb_build_object('payment',to_jsonb(r),'receipt',doc);
END $$;

CREATE FUNCTION platform.customer_refund_payment(id uuid,k text,amt bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); r platform.payment_intent;
 tx platform.wallet_transaction; b bigint; doc jsonb; rid uuid:=gen_random_uuid();
BEGIN
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO tx FROM platform.wallet_transaction WHERE tenant_id=t AND operation_key='refund:'||k;
 IF FOUND THEN
   IF tx.reference_id<>id OR tx.amount<>-amt THEN RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
   SELECT document INTO doc FROM platform.financial_receipt WHERE tenant_id=t
     AND reference_id=tx.transaction_id AND kind='payment_refund';
   RETURN doc;
 END IF;
 SELECT * INTO r FROM platform.payment_intent WHERE tenant_id=t AND payment_id=id FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 IF amt<=0 OR r.status='pending' OR r.refunded_amount+amt>r.amount
   THEN RETURN jsonb_build_object('error','INVALID_REFUND'); END IF;
 UPDATE platform.customer_wallet SET balance=balance-amt WHERE tenant_id=t AND balance>=amt RETURNING balance INTO b;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','INSUFFICIENT_FUNDS'); END IF;
 UPDATE platform.payment_intent SET refunded_amount=refunded_amount+amt,
   status=CASE WHEN refunded_amount+amt=amount THEN 'refunded' ELSE 'paid' END
   WHERE tenant_id=t AND payment_id=id;
 INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'refund:'||k,
   'payment_refund',-amt,b,id,clock_timestamp()) RETURNING * INTO tx;
 doc:=jsonb_build_object('receipt_id',rid,'payment_id',id,'amount_rial',amt,
   'currency','IRR','status','refunded','provider','mock','is_mock',true,
   'tax_invoice',false,'issued_at',clock_timestamp());
 INSERT INTO platform.financial_receipt VALUES(t,rid,tx.transaction_id,'payment_refund',doc,clock_timestamp());
 RETURN doc;
END $$;

-- A durable reservation is a debit. Success retains it; failure records an equal credit.
CREATE FUNCTION platform.customer_recover_searches(t text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r platform.billed_search; b bigint;
BEGIN
 -- Caller always holds this wallet's lock. It serializes recovery and finalization.
 FOR r IN SELECT * FROM platform.billed_search WHERE tenant_id=t AND state='pending'
   AND expires_at<=clock_timestamp() ORDER BY operation_id FOR UPDATE LOOP
   UPDATE platform.customer_wallet SET balance=balance+r.price WHERE tenant_id=t RETURNING balance INTO b;
   INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'search-refund:'||r.operation_id,
     'search_refund',r.price,b,r.operation_id,clock_timestamp());
   UPDATE platform.billed_search SET state='refunded' WHERE tenant_id=t AND operation_id=r.operation_id;
 END LOOP;
END $$;

CREATE FUNCTION platform.customer_reserve_search(k text,h text,q jsonb,agreement text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); r platform.billed_search;
 b bigint; price bigint:=(q->>'total_rial')::bigint;
BEGIN
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 PERFORM platform.customer_recover_searches(t);
 SELECT * INTO r FROM platform.billed_search WHERE tenant_id=t
   AND source_id=current_setting('app.source_id',true) AND idempotency_key=k;
 IF FOUND THEN
   IF r.request_hash<>h THEN RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
   IF r.state='pending' THEN RETURN jsonb_build_object('error','REQUEST_IN_PROGRESS'); END IF;
   IF r.state='refunded' THEN RETURN jsonb_build_object('error','REQUEST_REFUNDED'); END IF;
   RETURN to_jsonb(r);
 END IF;
 IF NOT EXISTS(SELECT FROM platform.agreement_acceptance WHERE tenant_id=t AND version=agreement)
   THEN RETURN jsonb_build_object('error','AGREEMENT_REQUIRED'); END IF;
 UPDATE platform.customer_wallet SET balance=balance-price WHERE tenant_id=t AND balance>=price RETURNING balance INTO b;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','INSUFFICIENT_FUNDS'); END IF;
 INSERT INTO platform.billed_search(tenant_id,operation_id,source_id,principal_id,
   idempotency_key,request_hash,price,quote,state) VALUES(t,gen_random_uuid(),
   current_setting('app.source_id',true),current_setting('app.principal_id',true),k,h,price,q,'pending')
   RETURNING * INTO r;
 INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'search:'||r.operation_id,
   'search',-price,b,r.operation_id,clock_timestamp());
 RETURN to_jsonb(r);
END $$;

CREATE FUNCTION platform.customer_finish_search(id uuid,ok boolean,body text,status integer,mime text,cursors jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=current_setting('app.tenant_id',true); r platform.billed_search; b bigint; c jsonb;
BEGIN
 -- Settlement is allowed after credential revocation, only for this principal's reservation.
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 SELECT * INTO r FROM platform.billed_search WHERE tenant_id=t AND operation_id=id
   AND principal_id=current_setting('app.principal_id',true)
   AND source_id=current_setting('app.source_id',true) FOR UPDATE;
 IF NOT FOUND OR r.state<>'pending' THEN RETURN false; END IF;
 IF ok AND r.expires_at<=clock_timestamp() THEN ok:=false; END IF;
 IF ok THEN
   UPDATE platform.billed_search SET state='succeeded',response_body=body,
     response_status=status,response_type=mime WHERE tenant_id=t AND operation_id=id;
   FOR c IN SELECT * FROM jsonb_array_elements(cursors) LOOP
     INSERT INTO platform.billing_cursor(tenant_id,source_id,token_hash,quote)
       VALUES(t,r.source_id,c->>'hash',c->'quote') ON CONFLICT DO NOTHING;
   END LOOP;
 ELSE
   UPDATE platform.customer_wallet SET balance=balance+r.price WHERE tenant_id=t RETURNING balance INTO b;
   INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'search-refund:'||id,
     'search_refund',r.price,b,id,clock_timestamp());
   UPDATE platform.billed_search SET state='refunded' WHERE tenant_id=t AND operation_id=id;
 END IF;
 RETURN ok;
END $$;

CREATE FUNCTION platform.customer_wallet_balance() RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); b bigint;
BEGIN
 PERFORM 1 FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 PERFORM platform.customer_recover_searches(t);
 SELECT balance INTO b FROM platform.customer_wallet WHERE tenant_id=t;
 RETURN b;
END $$;

CREATE FUNCTION platform.customer_billed_tenant() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT EXISTS(SELECT FROM platform.customer_account
   WHERE tenant_id=current_setting('app.tenant_id',true))
$$;

DO $$ DECLARE f record; BEGIN FOR f IN
 SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n
 ON n.oid=p.pronamespace WHERE n.nspname='platform' AND p.proname LIKE 'customer\_%'
 LOOP EXECUTE 'REVOKE ALL ON FUNCTION '||f.signature||' FROM PUBLIC,search_app,search_worker'; END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION platform.customer_signup(text,text,text,text,uuid,text),
 platform.customer_by_email(text),platform.customer_rate(text,integer),
 platform.customer_challenge(text,text,text),platform.customer_redeem(text,text,text),
 platform.customer_login(text,text,text),platform.customer_refresh(text,text),
 platform.customer_credentials(text,text),platform.customer_payment(text,bigint,text),
 platform.customer_confirm_payment(uuid),platform.customer_refund_payment(uuid,text,bigint),
 platform.customer_reserve_search(text,text,jsonb,text),
 platform.customer_finish_search(uuid,boolean,text,integer,text,jsonb),
 platform.customer_wallet_balance(),platform.customer_billed_tenant() TO search_app;
