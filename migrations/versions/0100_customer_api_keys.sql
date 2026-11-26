CREATE TABLE platform.customer_api_key (
 key_id uuid PRIMARY KEY,
 tenant_id text NOT NULL REFERENCES platform.customer_account ON DELETE CASCADE,
 source_id text NOT NULL, principal_id text NOT NULL,
 name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
 prefix text NOT NULL CHECK(length(prefix)=12),
 secret_hash text NOT NULL UNIQUE CHECK(secret_hash ~ '^[a-f0-9]{64}$'),
 scopes text[] NOT NULL CHECK(cardinality(scopes) BETWEEN 1 AND 3 AND
   scopes <@ ARRAY['search:read','catalog:read','catalog:write']::text[] AND
   array_position(scopes,NULL) IS NULL),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL, revoked_at timestamptz,
 CHECK(expires_at>created_at),
 FOREIGN KEY(tenant_id,source_id) REFERENCES platform.source_registration ON DELETE CASCADE
);
CREATE INDEX customer_api_key_tenant ON platform.customer_api_key(tenant_id,created_at DESC,key_id DESC);
ALTER TABLE platform.customer_api_key ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform.customer_api_key FORCE ROW LEVEL SECURITY;
REVOKE ALL ON platform.customer_api_key FROM PUBLIC,search_app,search_worker;
CREATE POLICY customer_key_owner ON platform.customer_api_key USING(
 tenant_id=current_setting('app.tenant_id',true) AND
 principal_id=current_setting('app.principal_id',true) AND
 source_id=current_setting('app.source_id',true));
GRANT SELECT(key_id,tenant_id,name,prefix,scopes,created_at,expires_at,revoked_at)
 ON platform.customer_api_key TO search_app;

CREATE FUNCTION platform.api_key_create(id uuid,n text,p text,h text,s text[],days integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); a platform.customer_account;
 r platform.customer_api_key;
BEGIN
 SELECT * INTO a FROM platform.customer_account WHERE tenant_id=t FOR UPDATE;
 IF days NOT BETWEEN 1 AND 365 THEN RAISE EXCEPTION 'Invalid key lifetime'; END IF;
 IF (SELECT count(*) FROM platform.customer_api_key WHERE tenant_id=t
     AND revoked_at IS NULL AND expires_at>clock_timestamp())>=20 THEN RETURN NULL; END IF;
 INSERT INTO platform.customer_api_key(key_id,tenant_id,source_id,principal_id,
   name,prefix,secret_hash,scopes,expires_at)
 VALUES(id,t,a.source_id,a.principal_id,n,p,h,s,clock_timestamp()+days*interval '1 day')
 RETURNING * INTO r;
 RETURN to_jsonb(r)-'secret_hash'-'tenant_id'-'source_id'-'principal_id'-'credential_version';
END $$;

CREATE FUNCTION platform.api_key_revoke(id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t text:=platform.customer_owner(); r platform.customer_api_key;
BEGIN
 UPDATE platform.customer_api_key SET revoked_at=coalesce(revoked_at,clock_timestamp())
 WHERE tenant_id=t AND key_id=id RETURNING * INTO r;
 IF NOT FOUND THEN RETURN NULL; END IF;
 RETURN to_jsonb(r)-'secret_hash'-'tenant_id'-'source_id'-'principal_id'-'credential_version';
END $$;

CREATE FUNCTION platform.api_key_authenticate(id uuid,h text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('tenant_id',k.tenant_id,'source_id',k.source_id,
   'principal_id',k.principal_id,'credential_version',s.credential_version,'scopes',k.scopes)
 FROM platform.customer_api_key k
 JOIN platform.customer_account a ON a.tenant_id=k.tenant_id AND a.source_id=k.source_id
   AND a.principal_id=k.principal_id AND a.verified_at IS NOT NULL
 JOIN platform.source_registration s ON s.tenant_id=k.tenant_id AND s.source_id=k.source_id
   AND s.principal_id=k.principal_id AND s.active
 WHERE k.key_id=id AND k.secret_hash=h AND k.revoked_at IS NULL AND k.expires_at>statement_timestamp()
$$;
REVOKE ALL ON FUNCTION platform.api_key_create(uuid,text,text,text,text[],integer),
 platform.api_key_revoke(uuid),platform.api_key_authenticate(uuid,text)
 FROM PUBLIC,search_app,search_worker;
GRANT EXECUTE ON FUNCTION platform.api_key_create(uuid,text,text,text,text[],integer),
 platform.api_key_revoke(uuid),platform.api_key_authenticate(uuid,text) TO search_app;
