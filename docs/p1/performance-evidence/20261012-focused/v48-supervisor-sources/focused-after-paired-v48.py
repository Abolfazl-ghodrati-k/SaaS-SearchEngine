import subprocess,time,json
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');e=root/'docs/p1/performance-evidence/20261012-focused'; record=e/'paired-execution-v48.json'
while not record.exists():
 p=e/'v48-qualified-followup-supervisor.log'
 if p.exists():assert 'Traceback (most recent call last)' not in p.read_text(),'Qualified follow-up failed; retain diagnostics'
 time.sleep(5)
p=e/'v48-paired-observed-reduction.log';assert not p.exists()
with p.open('w') as f:x=subprocess.run(['python3','/tmp/focused-results-v48.py'],cwd=root,stdout=f,stderr=subprocess.STDOUT)
assert x.returncode==0
print({'paired_profiles':len(json.loads(record.read_text())['runs']),'original50k_membership_already_audited':True},flush=True)
