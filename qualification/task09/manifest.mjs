import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { here } from './lib.mjs';
const root=path.join(here,'results');
const entries=[];
for(const dir of fs.readdirSync(root).sort()){
 const full=path.join(root,dir);if(!fs.statSync(full).isDirectory())continue;
 for(const name of fs.readdirSync(full).sort()){
  const file=path.join(full,name);if(!fs.statSync(file).isFile())continue;
  const data=fs.readFileSync(file);entries.push({path:path.relative(here,file).replaceAll('\\','/'),bytes:data.length,sha256:crypto.createHash('sha256').update(data).digest('hex')});
 }
}
fs.writeFileSync(path.join(root,'MANIFEST.json'),JSON.stringify({generated_at:new Date().toISOString(),files:entries},null,2)+'\n');
console.log(`${entries.length} evidence files hashed`);
