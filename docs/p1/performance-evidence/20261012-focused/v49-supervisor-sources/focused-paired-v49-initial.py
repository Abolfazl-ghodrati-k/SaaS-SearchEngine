"""Run current-vs-baseline paired small workloads only after final qualification."""
import hashlib,json,subprocess,time
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine'); evidence=root/'docs/p1/performance-evidence/20261012-focused'; project='search-pilot-20261009-pilot'; api=project+'-scalable-api'; namespace='focused-20261015-v49'
q=json.loads((evidence/'v49-isolated-regression-execution.json').read_text()); assert q.get('full_exit')==0
assert (evidence/'rollout-v49-after.json').exists()
compose=['docker','compose','--project-name',project,'--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f','/tmp/focused-v49-runtime.yaml','--profile','pilot','--profile','ingestion']
workers=[project+'-'+n for n in ('worker-1','indexer-1','indexer-2','reconciler-1','snapshot-applier-1','ingestion-worker-1')]
public_fields=['search_scalable_enabled','search_cursor_seconds','database_pool_size','search_memory_bytes','search_batch_bytes','search_spool_bytes','search_snapshot_bytes','search_source_snapshot_bytes','search_aggregate_bytes','search_execution_seconds','search_candidate_batch_max','search_verification_batch_size','search_cursor_fetch_batch_max','search_cursor_limit','search_build_concurrency','performance_diagnostics']
record={'at':datetime.now(timezone.utc).isoformat(),'scope':'Paired clean500/5000 synthetic catalogs on the owned single-node stack. Original50K tenant data remains present but background consumers stop during each load window. Baseline is the complete immutable qualified v48; current is qualified v49. Same non-search infrastructure/schema0071/caps. This measures bounded raw JSON witness encoding versus packed encoding, with queue and phase diagnostics retained. Fully ingested retained v48 500 and5K tenants are reused and independently audited again for both modes. Tenant identities differ between catalog sizes, with matched pairwise data at each size. No new5K ingestion or catalog mutation. Earlier paired campaigns remain separately retained. Both share the identity index, caps, feature=true and cursorTTL120s. Historical mixed-load figures remain separate. Frozen400/800ms and99% gates unchanged.','runs':[]}
assert not (evidence/'paired-execution-v49.json').exists()
def run(args,label,allowed=(0,)):
 path=evidence/('v49-'+label+'.log'); assert not path.exists()
 with path.open('w') as f: result=subprocess.run(args,cwd=root,stdout=f,stderr=subprocess.STDOUT)
 if result.returncode not in allowed: raise RuntimeError((label,result.returncode))
 return result.returncode

