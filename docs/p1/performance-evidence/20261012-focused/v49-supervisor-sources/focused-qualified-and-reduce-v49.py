import subprocess,json,os,signal,hashlib
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
for pid,name in ((2156003,'focused-after-regression-v49.py'),(2156004,'focused-after-paired-v49.py')):
 p=Path('/proc')/str(pid)/'cmdline'
 if p.exists():
  assert p.read_bytes().replace(b'\0',b' ').decode().strip()=='python3 /tmp/'+name
  os.kill(pid,signal.SIGTERM)
for script,log in [('focused-after-regression-v49.py','v49-qualified-followup-supervisor.log'),('focused-results-v49.py','v49-paired-observed-reduction.log')]:
 with (E/log).open('a') as f: r=subprocess.run(['python3','/tmp/'+script],cwd=root,stdout=f,stderr=subprocess.STDOUT)
 assert r.returncode==0,(script,r.returncode)
print('Qualified continuation and paired reduction completed',flush=True)
