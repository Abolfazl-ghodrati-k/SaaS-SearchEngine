CREATE FUNCTION platform.admin_list_administrators(a uuid,h text) RETURNS jsonb LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM platform.admin_authorize(a,h,'admin_manage');
 SELECT jsonb_build_object('items',coalesce(jsonb_agg(jsonb_build_object('admin_id',u.admin_id,'email',u.email,
 'display_name',u.display_name,'access_level',u.access_level,'active',u.active,'created_at',u.created_at,
 'password_set',u.password_hash IS NOT NULL) ORDER BY u.created_at),'[]')) INTO result FROM platform.administrator u;
 RETURN result;
END $$;
CREATE FUNCTION platform.admin_change_access(a uuid,h text,target uuid,level text,enabled boolean) RETURNS jsonb
 LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE target_role text;
BEGIN
 PERFORM platform.admin_authorize(a,h,'admin_manage');
 IF level NOT IN ('operator','finance','viewer') THEN RETURN jsonb_build_object('error','INVALID_ACCESS_LEVEL'); END IF;
 SELECT access_level INTO target_role FROM platform.administrator WHERE admin_id=target FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 IF target_role='super_admin' THEN RETURN jsonb_build_object('error','MAIN_ADMIN_PROTECTED'); END IF;
 UPDATE platform.administrator SET access_level=level,active=enabled WHERE admin_id=target;
 UPDATE platform.administrator_session SET revoked=true WHERE admin_id=target;
 UPDATE platform.administrator_invitation SET used_at=clock_timestamp() WHERE admin_id=target AND used_at IS NULL;
 INSERT INTO platform.administrator_audit(admin_id,action,target,details)
 VALUES(a,'admin_access_changed',target::text,jsonb_build_object('access_level',level,'active',enabled));
 RETURN jsonb_build_object('status','updated');
END $$;
REVOKE ALL ON FUNCTION platform.admin_list_administrators(uuid,text),platform.admin_change_access(uuid,text,uuid,text,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform.admin_list_administrators(uuid,text),platform.admin_change_access(uuid,text,uuid,text,boolean) TO search_app;
