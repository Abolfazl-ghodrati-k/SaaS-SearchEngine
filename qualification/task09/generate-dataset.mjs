import fs from 'node:fs';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { http, bulk, readJson, writeJson, repo, indexName, hash } from './lib.mjs';

function arg(name, fallback) { const i=process.argv.indexOf(`--${name}`); return i>=0?process.argv[i+1]:fallback; }
const count=Number(arg('items','100000')), seed=Number(arg('seed','20260912')), bulkSize=Number(arg('bulk','500'));
const shards=Number(arg('shards','1')), replicas=Number(arg('replicas','0'));
if(!Number.isInteger(count)||count<1000||!Number.isInteger(bulkSize)||bulkSize<1)throw new Error('invalid parameters');
let state=seed>>>0; function rnd(){state=(state*1664525+1013904223)>>>0;return state/4294967296;}
const mapping=readJson(path.join(repo,'docs/p0/index-contract/lexical-mapping.json'));
mapping.settings.number_of_shards=shards; mapping.settings.number_of_replicas=replicas; mapping.settings.refresh_interval='5s';
try{await http('DELETE',`/${indexName}`);}catch(e){if(e.status!==404)throw e;}
await http('PUT',`/${indexName}`,mapping);
const categories=['stationery','grocery','electronics','beauty','home','toys','fashion','automotive'];
const colors=['red','blue','green','black','white','yellow']; const brands=Array.from({length:200},(_,i)=>`brand-${i}`);
const offerHistogram={0:0,1:0,2:0,3:0,4:0,5:0}; let nestedOffers=0,availableOffers=0,grouped=0; const start=performance.now();
for(let base=0;base<count;base+=bulkSize){const actions=[];for(let i=base;i<Math.min(count,base+bulkSize);i++){
  const n=rnd();const offerCount=n<.03?0:n<.68?1:n<.88?2:n<.97?3:n<.995?4:5; // deliberate prod-shaped long tail
  offerHistogram[offerCount]++;nestedOffers+=offerCount;const offers=[];
  for(let j=0;j<offerCount;j++){const available=rnd()<.78;if(available)availableOffers++;offers.push({offer_id:`o-${i}-${j}`,incarnation:1,seller_id:`seller-${Math.floor(rnd()*500)}`,market:'market-1',lifecycle:'active',commercial_eligible:rnd()<.97,price_amount:100+Math.floor(rnd()*500000),currency:'USD',amount_scale:2,commercial_revision:1,commercial_valid_from:'2026-01-01T00:00:00Z',commercial_valid_until:'2030-01-01T00:00:00Z',commercial_verified_until:'2030-01-01T00:00:00Z',inventory_id:`inv-${i}-${j}`,inventory_incarnation:1,inventory_revision:1,stock_state:available?'in_stock':'out_of_stock',quantity:String(available?1+Math.floor(rnd()*50):0),quantity_unit:'each',stock_verified_until:'2030-01-01T00:00:00Z',service_area_ids:[`area-${i%20}`,'area-all'],payment_methods:rnd()<.35?['card','pay_later']:['card'],delivery_methods:['shipping'],condition_codes:['new'],delivery_minutes:15+Math.floor(rnd()*240),discount_bps:Math.floor(rnd()*5000)});}
  const group=i%4===0?`group-${Math.floor(i/4)}`:null;if(group)grouped++;
  const color=colors[i%colors.length],category=categories[i%categories.length],item=`item-${String(i).padStart(8,'0')}`;
  const d={schema_version:'item-search-v1',tenant_id:'bench',item_id:item,incarnation:1,projection_revision:1,projection_hash:hash(`bench:${i}`),lifecycle:'active',searchable:true,group_key:group?`G${group.length}:${group}`:`I${item.length}:${item}`,grouping_revision:'group-v1',title:`${brands[i%brands.length]} ${category} ${color} model-${i%10000}`,description:`Representative synthetic ${category} product ${i}`,brand_id:brands[i%brands.length],brand_name:brands[i%brands.length],category_ids:[category],category_ancestor_ids:[category,'catalog'],category_labels:[category],identifiers_exact:[`SKU-${i}`,String(10000000000000+i)],identifiers_normalized:[`sku-${i}`],attributes:[{key:'color',kind:'categorical',value_ids:[color],value_labels:[color]},{key:'size',kind:'numeric',numeric_scaled:i%500,numeric_scale:1,unit:'mm'}],offers,created_at:new Date(Date.UTC(2025+(i%2),i%12,1)).toISOString(),assembled_at:'2026-09-12T00:00:00Z',normalizer_revision:'norm-v1',feature_revision:'rank-v1',content_hash:hash(`content:${i}`),dependency_manifest:{seed,index:i},ranking:{popularity:rnd(),sales:Math.floor(rnd()*10000),business_score:rnd(),views:Math.floor(rnd()*100000)}};
  if(group)Object.assign(d,{group_id:group,group_incarnation:1});
  const engineId=Buffer.from(`${5}:bench${item.length}:${item}`).toString('base64url');actions.push({index:{_index:indexName,_id:engineId,version:1,version_type:'external'}},d);
 }await bulk(actions);if(base%10000===0)console.log(`indexed ${Math.min(count,base+bulkSize)}/${count}`);}
await http('POST',`/${indexName}/_refresh`);const end=performance.now();const stats=await http('GET',`/${indexName}/_stats/docs,store,indexing,segments`);
writeJson('dataset-metadata.json',{kind:'representative synthetic/prod-shaped; not production evidence',seed,count,bulk_size:bulkSize,shards,replicas,offer_histogram:offerHistogram,nested_offers:nestedOffers,available_offers:availableOffers,grouped_items:grouped,categories:categories.length,brands:brands.length,sellers:500,service_areas:20,generation_seconds:(end-start)/1000,indexing_docs_per_second:count/((end-start)/1000),mapping_sha256:hash(fs.readFileSync(path.join(repo,'docs/p0/index-contract/lexical-mapping.json'))),index_stats:stats.data});
console.log(JSON.stringify({count,nestedOffers,seconds:(end-start)/1000,index:indexName},null,2));
