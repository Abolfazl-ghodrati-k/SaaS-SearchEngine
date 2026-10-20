import subprocess,json,sys
from pathlib import Path
out=Path('docs/architecture/kafka-search-migration/evidence/phase-3.6'); label=sys.argv[1]
base='search-pilot-20261009-pilot-'
def run(cmd):
 r=subprocess.run(cmd,capture_output=True,text=True,timeout=45); return {'exit':r.returncode,'stdout':r.stdout,'stderr':r.stderr}
sql="""SELECT json_build_object(
'utc',clock_timestamp(),'version',version(),
'settings',(SELECT json_object_agg(name,json_build_object('setting',setting,'unit',unit,'context',context,'source',source,'pending_restart',pending_restart)) FROM pg_settings WHERE name IN ('fsync','synchronous_commit','full_page_writes','wal_sync_method','track_wal_io_timing','track_io_timing','track_counts','track_activities','checkpoint_timeout','checkpoint_completion_target','max_wal_size','min_wal_size','wal_buffers','commit_delay','commit_siblings','log_checkpoints','data_directory','max_connections')),
'wal',(SELECT row_to_json(w) FROM pg_stat_wal w),
'io',(SELECT json_agg(i) FROM pg_stat_io i),
'bgwriter',(SELECT row_to_json(b) FROM pg_stat_bgwriter b),
'checkpointer',(SELECT row_to_json(c) FROM pg_stat_checkpointer c),
'database',(SELECT row_to_json(d) FROM pg_stat_database d WHERE datname=current_database()),
'schema',(SELECT version_num FROM alembic_version),
'sessions',(SELECT count(*) FROM platform.indexed_search_session),
'leases',(SELECT count(*) FROM platform.search_request_lease),
'forced_rls',(SELECT json_agg(json_build_object('table',relname,'rls',relrowsecurity,'forced',relforcerowsecurity)) FROM pg_class WHERE relnamespace='platform'::regnamespace AND relname IN ('source_registration','search_generation','generation_plan','source_search_policy','indexed_search_security','indexed_search_session','indexed_search_boundary','indexed_search_group','lexical_registry_revision','lexical_registry_compilation')),
'activity',(SELECT json_agg(json_build_object('pid',pid,'state',state,'wait_type',wait_event_type,'wait',wait_event,'blockers',pg_blocking_pids(pid),'backend_type',backend_type,'xact_start',xact_start)) FROM pg_stat_activity WHERE pid<>pg_backend_pid()),
'catalog',(SELECT json_agg(x ORDER BY tenant_id) FROM (SELECT tenant_id,count(*) AS rows,sum(head_revision) AS head_sum FROM platform.canonical_item GROUP BY tenant_id) x),
'outbox',(SELECT count(*) FROM platform.outbox),'fanout',(SELECT count(*) FROM platform.catalog_fanout),'index_work',(SELECT count(*) FROM platform.index_work),'transport',(SELECT count(*) FROM platform.kafka_event),'compilations',(SELECT count(*) FROM platform.lexical_registry_compilation),'revisions',(SELECT count(*) FROM platform.lexical_registry_revision),
'generations',(SELECT json_agg(json_build_object('generation',generation_id,'physical_index',physical_index,'state',state)) FROM platform.search_generation)
)"""
r=run(['docker','exec',base+'postgres-1','psql','-U','search_admin','-d','search','-At','-c',sql]); assert r['exit']==0,r
(out/(label+'-postgres.json')).write_text(json.dumps(json.loads(r['stdout']),indent=2)+'\n')
if label=='before':
 info=run(['docker','info','--format','{{json .}}']); d=json.loads(info['stdout']); info={k:d.get(k) for k in ('ServerVersion','Driver','DriverStatus','DockerRootDir','OperatingSystem','OSType','Architecture','KernelVersion','NCPU','MemTotal')}
 bodies=json.loads(run(['docker','inspect',*[base+s+'-1' for s in ('postgres','opensearch','kafka')]])['stdout']); containers=[{'name':b['Name'],'image':b['Image'],'mounts':b['Mounts'],'cpus':b['HostConfig']['NanoCpus'],'memory':b['HostConfig']['Memory'],'health':b['State'].get('Health',{}).get('Status')} for b in bodies]
 topology=run(['docker','exec',base+'postgres-1','sh','-c','readlink -f /var/lib/postgresql/data/pg_wal; cat /proc/mounts; cat /sys/fs/cgroup/io.stat; cat /sys/fs/cgroup/io.pressure; cat /proc/diskstats'])
 image=run(['docker','image','inspect','sha256:31379c6fb3a737fbeab656db708bc1361ed0812d678c3e68083f1043b28dca0e','--format','{{.Id}}'])
 host={p:Path('/proc',p).read_text() for p in ('diskstats','pressure/io','vmstat','meminfo','version')}
 host['lsblk']=run(['lsblk','-o','NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL']);host['filesystem']=run(['findmnt','-T',str(Path.cwd())]);host['virtualization']=run(['systemd-detect-virt'])
 (out/'storage-topology.json').write_text(json.dumps({'docker':info,'containers':containers,'postgres_mounts':topology,'host':host,'selected_image':image},indent=2)+'\n')
 logs=run(['docker','logs','--since','2026-10-19T09:46:20Z','--until','2026-10-19T09:47:00Z',base+'postgres-1'])
 # Preserve only checkpoint messages; arbitrary SQL/error statements may contain private data.
 lines=(logs['stdout']+logs['stderr']).splitlines();(out/'historical-checkpoint-log.json').write_text(json.dumps({'exit':logs['exit'],'checkpoint_lines':[s for s in lines if 'checkpoint' in s.lower()],'limitation':'Only available retained checkpoint messages; no arbitrary statement log captured.'},indent=2)+'\n')
print(label,'captured')
