import fs from 'node:fs';
import { http, writeJson, systemSpec } from './lib.mjs';
const routes=['/','/_cluster/health','/_cluster/health/task09-items-g0001','/task09-items-g0001/_settings','/_cat/shards/task09-items-g0001?format=json','/_nodes/stats/os,process,jvm,thread_pool,http,transport,fs','/task09-items-g0001/_stats/docs,store,segments,search'];
const captured={captured_at:new Date().toISOString(),system:systemSpec(),responses:{}};
for(const route of routes)captured.responses[route]=(await http('GET',route)).data;
writeJson('runtime-final.json',captured);
console.log(JSON.stringify({captured_at:captured.captured_at,cluster:captured.responses['/_cluster/health'].status,index:captured.responses['/_cluster/health/task09-items-g0001'].status},null,2));
