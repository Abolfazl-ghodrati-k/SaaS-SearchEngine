import ast,hashlib,json,subprocess,time
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');e=root/'docs/p1/performance-evidence/20261012-focused'
prior=e/'v47-isolated-regression-execution.json'
while True:
 try:
  q=json.loads(prior.read_text());break
 except (FileNotFoundError,json.JSONDecodeError):time.sleep(2)
assert q.get('focused_exit')!=0 and q.get('owned_services_restored') is True and 'supervisor_error' not in q
assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==h for n,h in q['source_sha256'].items())
p=root/'tests/test_batched_catalog_proofs.py';s=p.read_text();old='        if packed == "mixed":\n            rows[0] = compact(expected[0], retain_witness=False)\n';assert s.count(old)==1
new=old+'            expected[0] = {key: value for key, value in expected[0].items() if key != "_catalog_witness"}\n';p.write_text(s.replace(old,new))
# Formatting only the corrected test before freezing the next immutable image.
subprocess.run(['docker','run','--rm','--network','none','-v',str(root)+':/workspace','--workdir','/workspace','search-platform-dev:focused-v47','ruff','format','tests/test_batched_catalog_proofs.py'],check=True)
manifest={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ('src','tests','migrations') for p in sorted((root/top).rglob('*.py'))}
assert {n for n in set(manifest)|set(q['source_sha256']) if manifest.get(n)!=q['source_sha256'].get(n)}=={'tests/test_batched_catalog_proofs.py'}
(e/'v48-image-core-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
build='FROM search-platform-dev:focused-v47\nCOPY tests /app/tests\n'
with (e/'v48-offline-image-build.log').open('w') as f:
 subprocess.run(['docker','build','--network','none','--pull=false','-t','search-platform-dev:focused-v48','-f','-','.'],input=build,text=True,cwd=root,stdout=f,stderr=subprocess.STDOUT,check=True)
image=subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v48','--format','{{.Id}}'],text=True).strip()
code="import hashlib,json;from pathlib import Path;r=Path('/app');print(json.dumps({str(p.relative_to(r)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ('src','tests','migrations') for p in sorted((r/top).rglob('*.py'))}))"
assert json.loads(subprocess.check_output(['docker','run','--rm','--network','none',image,'python','-c',code],text=True))==manifest
(e/'v48-offline-image-build.json').write_text(json.dumps({'image':image,'core_files':len(manifest),'scope':'Only test oracle corrected versus v47; production code unchanged. All original failure records retained.'},indent=2)+'\n')
for name in ('focused-suite','focused-rollout','focused-paired','focused-after-regression','focused-results','focused-after-paired'):
 p=Path('/tmp')/(name+'-v48.py');assert not p.exists();s=(Path('/tmp')/(name+'-v47.py')).read_text().replace('v47','v48')
 if name=='focused-suite':
  module=ast.parse(s);node=next(n for n in ast.walk(module) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='focused' for t in n.targets));old=ast.literal_eval(node.value)
  prefix=old[:old.index(' tests/test_index_scheduling.py')].replace('pytest -q ','pytest -q --maxfail=1 ')
  focused=prefix+' tests/test_search_scheduling.py tests/test_batched_catalog_proofs.py tests/test_packed_cursor_proofs.py tests/test_scalable_profile_search.py tests/test_http_telemetry.py tests/test_distributed_search_admission.py tests/test_exact_spool_codec.py tests/test_json_evidence_equality.py tests/test_rich_envelope_types.py'
  lines=s.splitlines();lines[node.lineno-1]=' '*node.col_offset+'focused='+repr(focused);s='\n'.join(lines)+'\n'
 p.write_text(s);compile(s,str(p),'exec')
p=Path('/tmp/focused-v48-qualification-tests.yaml');assert not p.exists();p.write_text(Path('/tmp/focused-v47-qualification-tests.yaml').read_text().replace('v47','v48'))
target=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v48/remediation';assert not target.exists();target.mkdir(parents=True);(target/'targets.json').write_bytes((root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v47/remediation/targets.json').read_bytes())
d=e/'v48-supervisor-sources';d.mkdir();names=['focused-'+n+'-v48.py' for n in ('suite','rollout','paired','after-regression','results','after-paired')]+['focused-v48-qualification-tests.yaml','focused-continue-v48-after-v47.py'];hashes={}
for name in names:
 raw=(Path('/tmp')/name).read_bytes();(d/name).write_bytes(raw);hashes[name]=hashlib.sha256(raw).hexdigest()
(d/'manifest.json').write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'sha256':hashes},indent=2)+'\n')
with (e/'EXPERIMENTS.md').open('a') as f:f.write('\n\n'+datetime.now(timezone.utc).isoformat()+' — v47 focus failed mixed-current and mixed-ignored_catalog_field assertions because the test expected a private _catalog_witness on a row deliberately converted to original compact format. Actual restored public/evidence fields remain unchanged; absence of that private hint is expected. Raw failures retained; v47 full/rollout blocked. v48 corrects only that test reference, removes the private hint from expected compact row, leaves all production code identical, and freezes a new immutable image. Focus now starts with the scheduling/mixed-proof tests, then relevant admission/cursor/JSON cases and still requires complete isolated suite/resource audit/restoration before rollout.\n')
# Dispatch the already authorized dependent stages; each retains its own final log.
children=[]
for script,log in (('focused-after-regression-v48.py','v48-qualified-followup-supervisor.log'),('focused-after-paired-v48.py','v48-paired-reduction-supervisor.log')):
 with (e/log).open('w') as f:children.append(subprocess.Popen(['python3',str(Path('/tmp')/script)],cwd=root,stdout=f,stderr=subprocess.STDOUT))
print(json.dumps({'image':image,'production_unchanged_from_v47':True,'controllers':[c.pid for c in children]}),flush=True)
with (e/'v48-full-qualification-supervisor.log').open('w') as f:x=subprocess.run(['python3','/tmp/focused-suite-v48.py'],cwd=root,stdout=f,stderr=subprocess.STDOUT)
assert x.returncode==0
