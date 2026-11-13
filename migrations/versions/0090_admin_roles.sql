ALTER TABLE platform.administrator ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE platform.administrator ADD COLUMN access_level text NOT NULL DEFAULT 'operator'
 CHECK(access_level IN ('super_admin','operator','finance','viewer'));
INSERT INTO platform.administrator(email,display_name,password_hash,access_level)
 VALUES('abgkcode@gmail.com','Main administrator',NULL,'super_admin')
 ON CONFLICT(email) DO UPDATE SET access_level='super_admin',active=true;
ALTER TABLE platform.administrator ADD CONSTRAINT main_administrator_identity
 CHECK((email='abgkcode@gmail.com')=(access_level='super_admin'));
ALTER TABLE platform.administrator ADD CONSTRAINT main_administrator_active
 CHECK(access_level<>'super_admin' OR active);
CREATE TABLE platform.administrator_invitation (
 token_hash text PRIMARY KEY,admin_id uuid NOT NULL REFERENCES platform.administrator,
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '24 hours',
 used_at timestamptz,created_at timestamptz NOT NULL DEFAULT clock_timestamp());
REVOKE ALL ON platform.administrator_invitation FROM PUBLIC,search_app,search_worker;
CREATE FUNCTION platform.admin_authorize(a uuid,h text,permission text) RETURNS void
 LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE level text;
BEGIN
 PERFORM platform.admin_require(a,h);
 SELECT access_level INTO level FROM platform.administrator WHERE admin_id=a;
 IF permission='read' OR level='super_admin' OR (permission='users_write' AND level='operator')
 OR (permission='wallet_write' AND level='finance') THEN RETURN; END IF;
 RAISE insufficient_privilege USING MESSAGE='Administrator access level does not permit this operation';
END $$;
CREATE OR REPLACE FUNCTION platform.admin_login(e text,observed text,h text) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a platform.administrator;
BEGIN
 SELECT * INTO a FROM platform.administrator WHERE email=e AND active FOR UPDATE;
 IF NOT FOUND OR a.password_hash IS NULL OR a.password_hash IS DISTINCT FROM observed THEN RETURN NULL; END IF;
 INSERT INTO platform.administrator_session(token_hash,admin_id) VALUES(h,a.admin_id);
 RETURN to_jsonb(a)-'password_hash';
END $$;
REVOKE ALL ON FUNCTION platform.admin_authorize(uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_authorize(uuid,text,text) TO search_app;
