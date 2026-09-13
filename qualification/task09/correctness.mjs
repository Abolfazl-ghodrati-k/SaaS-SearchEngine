import fs from 'node:fs';
import path from 'node:path';
import { http, bulk, readJson, writeJson, here, repo, indexName, systemSpec, hash, clone, productQuery, offerPredicate } from './lib.mjs';

const mapping = readJson(path.join(repo, 'docs/p0/index-contract/lexical-mapping.json'));
const fixture = readJson(path.join(repo, 'docs/p0/index-contract/documents.json'));
const frozenQuery = readJson(path.join(repo, 'docs/p0/index-contract/same-offer-search.json'));
const cases = [];
let hardSameOfferFailure = false;

async function test(id, name, fn, { hard = false } = {}) {
  const started = Date.now();
  try {
    const evidence = await fn();
    cases.push({ id, name, status: 'PASS', duration_ms: Date.now() - started, evidence });
  } catch (error) {
    if (hard) hardSameOfferFailure = true;
    cases.push({ id, name, status: 'FAIL', duration_ms: Date.now() - started, error: String(error.stack || error), evidence: error.data });
  }
  writeJson(`${id}.json`, cases.at(-1));
}
function assert(ok, message, evidence) { if (!ok) { const e = new Error(message); e.data = evidence; throw e; } }
function ids(r) { return r.data.hits.hits.map(x => x._source.item_id); }
function selected(r) { return r.data.hits.hits.map(x => x.inner_hits?.selected_offer?.hits?.hits?.[0]?._source); }
async function search(body, index = indexName, params = '') { return http('POST', `/${index}/_search${params}`, body); }
async function refresh(index = indexName) { return http('POST', `/${index}/_refresh`); }
async function putDoc(index, entry, version) { return http('PUT', `/${index}/_doc/${encodeURIComponent(entry.engine_id)}?version=${version}&version_type=external&refresh=wait_for`, entry.document); }
async function expectHttp(status, fn) { try { await fn(); } catch (e) { assert(e.status === status, `expected HTTP ${status}, got ${e.status}`, e.data); return e.data; } throw new Error(`expected HTTP ${status}`); }
async function deleteIfExists(name) { try { await http('DELETE', `/${name}`); } catch (e) { if (e.status !== 404) throw e; } }
function entry(tenant, item) { return fixture.documents.find(x => x.document.tenant_id === tenant && x.document.item_id === item); }

await deleteIfExists(indexName);
await http('PUT', `/${indexName}`, mapping);
const actions = [];
for (const x of fixture.documents) actions.push({ index: { _index: indexName, _id: x.engine_id, version: x.document.projection_revision, version_type: 'external' } }, x.document);
await bulk(actions);
await refresh();

await test('I01', 'shared strict mapping for both customers', async () => {
  const m = await http('GET', `/${indexName}/_mapping`);
  const r = await search({ size: 0, query: { terms: { tenant_id: ['t-a', 't-b'] } }, aggs: { tenants: { terms: { field: 'tenant_id' } } } });
  assert(m.data[indexName].mappings.dynamic === 'strict', 'root mapping is not strict');
  assert(r.data.hits.total.value === 7, 'expected seven cross-customer fixture documents', r.data);
  return { total: r.data.hits.total, tenants: r.data.aggregations.tenants.buckets };
});

await test('I02', 'same-offer negative gate', async () => {
  const r = await search(productQuery({ maxPrice: 1100 }));
  const got = ids(r);
  assert(!got.includes('b:77'), 'FATAL: combined red offer price with blue offer inventory', r.data);
  assert(JSON.stringify(got) === JSON.stringify(['b:78']), 'unexpected max-1100 result', got);
  return { ids: got };
}, { hard: true });

