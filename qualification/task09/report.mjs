import fs from 'node:fs';
import path from 'node:path';
import { here } from './lib.mjs';
const resultsRoot=path.join(here,'results');
const dirs=fs.existsSync(resultsRoot)?fs.readdirSync(resultsRoot).map(x=>path.join(resultsRoot,x)).filter(x=>fs.statSync(x).isDirectory()).sort():[];
const files=[];for(const d of dirs)for(const f of fs.readdirSync(d))files.push(path.join(d,f));
function latest(name){const p=[...files].reverse().find(x=>path.basename(x)===name);return p?JSON.parse(fs.readFileSync(p,'utf8')):null;}
const correctness=latest('correctness-summary.json'),bench=latest('benchmark-summary.json'),dataset=latest('dataset-metadata.json');
let verdict='FAIL',reasons=[];
if(!correctness||correctness.status!=='PASS'){reasons.push('correctness did not pass');}
else if(!bench){reasons.push('performance evidence is absent');}
else{const required=['lexical-50','filtered-50','price_sort-50','faceted-50','grouped-50'];const by=Object.fromEntries(bench.phases.map(x=>[x.name,x]));const bad=required.filter(x=>!by[x]||by[x].error_rate>0||by[x].latency_ms.p95>=400||by[x].latency_ms.p99>=800||by[x].achieved_qps<49.5);if(bad.length)reasons.push(`failed measured profiles: ${bad.join(', ')}`);else{verdict='CONDITIONAL PASS';reasons.push('measured Task 08 product-search profiles passed locally; other frozen primary Searchia operations and multi-pod/production-representative qualification remain unexecuted');}}
const md=`# Task 09 qualification verdict\n\n**${verdict}**\n\n${reasons.map(x=>`- ${x}`).join('\n')}\n\nCorrectness: ${correctness?.status??'missing'}; hard same-offer gate: ${correctness?.hard_same_offer_gate??'missing'}. Dataset items: ${dataset?.count??'missing'}. Performance phases: ${bench?.phases?.length??0}.\n\nThis report is generated from raw JSON. It is a disposable P0 qualification result, not P1 implementation or a production sizing claim.\n`;
const out=path.join(here,'results','TASK09_VERDICT.md');fs.mkdirSync(path.dirname(out),{recursive:true});fs.writeFileSync(out,md);console.log(md);
