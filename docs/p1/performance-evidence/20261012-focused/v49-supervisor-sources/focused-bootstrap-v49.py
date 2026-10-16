import ast,hashlib,json,subprocess
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
old=json.loads((E/'v48-image-core-manifest.json').read_text())
manifest={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ('src','tests','migrations') for p in sorted((root/top).rglob('*.py'))}
changed={n for n in set(manifest)|set(old) if manifest.get(n)!=old.get(n)}
assert changed=={'src/search_platform/search/exact_snapshot.py','src/search_platform/search/scalable.py','tests/test_packed_cursor_proofs.py','tests/test_batched_catalog_proofs.py'},changed
(E/'v49-image-core-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
with (E/'v49-offline-image-build.log').open('x') as f:
 subprocess.run(['docker','build','--network','none','--pull=false','-t','search-platform-dev:focused-v49','-f','-','.'],input='FROM search-platform-dev:focused-v48\nCOPY src /app/src\nCOPY tests /app/tests\n',text=True,cwd=root,stdout=f,stderr=subprocess.STDOUT,check=True)
image=subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v49','--format','{{.Id}}'],text=True).strip()
code="import hashlib,json;from pathlib import Path;r=Path('/app');print(json.dumps({str(p.relative_to(r)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ('src','tests','migrations') for p in sorted((r/top).rglob('*.py'))}))"
assert json.loads(subprocess.check_output(['docker','run','--rm','--network','none',image,'python','-c',code],text=True))==manifest
(E/'v49-offline-image-build.json').write_text(json.dumps({'image':image,'core_files':len(manifest),'changed_from_v48':sorted(changed),'at':datetime.now(timezone.utc).isoformat()},indent=2)+'\n')
for name in ('focused-suite','focused-rollout','focused-after-regression','focused-results','focused-after-paired'):
 path=Path('/tmp')/(name+'-v49.py');assert not path.exists();s=(Path('/tmp')/(name+'-v48.py')).read_text().replace('v48','v49')
 if name=='focused-rollout':s=s.replace('/tmp/focused-v46-runtime.yaml','/tmp/focused-v48-runtime.yaml')
 path.write_text(s);compile(s,str(path),'exec')
# Paired controller reuses BOTH fully public v48 cohorts with fresh independent audits.
s=Path('/tmp/focused-paired-v48.py').read_text().replace('v48','v49')
s=s.replace("baseline_qualification=json.loads((evidence/'v46-isolated-regression-execution.json').read_text())","baseline_qualification=json.loads((evidence/'v48-isolated-regression-execution.json').read_text())")
s=s.replace("'search-platform-dev:focused-v46'","'search-platform-dev:focused-v48'")
s=s.replace("{'src/search_platform/search/api.py','src/search_platform/search/admission.py','src/search_platform/search/scheduling.py','src/search_platform/search/exact_snapshot.py'}","{'src/search_platform/search/scalable.py','src/search_platform/search/exact_snapshot.py'}")
s=s.replace('wholequalifiedv46','wholequalifiedv48').replace('complete immutable qualified v46','complete immutable qualified v48').replace('Fresh public500 tenants; fully ingested retained v46 5K tenants are reused','Fully ingested retained v48 500 and5K tenants are reused').replace('This measures bounded pre-checkout scheduling and private-cache encoding together','This measures bounded raw JSON witness encoding versus packed encoding')
a=s.index(" driver('focused_prepare.py'");b=s.index("  driver('scalability_converge.py'",a)
s=s[:a]+''' for count in (500,5000):
  retained_root=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v48/remediation'
  retained_path=retained_root/('state-s500-finished.json' if count==500 else 'state.json')
  previous_audit=retained_root/('focused-membership-paired-s'+str(count)+'-v48.json')
  assert json.loads(previous_audit.read_text())['qualified'] is True
  reused=json.loads(retained_path.read_text())
  assert reused['catalog_stage_count']==count and all(len(c['expected'])==count for c in reused['customers'])
  reused['qualification_reuse']={'source':str(retained_path),'source_sha256':hashlib.sha256(retained_path.read_bytes()).hexdigest(),'prior_audit_sha256':hashlib.sha256(previous_audit.read_bytes()).hexdigest(),'scope':'Existing fully public synthetic cohort reused identically by both sides with new independent audit, no ingestion/mutation.'}
  paired_root=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation'
  (paired_root/'state.json').write_text(json.dumps(reused,indent=2)+'\\n')
  (paired_root/('state-s'+str(count)+'-reused.json')).write_text(json.dumps(reused,indent=2)+'\\n')
'''+s[b:]
p=Path('/tmp/focused-paired-v49.py');p.write_text(s);compile(s,str(p),'exec')
p=Path('/tmp/focused-v49-qualification-tests.yaml');p.write_text(Path('/tmp/focused-v48-qualification-tests.yaml').read_text().replace('v48','v49'))
target=root/'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49/remediation';target.mkdir(parents=True)
d=E/'v49-supervisor-sources';d.mkdir();names=['focused-'+n+'-v49.py' for n in ('suite','rollout','paired','after-regression','results','after-paired')]+['focused-v49-qualification-tests.yaml','focused-bootstrap-v49.py','focused-encoding-diagnostic.py','run-focused-encoding-diagnostic.py','focused-profile-v48.py'];hashes={}
for name in names:
 raw=(Path('/tmp')/name).read_bytes();(d/name).write_bytes(raw);hashes[name]=hashlib.sha256(raw).hexdigest()
(d/'manifest.json').write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'sha256':hashes},indent=2)+'\n')
with (E/'EXPERIMENTS.md').open('a') as f:f.write('''\n\n2026-10-16 — v49 candidate follows actual v48 CPU/encoding diagnostics. v48 CPU diagnostic completed and exactly restored six workers; direct synchronous profiles are overhead-bearing and exclude HTTP/admission. Captured500 actual verified candidates in a separate codec diagnostic: at4threads packed median806.65ms versus rawJSON503.30ms, accountedbytes1,974,036→2,795,526. Driver cap1CPU retained; these component results do not qualify search performance or prove a unique scheduler/GIL mechanism. Raw format selected over base64 because it reserves fewer bytes. v49 stores optional bounded JSON text with SHA256 of exact UTF8 bytes, avoiding per-row compression/base64; all legacy plain and zlib formats readable. Original4096 decodedbyte/8KiBproof bounds unchanged. Oversized raw proof tries existing compressed form, and existing whole-query compact fallback/combined spool/snapshot budgets remain. Fresh authority functions and strict full-reconstruction comparisons unchanged. Corrupt/ambiguous/oversized/nonfinite payloads fail. New raw and mixedraw DB proof matrix covers current/offpage dependency/rawmetadata/ignoredfield/source/forgedfields. Offline32codec/spool tests pass; initial boundary test3600bytes stillfitraw, correctedfixture3800bytes exercisesactual compressedfallback. Lint/strictmypy130 passed before immutable freeze. Full qualification plus twelve paired profiles planned against complete qualifiedv48, reusing BOTH publicly ingested and independently auditedv48 cohorts with new membership audits and explicit state/audit provenance. No fresh ingestion campaign.\n''')
children=[]
for script,log in (('focused-after-regression-v49.py','v49-qualified-followup-supervisor.log'),('focused-after-paired-v49.py','v49-paired-reduction-supervisor.log')):
 with (E/log).open('x') as f:children.append(subprocess.Popen(['python3',str(Path('/tmp')/script)],cwd=root,stdout=f,stderr=subprocess.STDOUT))
print(json.dumps({'image':image,'core_files':len(manifest),'followup_pids':[c.pid for c in children]}),flush=True)
with (E/'v49-full-qualification-supervisor.log').open('x') as f:r=subprocess.run(['python3','/tmp/focused-suite-v49.py'],cwd=root,stdout=f,stderr=subprocess.STDOUT)
assert r.returncode==0