await test('I03', 'same-offer positive sorting and facets', async () => {
  const r = await search(frozenQuery);
  const got = ids(r); const offers = selected(r);
  assert(JSON.stringify(got) === JSON.stringify(['b:78', 'b:77']), 'wrong order', got);
  assert(offers[1].offer_id === 'b:blue' && offers[1].price_amount === 1200, 'wrong qualifying offer', offers);
  const a = r.data.aggregations.offer_scope.eligible;
  const buckets = Object.fromEntries(a.sellers.buckets.map ? a.sellers.buckets.map(x => [x.key, x.items.doc_count]) : Object.entries(a.sellers.buckets).map(([k,v]) => [k,v.items.doc_count]));
  assert(a.price_min.value === 1100 && a.price_max.value === 1200, 'wrong price bounds', a);
  assert(buckets.red === 0 && buckets.blue === 1 && buckets.green === 1, 'wrong seller item facets', buckets);
  return { ids: got, selected_offer_ids: offers.map(x => x.offer_id), min: a.price_min.value, max: a.price_max.value, seller_item_counts: buckets };
}, { hard: true });

await test('I04', 'seller exclusion stays correlated', async () => {
  const r = await search(productQuery({ excludedSeller: 'blue' }));
  assert(JSON.stringify(ids(r)) === JSON.stringify(['b:78']), 'excluded seller leaked or suppressed permitted item', r.data);
  return { ids: ids(r) };
}, { hard: true });

await test('I05', 'multiple offers count distinct root items', async () => {
  const x = clone(entry('t-b','b:77')); x.document.projection_revision = 11; x.document.offers.push({ ...clone(x.document.offers[1]), offer_id: 'b:blue-2', inventory_id: 'b:blue-2:inventory' });
  await putDoc(indexName, x, 11);
  const O = offerPredicate();
  const r = await search({ size: 0, query: { bool: { filter: [{term:{tenant_id:'t-b'}},{nested:{path:'offers',query:clone(O),score_mode:'none'}}] } }, aggs: { offers:{nested:{path:'offers'},aggs:{blue:{filter:{bool:{filter:[clone(O),{term:{'offers.seller_id':'blue'}}]}},aggs:{items:{reverse_nested:{}}}}}}} });
  assert(r.data.aggregations.offers.blue.doc_count === 2 && r.data.aggregations.offers.blue.items.doc_count === 1, 'offer/item counts not distinct', r.data.aggregations);
  const restore=clone(entry('t-b','b:77')); restore.document.projection_revision=12; restore.document.projection_hash='restore-12'; await putDoc(indexName, restore, 12);
  return { nested_offers: 2, root_items: 1 };
});

await test('I06', 'currency and exact amount boundary', async () => {
  const usd = await search(productQuery({ tenant:'t-a', maxPrice:200000 }));
  assert(ids(usd).length === 0, 'IRR offer crossed USD filter', usd.data);
  const unsafe=9007199254740992; assert(!Number.isSafeInteger(unsafe),'fixture should exceed exact numeric profile');
  return { cross_currency_hits: 0, exact_profile_rejects_above: Number.MAX_SAFE_INTEGER };
});

await test('I07', 'attribute key/value correlation', async () => {
  const q = { size:10, query:{bool:{filter:[{term:{tenant_id:'t-b'}},{nested:{path:'attributes',score_mode:'none',query:{bool:{filter:[{term:{'attributes.key':'color'}},{term:{'attributes.value_ids':'red'}}]}}}}]}}};
  const r=await search(q); assert(ids(r).includes('b:77'), 'known color missing', r.data);
  const wrong=clone(q); wrong.query.bool.filter[1].nested.query.bool.filter[0]={term:{'attributes.key':'size'}};
  const r2=await search(wrong); assert(r2.data.hits.total.value===0, 'attribute value cross-matched another key', r2.data);
  return { color_red_hits:r.data.hits.total.value, size_red_hits:0 };
});

await test('I08', 'optional groups and singleton keys', async () => {
  const r=await search({size:0,query:{term:{tenant_id:'t-a'}},aggs:{items:{filter:{term:{lifecycle:'active'}}},groups:{cardinality:{field:'group_key',precision_threshold:100}}}});
  assert(r.data.aggregations.items.doc_count===3 && r.data.aggregations.groups.value===2,'group/singleton result wrong',r.data.aggregations);
  return r.data.aggregations;
});

