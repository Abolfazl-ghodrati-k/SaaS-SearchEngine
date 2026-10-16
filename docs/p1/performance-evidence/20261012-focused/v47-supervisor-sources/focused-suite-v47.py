"""Frozen focused/full qualification on fresh owned dependency volumes."""
import hashlib,json,subprocess,time
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine'); evidence=root/'docs/p1/performance-evidence/20261012-focused'
owner=json.loads(Path('/home/babi/.cache/search-platform-pilot/20261009-pilot/owner.json').read_text()); assert owner['repository']==str(root) and owner['project']=='search-pilot-20261009-pilot'
project=owner['project']; test_project='search-focused-v47-qualification'
names=[project+'-'+n for n in ['worker-1','indexer-1','indexer-2','reconciler-1','snapshot-applier-1','ingestion-worker-1','scalable-api','postgres-1','opensearch-1']]
old_tests=['search-platform-test-postgres-1','search-platform-test-opensearch-1']; new_tests=[test_project+'-test-postgres-1',test_project+'-test-opensearch-1']
compose=['docker','compose','--project-name',test_project,'--env-file','.env.example','-f','compose.yaml','-f','/tmp/focused-v47-qualification-tests.yaml','--profile','test']
label='v47-isolated-regression'; assert not (evidence/(label+'-execution.json')).exists()
assert not subprocess.check_output(['docker','ps','-aq','--filter','label=com.docker.compose.project='+test_project],text=True).strip()
assert not subprocess.check_output(['docker','volume','ls','-q','--filter','label=com.docker.compose.project='+test_project],text=True).strip()
record={'began_utc':datetime.now(timezone.utc).isoformat(),'scope':'Frozen candidate; serial focused then full suite on NEW dedicated PostgreSQL/OpenSearch volumes and network, same pinned versions/configuration/512MiB engine heap and dependency caps. All owned pilot services and legacy test dependencies stop during qualification; original volumes remain preserved. Not search performance qualification.','test_project':test_project,'source_sha256':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for top in ['src','tests','migrations'] for p in sorted((root/top).rglob('*.py'))}}
assert json.loads((evidence/'v47-image-core-manifest.json').read_text())==record['source_sha256']
def inspect(items):
 rows=json.loads(subprocess.check_output(['docker','inspect',*items],text=True))
 return [{'name':r['Name'],'id':r['Id'],'image':r['Image'],'nano_cpus':r['HostConfig']['NanoCpus'],'memory':r['HostConfig']['Memory'],'state':r['State']['Status'],'paused':r['State']['Paused']} for r in rows]
record['pilot_before']=inspect(names); record['legacy_test_before']=inspect(old_tests)
assert all(r['state']=='running' and not r['paused'] for r in record['pilot_before']+record['legacy_test_before'])
record['supervisor_sha256']=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
record['configuration_sha256']={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in ('compose.yaml','infrastructure/postgres/init.sh')}
record['image']=subprocess.check_output(['docker','image','inspect','search-platform-dev:focused-v47','--format','{{.Id}}'],text=True).strip()
(evidence/(label+'-provenance.json')).write_text(json.dumps(record,indent=2)+'\n')
def run(args,name):
 with (evidence/name).open('w') as f:
  result=subprocess.run(args,cwd=root,stdout=f,stderr=subprocess.STDOUT)
 return result.returncode
