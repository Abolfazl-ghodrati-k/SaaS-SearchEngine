import time,json,subprocess
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine'); e=root/'docs/p1/performance-evidence/20261012-focused';p=e/'original-50k-audit-v45-execution.json'
while not p.exists():time.sleep(5)
r=json.loads(p.read_text());assert r.get('audit_exit')==0 and r.get('after'),'Current original membership audit failed; preserve evidence'
log=e/'v46-full-qualification-supervisor.log';assert not log.exists()
with log.open('w') as f:x=subprocess.run(['python3','/tmp/focused-suite-v46.py'],cwd=root,stdout=f,stderr=subprocess.STDOUT)
assert x.returncode==0
