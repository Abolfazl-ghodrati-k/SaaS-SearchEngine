CREATE VIEW platform.admin_jobs AS
 SELECT 'projection'::text AS kind,work_id::text AS job_id,tenant_id,item_id,state,attempts,
 created_at,next_attempt_at,completed_at,last_error_code,worker_id FROM platform.outbox
 UNION ALL SELECT 'indexing',generation_id::text||':'||item_id||':'||projection_revision,tenant_id,item_id,
 state,attempts,NULL::timestamptz,next_attempt_at,completed_at,last_error_code,worker_id FROM platform.index_work
 UNION ALL SELECT 'visibility',generation_id::text||':'||item_id||':'||projection_revision,tenant_id,item_id,
 state,attempts,NULL::timestamptz,next_attempt_at,completed_at,last_error_code,worker_id FROM platform.visibility_work;
REVOKE ALL ON platform.admin_jobs FROM PUBLIC,search_app,search_worker;
CREATE FUNCTION platform.admin_read(a uuid,h text,action text,p jsonb) RETURNS jsonb LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; lim integer:=least(100,greatest(1,coalesce((p->>'page_size')::int,50)));
 offst integer:=(greatest(1,coalesce((p->>'page')::int,1))-1)*lim;
BEGIN
 PERFORM platform.admin_require(a,h);
 IF action='me' THEN SELECT to_jsonb(u)-'password_hash' INTO result FROM platform.administrator u WHERE admin_id=a;
 ELSIF action='users' THEN
 SELECT jsonb_build_object('total',count(*),'items',coalesce(jsonb_agg(x.data) FILTER(WHERE x.rn>offst AND x.rn<=offst+lim),'[]')) INTO result
 FROM (SELECT jsonb_build_object('account_id',u.account_id,'tenant_id',u.tenant_id,'email',u.email,
 'display_name',u.display_name,'verified_at',u.verified_at,'created_at',u.created_at,'active',s.active,
 'balance_rial',w.balance) AS data,row_number() OVER(ORDER BY u.created_at DESC,u.account_id) rn
 FROM platform.customer_account u JOIN platform.customer_wallet w USING(tenant_id)
 JOIN platform.source_registration s USING(tenant_id,source_id)
 WHERE (coalesce(p->>'q','')='' OR u.email ILIKE '%'||(p->>'q')||'%' OR u.display_name ILIKE '%'||(p->>'q')||'%')
 AND (coalesce(p->>'tenant_id','')='' OR u.tenant_id=p->>'tenant_id')) x;
 ELSIF action='jobs' THEN
 SELECT jsonb_build_object('total',count(*),'items',coalesce(jsonb_agg(x.data) FILTER(WHERE x.rn>offst AND x.rn<=offst+lim),'[]')) INTO result
 FROM (SELECT to_jsonb(j)||jsonb_build_object('email',u.email,'display_name',u.display_name) data,
 row_number() OVER(ORDER BY j.next_attempt_at DESC,j.kind,j.job_id) rn
 FROM platform.admin_jobs j LEFT JOIN platform.customer_account u USING(tenant_id)
 WHERE (coalesce(p->>'status','')='' OR j.state=p->>'status')
 AND (coalesce(p->>'kind','')='' OR j.kind=p->>'kind')
 AND (coalesce(p->>'tenant_id','')='' OR j.tenant_id=p->>'tenant_id')
 AND (coalesce(p->>'q','')='' OR j.item_id ILIKE '%'||(p->>'q')||'%' OR u.email ILIKE '%'||(p->>'q')||'%')) x;
 ELSIF action='usage' THEN
 SELECT jsonb_build_object('total',count(*),'items',coalesce(jsonb_agg(x.data) FILTER(WHERE x.rn>offst AND x.rn<=offst+lim),'[]')) INTO result
 FROM (SELECT jsonb_build_object('operation_id',b.operation_id,'tenant_id',b.tenant_id,'email',u.email,
 'created_at',b.created_at,'state',b.state,'price_rial',b.price,'quote',b.quote) data,
 row_number() OVER(ORDER BY b.created_at DESC,b.operation_id) rn
 FROM platform.billed_search b JOIN platform.customer_account u USING(tenant_id)
 WHERE (coalesce(p->>'tenant_id','')='' OR b.tenant_id=p->>'tenant_id')
 AND (coalesce(p->>'status','')='' OR b.state=p->>'status')
 AND (coalesce(p->>'q','')='' OR u.email ILIKE '%'||(p->>'q')||'%')) x;
 ELSIF action='audit' THEN
 SELECT jsonb_build_object('items',coalesce(jsonb_agg(to_jsonb(x)),'[]')) INTO result FROM
 (SELECT z.audit_id,z.admin_id,z.action,z.target,z.details,z.created_at FROM platform.administrator_audit z ORDER BY z.created_at DESC LIMIT lim OFFSET offst) x;
 ELSIF action='summary' THEN
 SELECT jsonb_build_object('users',(SELECT count(*) FROM platform.customer_account),
 'wallet_rial',(SELECT coalesce(sum(balance),0) FROM platform.customer_wallet),
 'searches',(SELECT count(*) FROM platform.billed_search),
 'pending_jobs',(SELECT count(*) FROM platform.admin_jobs WHERE state IN ('pending','processing','retry_wait')),
 'failed_jobs',(SELECT count(*) FROM platform.admin_jobs WHERE state='quarantined')) INTO result;
 ELSE RAISE invalid_parameter_value; END IF;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION platform.admin_read(uuid,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_read(uuid,text,text,jsonb) TO search_app;
