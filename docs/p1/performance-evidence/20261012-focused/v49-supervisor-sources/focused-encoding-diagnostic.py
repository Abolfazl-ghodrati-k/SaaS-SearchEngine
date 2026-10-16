import json,hashlib,time,statistics,math,base64
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from common import ROOT,load_state,token,save
from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search import scalable
from search_platform.search.exact_snapshot import compact,release,decode,BASE,MAX_RICH_BYTES
from search_platform.search.profile import _same_json
from search_platform.indexing.document import canonical_json
from search_platform.tenancy.authentication import verify_bearer
from pydantic_core import to_json,from_json
output='proof-encoding-diagnostic-v48.json'; assert not (ROOT/output).exists()
s=Settings(search_scalable_enabled=True); customer=load_state()['customers'][0]; claims=verify_bearer('Bearer '+token(customer),s)
engine=build_engine(s); adapter=OpenSearch(s); hits=[]; orig=scalable.Spool.append; cursor=None

def capture(self,hit):
 if len(hits)<500: hits.append(hit)
 return orig(self,hit)
scalable.Spool.append=capture
try:
 response=scalable.run(engine,adapter,s,claims,ProfileSearchRequest(q='کالای نمونه آزمونرتبه افزوده A55',size=20))
 cursor=response.next_cursor
 assert response.item_total==5000 and len(hits)==500
finally:
 scalable.Spool.append=orig
 if cursor:release(engine,claims,decode(cursor,s)[0])
 adapter.close();engine.dispose()

def raw(hit):
 fields={k:v for k,v in hit.items() if k not in BASE and k!='_catalog_witness'}; encoded=to_json(fields,inf_nan_mode='constants')
 result={k:v for k,v in hit.items() if k in BASE}
 if len(encoded)>MAX_RICH_BYTES:return compact(hit,retain_witness=False)
 result.update(rich_fields_json=encoded.decode(),rich_digest=hashlib.sha256(encoded).hexdigest(),catalog_witness=hit['_catalog_witness'])
 if len(canonical_json(result).encode())*2>8192:return compact(hit,retain_witness=False)
 return result

def raw_b64(hit):
 fields={k:v for k,v in hit.items() if k not in BASE and k!='_catalog_witness'}; encoded=to_json(fields,inf_nan_mode='constants')
 result={k:v for k,v in hit.items() if k in BASE}
 if len(encoded)>MAX_RICH_BYTES:return compact(hit,retain_witness=False)
 result.update(rich_fields_json_b64=base64.b64encode(encoded).decode(),rich_digest=hashlib.sha256(encoded).hexdigest(),catalog_witness=hit['_catalog_witness'])
 if len(canonical_json(result).encode())*2>8192:return compact(hit,retain_witness=False)
 return result

def current(hit):return compact(hit,pack_fields=True)

def run(codec):
 proofs=[codec(h) for h in hits]
 # Match current preparation, accounting and persistence serialization passes.
 data=[canonical_json(p).encode() for p in proofs]
 parsed=[from_json(p) for p in data]
 count=sum(len(canonical_json(p).encode())*2+512 for p in parsed)
 for i in range(0,len(parsed),100): canonical_json([{'ordinal':j+i,'item_id':p['item_id'],'proof':p} for j,p in enumerate(parsed[i:i+100])])
 return count
record={'scope':'Codec diagnostic on500 actual verified pilot candidates; excludes HTTP/DB/engine, no performance acceptance substitution','candidates':len(hits),'payload_sha256':hashlib.sha256(to_json(hits)).hexdigest(),'results':[]}
for threads in (1,4):
 for name,codec in [('packed',current),('raw_json',raw),('raw_base64',raw_b64)]:
  samples=[]; sizes=[]
  for repeat in range(3):
   barrier=Barrier(threads)
   def worker():
    barrier.wait();start=time.perf_counter();size=run(codec);return (time.perf_counter()-start)*1000,size
   with ThreadPoolExecutor(max_workers=threads) as executor: result=list(executor.map(lambda _:worker(),range(threads)))
   samples.extend(t for t,n in result);sizes.extend(n for t,n in result)
  record['results'].append({'threads':threads,'mode':name,'samples_ms':samples,'median_ms':statistics.median(samples),'accounted_bytes':sizes[0],'identical_size':len(set(sizes))==1})
save(output,record); print(json.dumps(record))