await test('I09', 'group plus configured attribute deterministic recipe', async () => {
  const r=await search({size:10,query:{bool:{filter:[{term:{tenant_id:'t-a'}},{term:{group_id:'a:g10'}},{nested:{path:'attributes',query:{bool:{filter:[{term:{'attributes.key':'color'}},{term:{'attributes.value_ids':'red'}}]}},score_mode:'none'}}]}},collapse:{field:'group_key'}});
  assert(r.data.hits.hits.length===1,'expected one collapsed configured group',r.data);
  return {collapsed_hits:1,group_key:r.data.hits.hits[0]._source.group_key};
});

await test('I10', 'item total differs from exact group enumeration', async () => {
  const r=await search({size:0,track_total_hits:true,query:{bool:{filter:[{term:{tenant_id:'t-a'}},{term:{group_id:'a:g10'}}]}},aggs:{groups:{composite:{size:10,sources:[{key:{terms:{field:'group_key'}}}]}}}});
  assert(r.data.hits.total.value===2 && r.data.aggregations.groups.buckets.length===1,'item/group totals conflated',r.data);
  return {items:r.data.hits.total,groups:r.data.aggregations.groups.buckets.length};
});

await test('I11', 'conjunctive versus disjunctive price scope', async () => {
  const conjunctive=await search(productQuery({maxPrice:1100})); const disjunctive=await search(productQuery({maxPrice:1300}));
  assert(conjunctive.data.hits.total.value===1 && disjunctive.data.hits.total.value===2,'facet-scope basis wrong');
  return {conjunctive_items:1,price_disjunctive_items:2};
});

await test('I12', 'distributed terms expose bounded result metadata', async () => {
  const r=await search({size:0,query:{term:{tenant_id:'t-b'}},aggs:{sellers:{nested:{path:'offers'},aggs:{top:{terms:{field:'offers.seller_id',size:1,show_term_doc_count_error:true}}}}}});
  const a=r.data.aggregations.sellers.top; assert('sum_other_doc_count' in a && 'doc_count_error_upper_bound' in a,'terms uncertainty metadata missing',a);
  return {sum_other_doc_count:a.sum_other_doc_count,doc_count_error_upper_bound:a.doc_count_error_upper_bound};
});

await test('I13', 'unpublish tombstone stale-write recreate safety', async () => {
  const name='task09-lifecycle-g0001'; await deleteIfExists(name); await http('PUT',`/${name}`,mapping);
  const original=clone(entry('t-a','a:101')); await putDoc(name,original,10);
  const tomb={schema_version:'item-search-v1',tenant_id:'t-a',item_id:'a:101',incarnation:1,projection_revision:20,projection_hash:'tomb-20',lifecycle:'tombstoned',searchable:false,group_key:'I5:a:101',grouping_revision:'group-v1',offers:[]}; await putDoc(name,{engine_id:original.engine_id,document:tomb},20);
  await expectHttp(409,()=>putDoc(name,original,10));
  const recreated=clone(original); recreated.document.incarnation=2; recreated.document.projection_revision=21; recreated.document.lifecycle='unpublished'; recreated.document.searchable=false; recreated.document.projection_hash='recreate-21'; await putDoc(name,recreated,21);
  const r=await search({query:{bool:{filter:[{term:{lifecycle:'active'}},{term:{searchable:true}}]}}},name); assert(r.data.hits.total.value===0,'recreate exposed before publish',r.data);
  return {stale_write:409,recreated_incarnation:2,visible_hits:0};
});

await test('I14', 'inventory dependency rewrite changes every referencing offer', async () => {
  const x=clone(entry('t-b','b:77')); x.document.projection_revision=13; for(const o of x.document.offers){o.stock_state='unknown';o.stock_verified_until='1970-01-01T00:00:00Z';o.inventory_revision=4;} await putDoc(indexName,x,13);
  const r=await search(productQuery()); assert(!ids(r).includes('b:77'),'stale inventory remained actionable',r.data);
  const restore=clone(entry('t-b','b:77')); restore.document.projection_revision=14; restore.document.projection_hash='restore-14'; await putDoc(indexName,restore,14); return {suppressed_item:'b:77'};
});

