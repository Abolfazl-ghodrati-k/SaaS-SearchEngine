import subprocess
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
children=[]
for script,log in [('focused-read-plans-after-v49.py','v49-catalog-plan-followup-supervisor.log'),('focused-report-after-v49.py','v49-result-report-supervisor.log')]:
 with (E/log).open('a') as f:children.append(subprocess.Popen(['python3','/tmp/'+script],cwd=root,stdout=f,stderr=subprocess.STDOUT))
print('Evidence continuations active: '+str([p.pid for p in children]),flush=True)
results=[p.wait() for p in children]
print('Evidence continuation exits: '+str(results),flush=True)
