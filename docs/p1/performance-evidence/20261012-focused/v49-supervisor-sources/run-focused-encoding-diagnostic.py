import subprocess,json
from pathlib import Path
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
compose=['docker','compose','--project-name','search-pilot-20261009-pilot','--env-file','/home/babi/.cache/search-platform-pilot/20261009-pilot/pilot.env','-f','compose.yaml','-f','compose.pilot.yaml','-f','compose.performance.yaml','-f','/tmp/focused-v48-runtime.yaml','--profile','pilot','--profile','ingestion']
with (E/'v48-proof-encoding-diagnostic-retry.log').open('x') as f:
 result=subprocess.run(compose+['run','--rm','--no-deps','-T','-e','PILOT_EVIDENCE_ROOT=/evidence/focused-paired-v48/remediation','pilot-driver','python','-'],input='import sys;sys.path.insert(0,"/pilot")\n'+Path('/tmp/focused-encoding-diagnostic.py').read_text(),text=True,cwd=root,stdout=f,stderr=subprocess.STDOUT)
print(result.returncode)