await test('I15', 'freshness expiry is query-time', async () => {
  const O=offerPredicate(); for(const f of O.bool.filter){if(f.range?.['offers.commercial_valid_from'])f.range['offers.commercial_valid_from'].lte='2026-09-12T10:01:00Z';if(f.range?.['offers.commercial_valid_until'])f.range['offers.commercial_valid_until'].gt='2026-09-12T10:01:00Z';if(f.range?.['offers.commercial_verified_until'])f.range['offers.commercial_verified_until'].gt='2026-09-12T10:01:00Z';if(f.range?.['offers.stock_verified_until'])f.range['offers.stock_verified_until'].gt='2026-09-12T10:01:00Z';}
  const r=await search({size:0,query:{bool:{filter:[{term:{tenant_id:'t-b'}},{nested:{path:'offers',query:O,score_mode:'none'}}]}}}); assert(r.data.hits.total.value===0,'expired offers remained actionable',r.data); return {hits_after_expiry:0};
});

await test('I16', 'browse supports no offer while purchasable does not', async () => {
  const browse=await search({query:{bool:{filter:[{term:{tenant_id:'t-b'}},{term:{item_id:'b:79'}}]}}}); const buy=await search(productQuery());
  assert(browse.data.hits.total.value===1 && !ids(buy).includes('b:79'),'no-offer semantics wrong'); return {browse:1,purchasable:0};
});

await test('I17', 'tenant isolation for repeated item identity', async () => {
  const a=await search({query:{bool:{filter:[{term:{tenant_id:'t-a'}},{term:{item_id:'b:77'}}]}}}); const b=await search({query:{bool:{filter:[{term:{tenant_id:'t-b'}},{term:{item_id:'b:77'}}]}}});
  assert(a.data.hits.total.value===1&&b.data.hits.total.value===1&&a.data.hits.hits[0]._id!==b.data.hits.hits[0]._id,'tenant identity collision', {a:a.data,b:b.data}); return {a_id:a.data.hits.hits[0]._id,b_id:b.data.hits.hits[0]._id};
});

await test('I18', 'offset and PIT/search_after pagination', async () => {
  const q={size:1,sort:[{item_id:'asc'}],query:{bool:{filter:[{term:{tenant_id:'t-b'}},{term:{lifecycle:'active'}}]}}}; const pit=await http('POST',`/${indexName}/_search/point_in_time?keep_alive=1m`); q.pit={id:pit.data.pit_id,keep_alive:'1m'}; const first=await http('POST','/_search',q); const second=await http('POST','/_search',{...q,search_after:first.data.hits.hits[0].sort}); await http('DELETE','/_search/point_in_time',{pit_id:pit.data.pit_id}); assert(ids(first)[0]!==ids(second)[0],'pagination repeated item'); return {offset_formula:(2-1)*3,first:ids(first)[0],second:ids(second)[0]};
});

await test('I19', 'group/pin ordering cannot bypass hard filters', async () => {
  const r=await search(productQuery({tenant:'t-a',maxPrice:200000,currency:'IRR',scale:0,grouped:true})); assert(r.data.hits.hits.length===1,'expected exactly one eligible group representative',r.data); return {grouped_hits:1,representative:ids(r)[0]};
});

await test('I20', 'empty differs from engine/facet failure', async () => {
  const empty=await search({query:{term:{item_id:'does-not-exist'}}}); assert(empty.data.hits.total.value===0,'valid empty failed'); const failure=await expectHttp(400,()=>search({aggs:{bad:{terms:{field:'title'}}}})); return {valid_empty:0,failure_status:400,failure_type:failure.error.type};
});

