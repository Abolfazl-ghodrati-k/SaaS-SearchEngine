CREATE FUNCTION platform.admin_write(a uuid,h text,action text,p jsonb) RETURNS jsonb LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r jsonb; t text:=p->>'tenant_id'; old platform.administrator_adjustment;
 b bigint; delta bigint:=(p->>'amount_rial')::bigint; op uuid:=(p->>'operation_id')::uuid;
BEGIN
 PERFORM platform.admin_require(a,h);
 IF action='logout' THEN
 UPDATE platform.administrator_session SET revoked=true WHERE admin_id=a AND token_hash=h; RETURN '{}'::jsonb;
 ELSIF action='create_user' THEN
 r:=platform.customer_signup(p->>'email',p->>'display_name',p->>'password_hash',p->>'new_tenant',
 (p->>'account_id')::uuid,p->>'principal_id');
 IF r IS NULL THEN RETURN jsonb_build_object('error','ACCOUNT_EXISTS'); END IF;
 t:=r->>'tenant_id';
 UPDATE platform.customer_account SET verified_at=clock_timestamp() WHERE tenant_id=t;
 ELSIF action='edit_user' THEN
 PERFORM 1 FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 UPDATE platform.customer_account SET display_name=p->>'display_name',email=p->>'email' WHERE tenant_id=t;
 UPDATE platform.source_registration SET active=(p->>'active')::boolean,
 credential_version=credential_version+CASE WHEN active<>(p->>'active')::boolean THEN 1 ELSE 0 END WHERE tenant_id=t;
 IF NOT (p->>'active')::boolean THEN UPDATE platform.account_session SET revoked=true WHERE tenant_id=t; END IF;
 r:=jsonb_build_object('status','updated');
 ELSIF action='adjust_wallet' THEN
 PERFORM pg_advisory_xact_lock(hashtextextended('admin-adjust:'||op::text,0));
 SELECT * INTO old FROM platform.administrator_adjustment WHERE operation_id=op;
 IF FOUND THEN
 IF old.tenant_id<>t OR old.amount<>delta OR old.reason<>p->>'reason' OR old.admin_id<>a
 THEN RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
 RETURN jsonb_build_object('balance_rial',old.balance_after,'replayed',true);
 END IF;
 SELECT balance INTO b FROM platform.customer_wallet WHERE tenant_id=t FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 IF b+delta<0 THEN RETURN jsonb_build_object('error','INSUFFICIENT_FUNDS'); END IF;
 b:=b+delta;
 UPDATE platform.customer_wallet SET balance=b WHERE tenant_id=t;
 INSERT INTO platform.administrator_adjustment VALUES(op,t,a,delta,p->>'reason',b);
 INSERT INTO platform.wallet_transaction VALUES(t,gen_random_uuid(),'admin:'||op,'admin_adjustment',delta,b,op,clock_timestamp());
 r:=jsonb_build_object('balance_rial',b,'replayed',false);
 ELSE RAISE invalid_parameter_value; END IF;
 INSERT INTO platform.administrator_audit(admin_id,action,target,details)
 VALUES(a,action,t,p-'password_hash'-'principal_id');
 RETURN r;
END $$;
REVOKE ALL ON FUNCTION platform.admin_write(uuid,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_write(uuid,text,text,jsonb) TO search_app;
