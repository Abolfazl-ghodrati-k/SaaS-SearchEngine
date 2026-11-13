CREATE FUNCTION platform.admin_by_email(e text) RETURNS jsonb LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT to_jsonb(a) FROM platform.administrator a WHERE email=e AND active $$;
CREATE FUNCTION platform.admin_login(e text,observed text,h text) RETURNS jsonb LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a platform.administrator;
BEGIN
 SELECT * INTO a FROM platform.administrator WHERE email=e AND active FOR UPDATE;
 IF NOT FOUND OR a.password_hash<>observed THEN RETURN NULL; END IF;
 INSERT INTO platform.administrator_session(token_hash,admin_id) VALUES(h,a.admin_id);
 RETURN to_jsonb(a)-'password_hash';
END $$;
CREATE FUNCTION platform.admin_rotate(old_h text,new_h text) RETURNS jsonb LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE s platform.administrator_session; a platform.administrator;
BEGIN
 SELECT * INTO s FROM platform.administrator_session WHERE token_hash=old_h FOR UPDATE;
 IF NOT FOUND OR s.revoked OR s.expires_at<=clock_timestamp() THEN RETURN NULL; END IF;
 SELECT * INTO a FROM platform.administrator WHERE admin_id=s.admin_id AND active;
 IF NOT FOUND THEN RETURN NULL; END IF;
 UPDATE platform.administrator_session SET revoked=true WHERE token_hash=old_h;
 INSERT INTO platform.administrator_session VALUES(new_h,a.admin_id,s.expires_at,false);
 RETURN to_jsonb(a)-'password_hash';
END $$;
CREATE FUNCTION platform.admin_require(a uuid,h text) RETURNS void LANGUAGE plpgsql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NOT EXISTS(SELECT FROM platform.administrator_session s JOIN platform.administrator u USING(admin_id)
 WHERE s.admin_id=a AND s.token_hash=h AND NOT s.revoked AND s.expires_at>clock_timestamp() AND u.active)
 THEN RAISE insufficient_privilege USING MESSAGE='Administrator session required'; END IF;
END $$;
REVOKE ALL ON FUNCTION platform.admin_by_email(text),platform.admin_login(text,text,text),
 platform.admin_rotate(text,text),platform.admin_require(uuid,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_by_email(text),platform.admin_login(text,text,text),
 platform.admin_rotate(text,text) TO search_app;