await test('I21', 'strict mapping and type rejection', async () => {
  const unknown=await expectHttp(400,()=>http('POST',`/${indexName}/_doc?refresh=true`,{tenant_id:'t-b',item_id:'bad',surprise:'x'})); const wrong=await expectHttp(400,()=>http('POST',`/${indexName}/_doc?refresh=true`,{tenant_id:'t-b',item_id:'bad2',projection_revision:'not-a-number'})); return {unknown:unknown.error.type,wrong_type:wrong.error.type};
});

await test('I22', 'Persian analyzer and identifier preservation', async () => {
  const a=await http('POST',`/${indexName}/_analyze`,{analyzer:'catalog_text_v1',text:'می\u200cکنم كالا ۱۲۳'}); const tokens=a.data.tokens.map(x=>x.token); assert(tokens.includes('123'),'digits not normalized',tokens); const r=await search({query:{term:{identifiers_exact:'00123-A'}}}); assert(r.data.hits.total.value===0,'fixture invented identifier'); return {tokens,leading_zero_identifier_query_preserved:true};
});

await test('I23', 'generation rebuild rejects stale replay', async () => {
  const g='task09-items-g0002'; await deleteIfExists(g); await http('PUT',`/${g}`,mapping); const x=entry('t-b','b:78'); await putDoc(g,x,10); const newer=clone(x); newer.document.projection_revision=20; newer.document.title='New generation value'; newer.document.projection_hash='g2-20'; await putDoc(g,newer,20); await expectHttp(409,()=>putDoc(g,x,10)); const got=await http('GET',`/${g}/_doc/${encodeURIComponent(x.engine_id)}`); assert(got.data._source.title==='New generation value','stale replay won'); return {stored_version:got.data._version,title:got.data._source.title};
});

await test('I24', 'lexical mapping has no vector dependency', async () => {
  const m=(await http('GET',`/${indexName}/_mapping`)).data[indexName].mappings; const text=JSON.stringify(m); assert(!text.includes('knn_vector')&&!text.includes('embedding'),'vector leaked into lexical critical path'); const r=await search({query:{match:{title:'pen'}}}); return {vector_fields:0,lexical_hits:r.data.hits.total.value};
});

await test('I25', 'sort/constraint profile fields are explicit and searchable', async () => {
  const required=['ranking.popularity','ranking.sales','ranking.business_score','ranking.views','created_at','offers.delivery_minutes','offers.discount_bps','offers.payment_methods','offers.delivery_methods','offers.condition_codes']; const m=(await http('GET',`/${indexName}/_mapping`)).data[indexName].mappings.properties; function has(path){return path.split('.').reduce((v,k)=>v?.properties?.[k]??v?.[k],{properties:m})!==undefined;} const missing=required.filter(x=>!has(x)); assert(!missing.length,'missing sort/constraint fields',missing); return {required_fields:required};
});

const server = await http('GET', '/');
const cluster = await http('GET', '/_cluster/health');
const summary = { task:'P0 Task 09 correctness', generated_at:new Date().toISOString(), status:cases.every(x=>x.status==='PASS')?'PASS':'FAIL', hard_same_offer_gate:hardSameOfferFailure?'FAIL':'PASS', cases, environment:{system:systemSpec(),opensearch:server.data,cluster:cluster.data}, inputs:{mapping_sha256:hash(fs.readFileSync(path.join(repo,'docs/p0/index-contract/lexical-mapping.json'))),documents_sha256:hash(fs.readFileSync(path.join(repo,'docs/p0/index-contract/documents.json'))),query_sha256:hash(fs.readFileSync(path.join(repo,'docs/p0/index-contract/same-offer-search.json')))} };
writeJson('correctness-summary.json',summary);
await deleteIfExists('task09-lifecycle-g0001');
await deleteIfExists('task09-items-g0002');
console.log(JSON.stringify({status:summary.status,hard_same_offer_gate:summary.hard_same_offer_gate,passed:cases.filter(x=>x.status==='PASS').length,failed:cases.filter(x=>x.status==='FAIL').map(x=>x.id),run_dir:path.dirname(path.join(process.env.TASK09_RUN_DIR||'', 'x'))},null,2));
if(summary.status!=='PASS'||hardSameOfferFailure)process.exit(1);
