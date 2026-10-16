"""Read-only nested catalog proof plan diagnostic; not HTTP qualification."""
import sys,json,hashlib,time,statistics,ast
from pathlib import Path
sys.path.insert(0,'/pilot')
from common import ROOT,load_state,admin_engine,save
from sqlalchemy import text
name='catalog-proof-plans-after-v49.json';assert not (ROOT/name).exists()
source=Path('/app/migrations/versions/0064_batched_catalog_candidate_proofs.py')
tree=ast.parse(source.read_text());node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='upgrade')
sql=next(ast.literal_eval(n.args[0]) for n in ast.walk(node) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='execute')
query=sql.split('RETURN QUERY',1)[1].rsplit(';',1)[0].replace('p_tenant',':tenant').replace('p_items','CAST(:items AS text[])')
# The last delimiter belongs to END $$, remove it explicitly.
query=query.split(';\n      END $$',1)[0].strip().rstrip(';')
assert query.startswith('WITH wanted') and query.endswith('o.item_id=w.item_id')
oldjoin="""FROM dependencies d LEFT JOIN platform.catalog_identity c
            ON c.tenant_id=:tenant AND c.entity_type=d.value->>'type' AND c.entity_id=d.value->>'id'"""
newjoin="""FROM dependencies d LEFT JOIN LATERAL (
          SELECT c.* FROM platform.catalog_identity c
          WHERE c.tenant_id=:tenant AND c.entity_type=d.value->>'type'
            AND c.entity_id=d.value->>'id' OFFSET 0) c ON true"""
assert query.count(oldjoin)==1
variants={'original_body':query,'dependency_index_probe':query.replace(oldjoin,newjoin),'dependency_probe_bucket':query.replace(oldjoin,newjoin).replace('WHERE c.tenant_id=:tenant AND c.item_id=','WHERE c.placement_bucket=:bucket AND c.tenant_id=:tenant AND c.item_id=')}
engine=admin_engine();report={'scope':'Read-only, same RR snapshot and exact SECURITY DEFINER owner; 100 actual current identities. Raw nested query plans are diagnostic and do not qualify HTTP; dependency lateral probe is not a production change.','function_source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'variants':variants,'tenants':[]}
try:
 for customer in load_state()['customers']:
  assert customer['tenant'].startswith('pilot-focused-20261015-')
  with engine.connect().execution_options(isolation_level='REPEATABLE READ') as c,c.begin():
   c.execute(text('SET TRANSACTION READ ONLY'));c.execute(text("SET LOCAL statement_timeout='15s'"))
   assert c.execute(text('SELECT platform.authenticate_source_context(:t,:s,:p,:v)'),{'t':customer['tenant'],'s':customer['source'],'p':customer['principal'],'v':customer['credential_version']}).scalar_one()
   assert c.execute(text("SELECT pg_get_userbyid(proowner)=current_user FROM pg_proc WHERE oid='platform.catalog_candidate_payloads(text,text[])'::regprocedure")).scalar_one()
   params={'tenant':customer['tenant'],'bucket':c.execute(text('SELECT placement_bucket FROM platform.tenant WHERE tenant_id=:t'),{'t':customer['tenant']}).scalar_one(),'items':sorted(customer['expected'])[:100]}
   expected=[dict(r) for r in c.execute(text('SELECT * FROM platform.catalog_candidate_payloads(:tenant,CAST(:items AS text[]))'),params).mappings()]
   assert len(expected)==100
   expected=sorted(expected,key=lambda r:r['item_id'])
   result={'tenant':customer['tenant'],'input_count':100,'returned_count':len(expected),'plans':{}}
   for label,statement in variants.items():
    observed=sorted([dict(r) for r in c.execute(text(statement),params).mappings()],key=lambda r:r['item_id'])
    assert observed==expected,(label,'proof mismatch')
    durations=[]
    for _ in range(6):
     began=time.perf_counter();rows=c.execute(text(statement),params).mappings().all();durations.append(1000*(time.perf_counter()-began));assert len(rows)==100
    plan=c.execute(text('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+statement),params).scalar_one()
    result['plans'][label]={'typed_rows_equal':True,'client_samples_ms':durations,'client_median_ms':statistics.median(durations),'plan':plan}
   report['tenants'].append(result);save(name,report)
finally:engine.dispose()
print({r['tenant']:{k:{'median_ms':v['client_median_ms'],'plan_ms':v['plan'][0]['Execution Time']} for k,v in r['plans'].items()} for r in report['tenants']},flush=True)
