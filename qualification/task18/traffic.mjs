// Bounded open-loop mixed traffic for local soak/fairness and fault rehearsals.
import fs from 'node:fs';
import path from 'node:path';
import {performance} from 'node:perf_hooks';
function arg(name,fallback){const at=process.argv.indexOf(`--${name}`);return at<0?fallback:process.argv[at+1]}
const seconds=Number(arg('duration','600')), rate=Number(arg('rate','50'));
const directory=arg('output','docs/p1/task18-evidence/finish-local-soak');
const dominant=arg('dominant','false')==='true';
const allowedCursorTenant=Number(arg('allowed-cursor-tenant','-1'));
const untilFile=arg('until-file','');
const maximumSeconds=Number(arg('maximum-duration','3600'));
const base=arg('url','http://127.0.0.1:18018');
fs.mkdirSync(directory,{recursive:true});
const output=fs.createWriteStream(path.join(directory,'requests.jsonl'));
const operations=arg('operations','lexical,filtered,price_sort,faceted,grouped,pagination').split(',');
const rows=[],samples=[],pending=new Set();let missed=0,late=0;
const before=await (await fetch(base+'/metrics')).json();
const begin=performance.now();
for(let i=0;i<seconds*rate||(untilFile&&!fs.existsSync(untilFile)&&i<maximumSeconds*rate);i++){
 const scheduled=begin+i*1000/rate;
 const delay=scheduled-performance.now();if(delay>0)await new Promise(r=>setTimeout(r,delay));
 if(performance.now()-scheduled>1000/rate)late++;
 if(pending.size>=256){missed++;continue}
 const operation=operations[i%operations.length],tenant=dominant?(i%10<8?0:1+(Math.floor(i/10)*2+i%10-8)%99):i%100;
 const request=(async()=>{
  const start=performance.now();let status=0,code=null;
  try{const response=await fetch(`${base}/search?operation=${operation}&i=${i}`,{signal:AbortSignal.timeout(5000)});status=response.status;
    if(status!==200){const value=await response.json();code=value.error?.code||value.error||null}}
  catch(error){code=error.name}
  const row={i,operation,tenant,status,code,latency_ms:performance.now()-start,scheduled_offset_ms:scheduled-begin};
  rows.push(row);output.write(JSON.stringify(row)+'\n');
 })();pending.add(request);request.finally(()=>pending.delete(request));
 if(i&&i%(rate*30)===0){samples.push({offset_seconds:i/rate,metrics:await(await fetch(base+'/metrics')).json()});console.log('TRAFFIC_PROGRESS',i/rate,rows.length,'requests')}
}
await Promise.allSettled([...pending]);await new Promise(resolve=>output.end(resolve));
const elapsed=(performance.now()-begin)/1000;
function assess(values){const sorted=values.map(x=>x.latency_ms).sort((a,b)=>a-b);return{requests:values.length,errors:values.filter(x=>x.status!==200).length,p95_ms:sorted[Math.ceil(sorted.length*.95)-1],p99_ms:sorted[Math.ceil(sorted.length*.99)-1]}}
const tenants=[...new Set(rows.map(x=>x.tenant))].sort((a,b)=>a-b).map(tenant=>({tenant,...assess(rows.filter(x=>x.tenant===tenant))}));
const unexpected=rows.filter(x=>x.status!==200&&!(x.tenant===allowedCursorTenant&&x.operation==='pagination'&&[409,410].includes(x.status)&&['SEARCH_CURSOR_STALE','SEARCH_CURSOR_EXPIRED'].includes(x.code)));
const after=await(await fetch(base+'/metrics')).json();
const result={scope:'single-workstation mixed local diagnostic; 10-minute run is not a regional 24-hour soak',offered_qps:rate,minimum_duration_seconds:seconds,maximum_duration_seconds:maximumSeconds,until_file:untilFile,operations,completed:rows.length,missed,scheduler_late:late,elapsed_seconds:elapsed,achieved_qps:rows.length/elapsed,...assess(rows),unexpected_errors:unexpected.length,tenants,samples,before,after,allowed_cursor_tenant:allowedCursorTenant};
result.passed=!missed&&!unexpected.length&&result.achieved_qps>=rate*.95&&result.p95_ms<400&&result.p99_ms<800;
fs.writeFileSync(path.join(directory,'summary.json'),JSON.stringify(result,null,2));
console.log(JSON.stringify({...result,tenants:tenants.length,samples:samples.length}));
if(!result.passed)process.exitCode=1;
