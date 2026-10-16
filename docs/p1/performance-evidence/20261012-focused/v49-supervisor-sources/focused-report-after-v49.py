"""Publish factual candidate evidence after terminal qualification or paired results."""
import json,re,time,hashlib
from pathlib import Path
from datetime import datetime,timezone
root=Path('/home/babi/Documents/Codes/SaasSearchEngine');E=root/'docs/p1/performance-evidence/20261012-focused'
qpath=E/'v49-isolated-regression-execution.json';result=E/'paired-comparison-v49-observed.json'
while not qpath.exists():time.sleep(5)
q=json.loads(qpath.read_text());report=['# v49 qualification and paired observations','',f"Generated {datetime.now(timezone.utc).isoformat()}.",'',f"Immutable image `{q['image']}`; {len(q['source_sha256'])} frozen core files.",'',f"Focused exit: {q.get('focused_exit')}; complete-suite exit: {q.get('full_exit')}; exact original-service restoration: {q.get('owned_services_restored')}. No full pass is inferred from a focused result."]
if q.get('focused_exit')==q.get('full_exit')==0 and q.get('owned_services_restored') is True and 'supervisor_error' not in q:
 for kind in ('focused','full'):
  log=(E/f'v49-isolated-regression-{kind}.log').read_text();match=re.search(r'(\d+) passed[^\n]*?in ([\d.]+)s',log)
  if match:report.extend(['',f"{kind.capitalize()}: {match[0]}."])
 while not result.exists():
  log=E/'v49-qualified-followup-supervisor.log'
  if log.exists() and 'Traceback (most recent call last)' in log.read_text():
   report.extend(['','The qualified rollout or paired controller failed; its original log is retained. No complete workload pass is claimed.']);break
  time.sleep(5)
 if result.exists():
  data=json.loads(result.read_text());report.extend(['','Comparison: whole qualified v48 baseline versus whole v49. Same public, independently re-audited pairwise500/5K cohorts, pool5/overflow0, schema0071 and caps. No new ingestion. One60-second profile per combination with one-second think time; quantiles include failed operations and remain sparse observations. Original targets p95<400ms/p99<800ms/success≥99% are unchanged.','', '| Products/tenant | Users | Mode | Operation p95 ms | Operation p99 ms | HTTP p95 ms | HTTP p99 ms | Successful ops/s | Success | Passed |','|---:|---:|---|---:|---:|---:|---:|---:|---:|---|'])
  for p in data['profiles']:
   s=p['summary'];report.append('| '+' | '.join([str(s['catalog_count']),str(s['users']),p['label'].split('-')[1],*[f"{s[k]:.3f}" for k in ('operation_p95_ms','operation_p99_ms','http_p95_ms','http_p99_ms')],f"{s['successful_operations_per_second']:.4f}",f"{100*s['success_fraction']:.3f}%",str(s['passed'])])+' |')
  current=[p for p in data['profiles'] if '-current-' in p['label']];passed=sum(bool(p['summary']['passed']) for p in current)
  report.extend(['',f"Current acceptance gates passed: {passed}/{len(current)}. Missing profiles: {data.get('missing_profiles')}. HTTP and full-operation timings are separate. A component gain cannot substitute for these outcomes.",'','Received response IDs correlate with server phases. Late server records after client timeouts remain unmatched; they do not count as successful client operations. See raw failures and request/case/kind/status groups in `paired-comparison-v49-observed.json`.','',f"Frozen core manifest SHA256: `{hashlib.sha256((E/'v49-image-core-manifest.json').read_bytes()).hexdigest()}`. Reduction SHA256: `{hashlib.sha256(result.read_bytes()).hexdigest()}`."])
  if passed<len(current):report.extend(['','Full50K/50RPS load remains gated. Existing independently proven original150K membership is separate from unachieved full50K performance/correctness qualification.'])
else:report.extend(['','Qualification failed or exact restoration was not confirmed. No qualified rollout or workload pass is claimed; original logs/errors remain retained.'])
report.extend(['','Production change: bounded private JSON text proofs avoid per-row compression/base64. SHA256 checks,4096 decodedbyte/8KiBproof bounds, global/source snapshot/spool limits, current authority/dependency/metadata/generation/authentication proofs, exact totals/facets and current-time offers remain unchanged. Old plain/zlib snapshots remain readable; raw-oversize proofs use compressed fallback before existing compact fallback. Actual storage and latency tradeoff must be judged from paired evidence. No correctness/freshness ADR change is implemented.'])
p=E/'V49-QUALIFICATION-AND-PAIRED-RESULTS.md';assert not p.exists();p.write_text('\n'.join(report)+'\n')
print(str(p),flush=True)