def driver(script,args,label,paired=True,allowed=(0,)):
 for name,digest in record['helpers'].items(): assert hashlib.sha256((root/'qualification/pilot'/name).read_bytes()).hexdigest()==digest,'Qualification helper changed: '+name
 envroot='/evidence/focused-paired-v49/remediation' if paired else '/evidence/remediation'
 return run(compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT='+envroot,'-e','PILOT_BASE_URL=http://'+api+':8000','pilot-driver','python','/pilot/'+script,*args],label,allowed)

def swap(image,ttl=120):
 subprocess.run(['docker','stop','-t','60',api],check=True,stdout=subprocess.DEVNULL)
 subprocess.run(['docker','rm',api],check=True,stdout=subprocess.DEVNULL)
 command=compose+['run','-d','--no-deps','--name',api,'-e','SEARCH_SCALABLE_ENABLED=true','-e','SEARCH_CURSOR_SECONDS='+str(ttl),'-e','PERFORMANCE_DIAGNOSTICS=true','api']
 # Explicit image override instead of a mutable image tag on the service.
 overlay=Path('/tmp/focused-paired-image.yaml'); overlay.write_text('services:\n  api:\n    image: '+image+'\n')
 command=command[:command.index('--profile')]+['-f',str(overlay)]+command[command.index('--profile'):]
 subprocess.run(command,cwd=root,check=True,stdout=subprocess.DEVNULL)
 end=time.monotonic()+120
 while True:
  status=subprocess.check_output(['docker','inspect',api,'--format','{{if .State.Health}}{{.State.Health.Status}}{{end}}'],text=True).strip()
  if status=='healthy': break
  if time.monotonic()>end: raise TimeoutError('Experimental API unhealthy')
  time.sleep(2)
 actual=json.loads(subprocess.check_output(['docker','exec',api,'python','-c','import json; from search_platform.configuration.settings import Settings; s=Settings(); print(json.dumps({n:getattr(s,n) for n in '+repr(public_fields)+'}))'],text=True))
 assert actual['search_scalable_enabled'] and actual['search_cursor_seconds']==ttl and actual['database_pool_size']==5
 runtime=json.loads(subprocess.check_output(['docker','inspect',api],text=True))[0]
 assert runtime['Image']==image
 assert runtime['HostConfig']['NanoCpus']==2000000000 and runtime['HostConfig']['Memory']==805306368
 return {'image':runtime['Image'],'settings':actual,'nano_cpus':runtime['HostConfig']['NanoCpus'],'memory':runtime['HostConfig']['Memory']}

baseline_qualification=json.loads((evidence/'v48-isolated-regression-execution.json').read_text())
assert baseline_qualification.get('full_exit')==0 and baseline_qualification.get('owned_services_restored') is True
record['baseline_image']=baseline_qualification['image']
record['current_image']=q['image']
assert subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v48','--format','{{.Id}}'],text=True).strip()==record['baseline_image']
assert subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v49','--format','{{.Id}}'],text=True).strip()==record['current_image']
manifest_code="import hashlib,json;from pathlib import Path;r=Path('/app');print(json.dumps({str(p.relative_to(r)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ('src','tests','migrations') for p in sorted((r/top).rglob('*.py'))}))"
baseline_manifest=json.loads(subprocess.check_output(['docker','run','--rm','--network','none',record['baseline_image'],'python','-c',manifest_code],text=True))
assert baseline_manifest==baseline_qualification['source_sha256']
(evidence/'paired-baseline-v49-source-manifest.json').write_text(json.dumps(baseline_manifest,indent=2)+'\n')
record['baseline_changed_source']={name:{'baseline':baseline_manifest.get(name),'current':q['source_sha256'].get(name)} for name in set(baseline_manifest)|set(q['source_sha256']) if baseline_manifest.get(name)!=q['source_sha256'].get(name)}
assert {n for n in record['baseline_changed_source'] if n.startswith(('src/','migrations/'))}=={'src/search_platform/search/scalable.py','src/search_platform/search/exact_snapshot.py'}
retained_5k=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v46/remediation'
retained_state=(retained_5k/'state.json').read_bytes()
retained_membership=json.loads((retained_5k/'focused-membership-paired-s5000-v46.json').read_text())
assert retained_membership['qualified'] is True
record['retained_5k_state_source']=str(retained_5k/'state.json')
record['retained_5k_state_sha256']=hashlib.sha256(retained_state).hexdigest()
record['retained_5k_prior_membership_sha256']=hashlib.sha256((retained_5k/'focused-membership-paired-s5000-v46.json').read_bytes()).hexdigest()
record['helpers']={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((root/'qualification/pilot').glob('*.py'))}
record['supervisor_sha256']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
try:
 for count in (500,5000):
  retained_root=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v48/remediation'
  retained_path=retained_root/('state-s500-finished.json' if count==500 else 'state.json')
  previous_audit=retained_root/('focused-membership-paired-s'+str(count)+'-v48.json')
  assert json.loads(previous_audit.read_text())['qualified'] is True
  reused=json.loads(retained_path.read_text())
  assert reused['catalog_stage_count']==count and all(len(c['expected'])==count for c in reused['customers'])
  reused['qualification_reuse']={'source':str(retained_path),'source_sha256':hashlib.sha256(retained_path.read_bytes()).hexdigest(),'prior_audit_sha256':hashlib.sha256(previous_audit.read_bytes()).hexdigest(),'scope':'Existing fully public synthetic cohort reused identically by both sides with new independent audit, no ingestion/mutation.'}
  paired_root=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation'
  (paired_root/'state.json').write_text(json.dumps(reused,indent=2)+'\n')
  (paired_root/('state-s'+str(count)+'-reused.json')).write_text(json.dumps(reused,indent=2)+'\n')
  driver('scalability_converge.py',['--count',str(count),'--deadline','7200','--label','paired-v49','--interval','30'],'paired-'+str(count)+'-convergence')
  subprocess.run(['docker','stop','-t','60',*workers],check=True,stdout=subprocess.DEVNULL)
  try:
   driver('focused_membership.py',['--count',str(count),'--label','paired-s'+str(count)+'-v49','--consumers-stopped'],'paired-'+str(count)+'-independent-membership')
   for users in (1,5,15):
    order=('baseline','current') if users!=5 else ('current','baseline')
    for mode in order:
     runtime=swap(record['baseline_image'] if mode=='baseline' else record['current_image'])
     label='s'+str(count)+'-'+mode+'-v49-u'+str(users)
     began=datetime.now(timezone.utc).isoformat()
     monitor=subprocess.Popen(['python3',str(root/'qualification/pilot/capture.py'),project,str(evidence/(label+'-resources.jsonl')),'--seconds','180'],cwd=root,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
     pressure_log=(evidence/(label+'-pressure-observer.log')).open('w')
     pressure=subprocess.Popen(compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT=/evidence/focused-paired-v49/remediation','pilot-driver','python','/pilot/focused_pressure.py','--label',label,'--seconds','100'],cwd=root,stdout=pressure_log,stderr=subprocess.STDOUT)
     try:
      code=driver('focused_load.py',['--label',label,'--count',str(count),'--users',str(users),'--seconds','60'],label,allowed=(0,2))
     finally:
      try:
       monitor.terminate(); monitor.wait(timeout=15)
       pressure.wait(timeout=130)
      finally:
       pressure_log.close()
       # Keep actual server outcomes even if the harness or observer fails,
       # before the restoration path removes this experimental API container.
       with (evidence/(label+'-api.log')).open('w') as f:
        subprocess.run(['docker','logs','--since',began,api],stdout=f,stderr=subprocess.STDOUT,check=True)
      assert pressure.returncode==0,'Pressure observer failed; evidence invalid'
     record['runs'].append({'label':label,'began_utc':began,'runtime':runtime,'exit':code})
     (evidence/'paired-execution-v49-progress.json').write_text(json.dumps(record,indent=2)+'\n')
     # A client timeout can hide a committed cursor whose nonce was not received.
     # Preserve failures and wait for the declared absolute120s expiry; do not
     # delete unknown live snapshots or silently contaminate the next profile.
     result_path=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation'/('focused-load-'+label+'.json')
     summary=json.loads(result_path.read_text())['summary']
     if summary['successful']!=summary['attempted']:
      for _ in range(5): time.sleep(25)
      # Capture requests that continued after the client's shorter deadline,
      # before removing this API container. Preserve the initial capture too.
      initial=evidence/(label+'-api.log')
      initial.rename(evidence/(label+'-api-at-load-end.log'))
      with initial.open('w') as f:
       subprocess.run(['docker','logs','--since',began,api],stdout=f,stderr=subprocess.STDOUT,check=True)
     run(['python3',str(root/'qualification/pilot/focused_phase_report.py'),'--log',str(evidence/(label+'-api.log')),'--load',str(result_path),'--output',str(evidence/(label+'-phases.json'))],label+'-phase-report')
  finally:
   swap(record['current_image'],1800)
   subprocess.run(['docker','start',*workers],check=True,stdout=subprocess.DEVNULL)
finally:
 record['finished_utc']=datetime.now(timezone.utc).isoformat()
 (evidence/'paired-execution-v49.json').write_text(json.dumps(record,indent=2)+'\n')
print({'complete':len(record['runs'])==12,'profiles':len(record['runs'])},flush=True)
