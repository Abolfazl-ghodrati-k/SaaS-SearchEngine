import json,subprocess,hashlib,gzip,re
from pathlib import Path
p=Path('docs/architecture/kafka-search-migration/evidence/phase-3.6'); root=Path.cwd(); manifest=json.loads((p.parent/'phase-3.5/final-facet-snapshot-source-manifest.json').read_text()); baseline='6d0ed082dbf92b2a28f4002b56a7d06cc4c83c67'
image='sha256:c5960194e50019423178c20cf6afe68f514ae607b741126cac9c5180604f347e'
code="import pathlib,hashlib,json,importlib.metadata;print(json.dumps({'manifest':{p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in "+repr(list(manifest))+"},'versions':{p:importlib.metadata.version(p) for p in ['sqlalchemy','psycopg','pydantic','httpx','uvicorn']}}))"
r=subprocess.check_output(['docker','run','--rm','--network','none',image,'python','-c',code],text=True); actual=json.loads(r);assert actual['manifest']==manifest
committed={f:hashlib.sha256(subprocess.check_output(['git','show',baseline+':'+f])).hexdigest() for f in manifest};assert committed==manifest
before=json.loads((p/'before-postgres.json').read_text());after=json.loads((p/'final-postgres.json').read_text()); keys=['catalog','outbox','fanout','index_work','transport','compilations','revisions','generations'];assert all(before[k]==after[k] for k in keys)
protected=['fsync','synchronous_commit','full_page_writes','wal_sync_method','max_connections'];assert all(before['settings'][k]==after['settings'][k] for k in protected);assert after['schema']=='0083' and after['sessions']==after['leases']==0;assert all(r['rls'] and r['forced'] for r in after['forced_rls'])
running=subprocess.check_output(['docker','ps','--format','{{.Names}}'],text=True).splitlines();assert set(running)=={'search-pilot-20261009-pilot-'+s+'-1' for s in ('postgres','opensearch','kafka')}
private=Path.home()/'.cache/search-platform-pilot/20261009-pilot/pilot.env'; secrets=[]
for line in private.read_text().splitlines():
 key,sep,value=line.partition('=');value=value.strip().strip('\"\'')
 if sep and any(k in key for k in ('PASSWORD','SIGNING_KEY','TOKEN','SECRET')) and len(value)>=12:secrets.append(value.encode())
findings=[]
for f in p.rglob('*'):
 if not f.is_file():continue
 raw=f.read_bytes();raw=gzip.decompress(raw) if f.suffix=='.gz' else raw
 if any(s in raw for s in secrets) or (b'-----BEGIN '+b'PRIVATE KEY-----') in raw or re.search(rb'eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}',raw):findings.append(str(f))
assert not findings,findings
inherited=json.loads((p/'starting-inventory.json').read_text()); mutable={'docs/architecture/kafka-search-migration/TASKS.md','docs/architecture/kafka-search-migration/PROGRESS.md'}; changed=[r['path'] for r in inherited['files'] if r['path'] not in mutable and hashlib.sha256(Path(r['path']).read_bytes()).hexdigest()!=r['sha256']];assert not changed
report={'passed':True,'checkpoint':baseline,'rebuilt_image':image,'rebuilt_manifest_matches_selected_image':True,'committed_manifest_matches_selected_image':True,'manifest_paths':len(manifest),'versions':actual['versions'],'private_value_scan_findings':findings,'preserved_inventory_keys':keys,'protected_settings_unchanged':protected,'database_schema':after['schema'],'sessions':after['sessions'],'leases':after['leases'],'forced_rls_tables':len(after['forced_rls']),'running':running,'inherited_bytes_preserved_except_appended_ledgers':True,'open_client_transactions':[a for a in after['activity'] or [] if a['backend_type']=='client backend' and a['xact_start'] is not None]}
health=subprocess.check_output(['docker','inspect','--format','{{.Name}} {{.State.Health.Status}}',*running],text=True).splitlines(); assert all(row.endswith(' healthy') for row in health); report['final_container_health']=health
assert not report['open_client_transactions'];(p/'final-verification.json').write_text(json.dumps(report,indent=2)+'\n'); print(json.dumps(report,indent=2))
