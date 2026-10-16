import json,hashlib,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'qualification/pilot'))
from focused_phase_report import summarize
E=Path('docs/p1/performance-evidence/20261012-focused')
result={'scope':'All raw server phase records, including late/unmatched requests. No client case, tenant, operation or timeout identity is imputed. Server timing is not complete client-operation timing. Metrics overlap. Quantiles retain original nearest-rank rule.','profiles':[],'reducer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
for count in (500,5000):
 for users in (1,5,15):
  for mode in ('baseline','current'):
   label=f's{count}-{mode}-v49r1-u{users}';log=E/(label+'-api.log');phase=E/(label+'-phases.json')
   rows=[json.loads(line.split('search_phases ',1)[1]) for line in log.read_text().splitlines() if 'search_phases ' in line]
   matched={r['request_id'] for r in json.loads(phase.read_text())['requests']}
   unmatched=[r for r in rows if r['request_id'] not in matched]
   report={'label':label,'all_server':summarize(rows),'unmatched_server':summarize(unmatched),'unmatched_by_status':{str(s):summarize([r for r in unmatched if r['status']==s]) for s in sorted({r['status'] for r in unmatched})},'unmatched_ids':[r['request_id'] for r in unmatched],'raw_input_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (log,phase)}}
   result['profiles'].append(report)
   if mode=='current' and users in (5,15):
    print(label,'unmatched',len(unmatched),'statuses',{s:v['requests'] for s,v in report['unmatched_by_status'].items()})
    print({k:round(a['p50'],2) for k,a in report['unmatched_server']['metrics'].items() if a.get('p50') is not None and (k.endswith('_ms') or k=='candidate_count')})
p=E/'paired-v49r1-all-server-phases.json';assert not p.exists();p.write_text(json.dumps(result,indent=2)+'\n')
