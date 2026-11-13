CREATE FUNCTION platform.admin_inspect_invitation(h text) RETURNS jsonb LANGUAGE sql STABLE
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('email',a.email,'access_level',a.access_level,'display_name',a.display_name)
 FROM platform.administrator_invitation i JOIN platform.administrator a USING(admin_id)
 WHERE i.token_hash=h AND i.used_at IS NULL AND i.expires_at>clock_timestamp()
 AND a.active AND a.password_hash IS NULL $$;
CREATE FUNCTION platform.admin_set_password(h text,new_hash text) RETURNS boolean LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE target uuid; i platform.administrator_invitation;
BEGIN
 SELECT admin_id INTO target FROM platform.administrator_invitation WHERE token_hash=h;
 IF NOT FOUND THEN RETURN false; END IF;
 PERFORM 1 FROM platform.administrator WHERE admin_id=target AND active AND password_hash IS NULL FOR UPDATE;
 IF NOT FOUND THEN RETURN false; END IF;
 SELECT * INTO i FROM platform.administrator_invitation WHERE token_hash=h FOR UPDATE;
 IF i.used_at IS NOT NULL OR i.expires_at<=clock_timestamp() THEN RETURN false; END IF;
 UPDATE platform.administrator SET password_hash=new_hash WHERE admin_id=target;
 UPDATE platform.administrator_invitation SET used_at=clock_timestamp() WHERE admin_id=target AND used_at IS NULL;
 INSERT INTO platform.administrator_audit(admin_id,action,target,details)
 VALUES(target,'password_setup',target::text,'{}');
 RETURN true;
END $$;
CREATE FUNCTION platform.admin_invite(a uuid,h text,e text,n text,level text,invitation_hash text) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE target platform.administrator;
BEGIN
 PERFORM platform.admin_authorize(a,h,'admin_manage');
 IF level NOT IN ('operator','finance','viewer') OR e='abgkcode@gmail.com' THEN
 RETURN jsonb_build_object('error','INVALID_ACCESS_LEVEL'); END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('admin-invite:'||e,0));
 SELECT * INTO target FROM platform.administrator WHERE email=e FOR UPDATE;
 IF FOUND AND target.password_hash IS NOT NULL THEN RETURN jsonb_build_object('error','ADMIN_ALREADY_ACTIVE'); END IF;
 IF NOT FOUND THEN
 INSERT INTO platform.administrator(email,display_name,password_hash,access_level)
 VALUES(e,n,NULL,level) RETURNING * INTO target;
 ELSE
 UPDATE platform.administrator SET display_name=n,access_level=level,active=true WHERE admin_id=target.admin_id;
 END IF;
 UPDATE platform.administrator_invitation SET used_at=clock_timestamp() WHERE admin_id=target.admin_id AND used_at IS NULL;
 INSERT INTO platform.administrator_invitation(token_hash,admin_id) VALUES(invitation_hash,target.admin_id);
 INSERT INTO platform.administrator_audit(admin_id,action,target,details)
 VALUES(a,'invite_admin',target.admin_id::text,jsonb_build_object('email',e,'access_level',level));
 RETURN jsonb_build_object('admin_id',target.admin_id,'email',e,'access_level',level);
END $$;
REVOKE ALL ON FUNCTION platform.admin_inspect_invitation(text),platform.admin_set_password(text,text),
 platform.admin_invite(uuid,text,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_inspect_invitation(text),platform.admin_set_password(text,text),
 platform.admin_invite(uuid,text,text,text,text,text) TO search_app;