start=time.perf_counter(); monitor=None; dependencies_created=False
try:
 subprocess.run(['docker','stop','-t','60',*names[:7]],check=True,stdout=subprocess.DEVNULL)
 subprocess.run(['docker','stop','-t','60',*names[7:],*old_tests],check=True,stdout=subprocess.DEVNULL)
 record['dependency_start_exit']=run(compose+['up','-d','--no-deps','--no-build','--pull','never','test-postgres','test-opensearch'],label+'-dependency-start.log'); assert record['dependency_start_exit']==0
 dependencies_created=True
 monitor=subprocess.Popen(['python3',str(root/'qualification/pilot/capture.py'),test_project,str(evidence/(label+'-resources.jsonl')),'--seconds','7200'],cwd=root,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 deadline=time.monotonic()+300
 while any(subprocess.check_output(['docker','inspect',n,'--format','{{.State.Health.Status}}'],text=True).strip()!='healthy' for n in new_tests):
  assert time.monotonic()<deadline,'Fresh dependencies did not become healthy'
  time.sleep(2)
 record['test_dependencies']=inspect(new_tests)
 assert all(r['nano_cpus']==0 and r['memory']==0 for r in record['test_dependencies'])
 assert [r['image'] for r in record['test_dependencies']]==[r['image'] for r in record['legacy_test_before']]
 os_runtime=json.loads(subprocess.check_output(['docker','inspect',new_tests[1]],text=True))[0]
 record['engine_heap']=next(v for v in os_runtime['Config']['Env'] if v.startswith('OPENSEARCH_JAVA_OPTS='))
 assert record['engine_heap']=='OPENSEARCH_JAVA_OPTS=-Xms512m -Xmx512m'
 record['migration_exit']=run(compose+['run','--rm','--no-deps','test-migrate'],'migration-0071-fresh-test-v47.log'); assert record['migration_exit']==0
 focused='ruff format --check src tests migrations && ruff check src tests migrations && mypy && pytest -q -p no:cacheprovider --log-file=/evidence/v47-focused-engine-http.log --log-file-level=INFO tests/test_index_scheduling.py tests/test_indexing.py tests/test_fixture_lifecycle.py tests/test_generation_rebuild.py tests/test_visibility.py tests/test_capability_parity.py::test_real_analyzer_unicode_behavior tests/test_profile_search.py::test_parallel_cursor_replay_keeps_one_session tests/test_uncertain_index_create.py tests/test_generation_cleanup.py tests/test_generation_abandonment.py tests/test_reconciliation.py tests/test_reconciliation_failure_migration.py tests/test_packed_cursor_proofs.py tests/test_batched_catalog_proofs.py tests/test_scalable_profile_search.py tests/test_http_telemetry.py tests/test_search_scheduling.py'
 record['focused_exit']=run(compose+['run','--rm','--no-deps','tests','sh','-c',focused],label+'-focused.log')
 (evidence/(label+'-focus-execution.json')).write_text(json.dumps(record,indent=2)+'\n')
 if record['focused_exit']==0:
  record['full_exit']=run(compose+['run','--rm','--no-deps','tests','pytest','-q','-p','no:cacheprovider','--log-file=/evidence/v47-full-engine-http.log','--log-file-level=INFO'],label+'-full.log')
except BaseException as exc:
 record['supervisor_error']={'type':type(exc).__name__,'message':str(exc)[:1000]}
 raise
finally:
 try:
  if monitor: monitor.terminate(); monitor.wait(timeout=15)
  owned_dependencies=[n for n in new_tests if subprocess.run(['docker','inspect',n],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0]
  for name in owned_dependencies:
   record['log_exit_'+name]=run(['docker','logs','--timestamps',name],label+'-'+name+'-server.log')
  if owned_dependencies:
   record['test_dependencies_after']=inspect(owned_dependencies)
   subprocess.run(['docker','stop','-t','60',*owned_dependencies],check=True,stdout=subprocess.DEVNULL)
 except BaseException as exc:
  record['supervisor_error']={'type':type(exc).__name__,'message':str(exc)[:1000],'phase':'new dependency finalization'}
 finally:
  try:
   subprocess.run(['docker','start',*old_tests,*names[7:]],check=True,stdout=subprocess.DEVNULL)
   restoration_deadline=time.monotonic()+300
   while any(subprocess.check_output(['docker','inspect',n,'--format','{{.State.Health.Status}}'],text=True).strip()!='healthy' for n in names[7:]):
    assert time.monotonic()<restoration_deadline,'Pilot dependencies failed readiness before consumer restoration'
    time.sleep(2)
   subprocess.run(['docker','start',*names[:7]],check=True,stdout=subprocess.DEVNULL)
   assert inspect(names)==record['pilot_before']
   assert inspect(old_tests)==record['legacy_test_before']
   record['owned_services_restored']=True
  except BaseException as exc:
   record['supervisor_error']={'type':type(exc).__name__,'message':str(exc)[:1000],'phase':'legacy restoration'}
  record.update(finished_utc=datetime.now(timezone.utc).isoformat(),elapsed_seconds=time.perf_counter()-start)
  (evidence/(label+'-execution.json')).write_text(json.dumps(record,indent=2)+'\n')
  print(json.dumps({k:v for k,v in record.items() if k not in ('source_sha256','pilot_before','legacy_test_before','test_dependencies','test_dependencies_after')}),flush=True)
