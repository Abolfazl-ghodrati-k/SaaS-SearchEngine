import json,subprocess,hashlib,time
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine'); E=root/'docs/p1/performance-evidence/20261012-focused'
project='search-pilot-20261009-pilot'; workers=[project+'-'+s for s in ('worker-1','indexer-1','indexer-2','reconciler-1','snapshot-applier-1','ingestion-worker-1')]
record={'started':datetime.now(timezone.utc).isoformat(),'scope':'Diagnostic cProfile only; no HTTP/admission, not performance qualification','supervisor_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
before=json.loads(subprocess.check_output(['docker','inspect',*workers],text=True)); record['before']=[{'id':x['Id'],'image':x['Image'],'running':x['State']['Running'],'paused':x['State']['Paused'],'nano_cpus':x['HostConfig']['NanoCpus'],'memory':x['HostConfig']['Memory']} for x in before]
assert all(x['running'] and not x['paused'] for x in record['before'])
compose=['docker','compose','--project-name',project,'--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f','/tmp/focused-v48-runtime.yaml','--profile','pilot','--profile','ingestion']
try:
 subprocess.run(['docker','stop','-t','60',*workers],check=True,stdout=subprocess.DEVNULL)
 with (E/'v48-cpu-diagnostic.log').open('x') as f:
  r=subprocess.run(compose+['run','--rm','--no-deps','-e','PILOT_EVIDENCE_ROOT=/evidence/focused-paired-v48/remediation','pilot-driver','python','/pilot/scalable_cpu_profile.py','--label','v48-5000','--count','5000'],cwd=root,stdout=f,stderr=subprocess.STDOUT)
 record['exit']=r.returncode
finally:
 subprocess.run(['docker','start',*workers],check=True,stdout=subprocess.DEVNULL)
 after=json.loads(subprocess.check_output(['docker','inspect',*workers],text=True)); record['after']=[{'id':x['Id'],'image':x['Image'],'running':x['State']['Running'],'paused':x['State']['Paused'],'nano_cpus':x['HostConfig']['NanoCpus'],'memory':x['HostConfig']['Memory']} for x in after]
 record['restored']=record['before']==record['after']; record['finished']=datetime.now(timezone.utc).isoformat()
 (E/'v48-cpu-diagnostic-execution.json').write_text(json.dumps(record,indent=2)+'\n')
 assert record['restored']
print(record['exit'],record['restored'])
