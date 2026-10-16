import json,subprocess,time,hashlib
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
while not (E/'paired-comparison-v49-observed.json').exists():
 p=E/'v49-qualified-followup-supervisor.log'
 if p.exists():assert 'Traceback (most recent call last)' not in p.read_text(),'Earlier qualification/paired phase failed; no diagnostic'
 time.sleep(5)
assert json.loads((E/'paired-comparison-v49-observed.json').read_text())['available_profiles']==12
assert 'Qualified rollout and all twelve paired profiles completed' in (E/'v49-qualified-followup-supervisor.log').read_text()
project='search-pilot-20261009-pilot';workers=[project+'-'+n for n in ('worker-1','indexer-1','indexer-2','reconciler-1','snapshot-applier-1','ingestion-worker-1')]
def inspect():
 rows=json.loads(subprocess.check_output(['docker','inspect',*workers],text=True));return [{'id':r['Id'],'image':r['Image'],'running':r['State']['Running'],'paused':r['State']['Paused'],'nano_cpus':r['HostConfig']['NanoCpus'],'memory':r['HostConfig']['Memory']} for r in rows]
record={'started':datetime.now(timezone.utc).isoformat(),'scope':'Uncontended read-only nested proof diagnostic on owned public synthetic5K cohort, after qualification and paired runs; no source or data mutation','before':inspect(),'supervisor_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
assert all(r['running'] and not r['paused'] for r in record['before'])
compose=['docker','compose','--project-name',project,'--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f','/tmp/focused-v49-runtime.yaml','--profile','pilot','--profile','ingestion']
try:
 subprocess.run(['docker','stop','-t','60',*workers],check=True,stdout=subprocess.DEVNULL)
 code=Path('/tmp/focused-catalog-plan-v49.py').read_text();record['diagnostic_source_sha256']=hashlib.sha256(code.encode()).hexdigest()
 with (E/'v49-catalog-proof-plan.log').open('x') as f:
  result=subprocess.run(compose+['run','--rm','--no-deps','-T','-e','PILOT_EVIDENCE_ROOT=/evidence/focused-paired-v49/remediation','pilot-driver','python','-'],input=code,text=True,cwd=root,stdout=f,stderr=subprocess.STDOUT)
 record['exit']=result.returncode
finally:
 subprocess.run(['docker','start',*workers],check=True,stdout=subprocess.DEVNULL)
 record['after']=inspect();record['restored']=record['before']==record['after'];record['finished']=datetime.now(timezone.utc).isoformat()
 (E/'v49-catalog-proof-plan-execution.json').write_text(json.dumps(record,indent=2)+'\n');assert record['restored']
print({'exit':record['exit'],'restored':record['restored']},flush=True)
