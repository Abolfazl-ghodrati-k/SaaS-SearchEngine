"""Roll only the owned pilot after a completed immutable full-suite pass."""
import hashlib,json,subprocess,time
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine'); evidence=root/'docs/p1/performance-evidence/20261012-focused'
qualification=json.loads((evidence/'v48-isolated-regression-execution.json').read_text()); assert qualification.get('focused_exit')==qualification.get('full_exit')==0
for name,digest in qualification['source_sha256'].items(): assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
owner=json.loads(Path('/home/babi/.cache/search-platform-pilot/20261009-pilot/owner.json').read_text()); assert owner['repository']==str(root) and owner['project']=='search-pilot-20261009-pilot'
project=owner['project']; normal=project+'-api-1'; experimental=project+'-scalable-api'; workers=[project+'-'+n for n in ('worker-1','indexer-1','indexer-2','reconciler-1','snapshot-applier-1','ingestion-worker-1')]; names=[normal,experimental,*workers]
image=qualification['image']; assert subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v48','--format','{{.Id}}'],text=True).strip()==image
fields=['database_pool_size','worker_projection_batch_size','worker_fanout_batch_size','worker_index_batch_size','worker_reconciliation_batch_size','worker_reconciliation_scan_seconds','worker_poll_seconds','search_scalable_enabled','search_cursor_seconds','search_snapshot_bytes','search_memory_bytes','search_execution_seconds','search_candidate_batch_max','search_verification_batch_size','search_cursor_fetch_batch_max']
def inspect():
 rows=json.loads(subprocess.check_output(['docker','inspect',*names],text=True))
 return [{'name':r['Name'],'image':r['Image'],'nano_cpus':r['HostConfig']['NanoCpus'],'memory':r['HostConfig']['Memory'],'status':r['State']['Status'],'paused':r['State']['Paused'],'health':r['State'].get('Health',{}).get('Status')} for r in rows]
def settings(name):
 return json.loads(subprocess.check_output(['docker','exec',name,'python','-c','import json; from search_platform.configuration.settings import Settings; s=Settings(); print(json.dumps({n:getattr(s,n) for n in '+repr(fields)+'}))'],text=True))
def run(args,log=None):
 if log:
  with (evidence/log).open('w') as f: subprocess.run(args,cwd=root,stdout=f,stderr=subprocess.STDOUT,check=True)
 else: subprocess.run(args,cwd=root,stdout=subprocess.DEVNULL,check=True)
before=inspect(); assert before[0]['paused']
dependency_deadline=time.monotonic()+300
while any(subprocess.check_output(['docker','inspect',project+'-'+n,'--format','{{.State.Health.Status}}'],text=True).strip()!='healthy' for n in ('postgres-1','opensearch-1')):
 assert time.monotonic()<dependency_deadline,'Owned pilot dependencies not healthy after test restoration'
 time.sleep(2)
original_compose=['docker','compose','--project-name',project,'--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f','/tmp/focused-v46-runtime.yaml','--profile','pilot']
run(original_compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT=/evidence/remediation','pilot-driver','python','/pilot/focused_runtime.py','--label','before-v48-rollout'],'runtime-before-v48-rollout.log')
run(['docker','unpause',normal])
try: previous_settings={n:settings(n) for n in names}
finally: run(['docker','pause',normal])
record={'began_utc':datetime.now(timezone.utc).isoformat(),'before':before,'before_settings':previous_settings,'image':image,'scope':'Qualified conventional fixes on the explicitly owned synthetic pilot; all caps/settings/default feature state preserved. Not a performance pass.'}
assert not (evidence/'rollout-v48-before.json').exists(); (evidence/'rollout-v48-before.json').write_text(json.dumps(record,indent=2)+'\n')
overlay=Path('/tmp/focused-v48-runtime.yaml'); overlay.write_text('services:\n'+''.join('  '+n+':\n    image: search-platform-dev:focused-v48\n' for n in ('migrate','api','worker','indexer','reconciler','snapshot-applier','ingestion-worker','pilot-driver')))
compose=['docker','compose','--project-name',project,'--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f',str(overlay),'--profile','pilot','--profile','ingestion']
run(['docker','unpause',normal]); run(['docker','stop','-t','60',*names])
run(compose+['run','--rm','--no-deps','migrate'],'migration-0071-owned-pilot-v48.log')
run(['docker','rm',experimental]); run(compose+['up','-d','--no-deps','api','worker','indexer','reconciler','snapshot-applier','ingestion-worker'],'rollout-v48-compose.log')
run(compose+['run','-d','--no-deps','--name',experimental,'-e','SEARCH_SCALABLE_ENABLED=true','-e','SEARCH_CURSOR_SECONDS=1800','-e','PERFORMANCE_DIAGNOSTICS=true','api'])
end=time.monotonic()+120
while True:
 after=inspect()
 if all(r['health']=='healthy' for r in after): break
 if time.monotonic()>end: raise TimeoutError(after)
 time.sleep(2)
for old,new in zip(before,after,strict=True): assert new['image']==image and (old['nano_cpus'],old['memory'])==(new['nano_cpus'],new['memory'])
assert {n:settings(n) for n in names}==previous_settings
assert previous_settings[normal]['search_scalable_enabled'] is False and previous_settings[normal]['search_cursor_seconds']==120
run(['docker','pause',normal]); record.update(after=inspect(),finished_utc=datetime.now(timezone.utc).isoformat(),settings_and_caps_preserved=True)
(evidence/'rollout-v48-after.json').write_text(json.dumps(record,indent=2)+'\n')
run(compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT=/evidence/remediation','pilot-driver','python','/pilot/focused_repair_plan.py','--label','after-v48'],'repair-plan-after-v48.log')
run(compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT=/evidence/remediation','pilot-driver','python','/pilot/focused_runtime.py','--label','after-v48'],'runtime-after-v48.log')
print({'qualified_rollout':True,'image':image,'schema':'0071'},flush=True)
