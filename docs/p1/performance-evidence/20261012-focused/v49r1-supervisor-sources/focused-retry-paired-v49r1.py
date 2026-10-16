import json,hashlib,subprocess
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
q=json.loads((E/'v49-isolated-regression-execution.json').read_text());assert q['full_exit']==0 and q['owned_services_restored'] is True
assert len(json.loads((E/'paired-execution-v49.json').read_text())['runs'])==0
original=(root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v48/remediation/targets.json').read_bytes();targets=json.loads(original);assert targets['search_p95_ms_strictly_below']==400 and targets['search_p99_ms_strictly_below']==800 and targets['expected_success_fraction']==.99
D=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation';D.mkdir(parents=True);(D/'targets.json').write_bytes(original)
s=Path('/tmp/focused-paired-v49.py').read_text()
for a,b in [('paired-execution-v49','paired-execution-v49r1'),('focused-paired-v49','focused-paired-v49r1'),("'v49-'+label","'v49r1-'+label"),("'-v49-u'","'-v49r1-u'"),("'paired-v49'","'paired-v49r1'"),("str(count)+'-v49'","str(count)+'-v49r1'")]:s=s.replace(a,b)
p=Path('/tmp/focused-paired-v49r1.py');p.write_text(s);compile(s,str(p),'exec')
# Both reduction scripts use only measurement paths/labels, with no runtime image selection.
for name in ('focused-results','focused-all-server'):
 p=Path('/tmp')/(name+'-v49r1.py');p.write_text((Path('/tmp')/(name+'-v49.py')).read_text().replace('v49','v49r1'));compile(p.read_text(),str(p),'exec')
S=E/'v49r1-supervisor-sources';S.mkdir();manifest={}
for name in ('focused-retry-paired-v49r1.py','focused-paired-v49r1.py','focused-results-v49r1.py','focused-all-server-v49r1.py'):
 p=Path('/tmp')/name;(S/name).write_bytes(p.read_bytes());manifest[name]=hashlib.sha256(p.read_bytes()).hexdigest()
(S/'manifest.json').write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'source_sha256':manifest,'targets_sha256':hashlib.sha256(original).hexdigest(),'scope':'Retry benchmark setup only. Previous zero-profile failure retained. Adds omitted exact frozen targets file; no source/image/configuration/acceptance change. Baseline fullv48/current fullv49.'},indent=2)+'\n')
with (E/'EXPERIMENTS.md').open('a') as f:f.write('\n\n2026-10-16 — v49 full isolated regression passed1154tests/2existingwarnings/2605.53s, clean resourceaudit/exactrestoration, qualified rollout preservedcaps/settings. First paired launch failed BEFORE measurements: controller omitted targets.json in new evidence directory, focused_load raised FileNotFoundError at startup. Zero profiles completed; original failure and final restoration retained. v49r1 retries same qualified images and datasets with exact unchanged frozen400/800ms/99% targets copied/hash-proven fromv48. No test/source/acceptance change; all new artifacts separately labeled.\n')
for script,label in [('focused-paired-v49r1.py','v49r1-paired-supervisor.log'),('focused-results-v49r1.py','v49r1-paired-observed-reduction.log')]:
 with (E/label).open('x') as f:r=subprocess.run(['python3','/tmp/'+script],cwd=root,stdout=f,stderr=subprocess.STDOUT)
 assert r.returncode==0,(script,r.returncode)
print('All retry paired profiles and both phase reductions completed',flush=True)
