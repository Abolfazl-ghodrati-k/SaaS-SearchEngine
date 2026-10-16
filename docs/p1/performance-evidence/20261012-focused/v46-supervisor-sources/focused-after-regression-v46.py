import json,subprocess,time
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');evidence=root/'docs/p1/performance-evidence/20261012-focused';record=evidence/'v46-isolated-regression-execution.json'
while not record.exists():time.sleep(5)
q=json.loads(record.read_text())
assert 'supervisor_error' not in q and q.get('owned_services_restored') is True
assert q.get('focused_exit')==q.get('full_exit')==0,'Qualification failed; no rollout or performance execution'
for script,label in (('/tmp/focused-rollout-v46.py','v46-rollout-supervisor'),('/tmp/focused-paired-v46.py','v46-paired-supervisor')):
 path=evidence/(label+'.log');assert not path.exists()
 with path.open('w') as f:
  result=subprocess.run(['python3',script],cwd=root,stdout=f,stderr=subprocess.STDOUT)
 assert result.returncode==0,(label,result.returncode)
print('Qualified rollout and all twelve paired profiles completed; individual acceptance results retained.',flush=True)
