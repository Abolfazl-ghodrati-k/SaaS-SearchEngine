"""Reduce retained paired observations without dropping failures or missing data."""
import json
import hashlib
import re
from datetime import datetime
from pathlib import Path

root = Path('/home/babi/Documents/Codes/SaasSearchEngine')
evidence = root / 'docs/p1/performance-evidence/20261012-focused'
load_root = root / 'docs/p1/pilot-evidence/20261009-pilot/focused-paired-v49r1/remediation'
report = {'scope': 'Recorded paired public HTTP and complete-operation observations, including failures. Quantiles use the harness nearest-rank rule. One 60-second profile per combination; sparse samples are not confidence bounds. Stage timers overlap. Missing measurements remain null.', 'profiles': [], 'reducer_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}

def maximum(rows, key):
    values = [float(r[key]) for r in rows if r.get(key) is not None]
    return max(values) if values else None

def resources(path):
    if not path.exists():
        return None
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if not rows:
        return {'samples': 0}
    result = {'samples': len(rows), 'first_at': rows[0]['at'], 'last_at': rows[-1]['at'], 'container_cgroup_deltas': {}, 'workstation_vm_counter_deltas': {}}
    first, last = rows[0].get('cgroups', {}), rows[-1].get('cgroups', {})
    for name in sorted(set(first) & set(last)):
        if not isinstance(first[name], dict) or not isinstance(last[name], dict):
            continue
        result['container_cgroup_deltas'][name] = {k: last[name][k] - v if last[name][k] >= v else None for k, v in first[name].items() if k in last[name]}
        result['container_cgroup_deltas'][name]['throttled_period_fraction'] = (result['container_cgroup_deltas'][name].get('nr_throttled') / result['container_cgroup_deltas'][name]['nr_periods'] if result['container_cgroup_deltas'][name].get('nr_periods') and result['container_cgroup_deltas'][name].get('nr_throttled') is not None else None)
    a, b = rows[0].get('workstation', {}).get('vm_counters', {}), rows[-1].get('workstation', {}).get('vm_counters', {})
    result['workstation_vm_counter_deltas'] = {k: b[k] - v if b[k] >= v else None for k, v in a.items() if k in b}
    result['workstation_peak_pressure_avg10'] = {}
    for kind in ('cpu', 'memory', 'io'):
        result['workstation_peak_pressure_avg10'][kind] = {scope: max((float(m.group(1)) for r in rows for m in re.finditer(r'(?:^|\n)' + scope + r' avg10=([0-9.]+)', r.get('workstation', {}).get('pressure', {}).get(kind, ''))), default=None) for scope in ('some', 'full')}
    result['oom_container_names'] = sorted({c['name'] for r in rows for c in r.get('containers', []) if c['state'].get('OOMKilled')})
    result['collection_errors'] = [error for r in rows for error in r.get('collection_errors', [])]
    result['sample_span_seconds'] = (datetime.fromisoformat(rows[-1]['at']) - datetime.fromisoformat(rows[0]['at'])).total_seconds()
    return result

for count in (500, 5000):
    for users in (1, 5, 15):
        for mode in ('baseline', 'current'):
            label = f's{count}-{mode}-v49r1-u{users}'
            path = load_root / ('focused-load-' + label + '.json')
            if not path.exists():
                continue
            load = json.loads(path.read_text())
            phase_path = evidence / (label + '-phases.json')
            phase = json.loads(phase_path.read_text()) if phase_path.exists() else None
            pressure_path = load_root / ('focused-pressure-' + label + '.jsonl')
            pressure = [json.loads(line) for line in pressure_path.read_text().splitlines()] if pressure_path.exists() else []
            profile = {'label': label, 'summary': load['summary'], 'phases': phase['groups'] if phase else None, 'missing_phase_ids': phase['missing_server_phase_ids'] if phase else None, 'phase_correlation': {k: phase.get(k) for k in ('correlation_available', 'matched_requests', 'server_phase_records', 'client_responses_with_request_id', 'client_responses_without_request_id', 'unmatched_server_requests')} if phase else None, 'phases_by_case_and_kind': phase.get('by_case_and_kind') if phase else None, 'phases_by_client_status': phase.get('by_client_status') if phase else None, 'resources': resources(evidence / (label + '-resources.jsonl')), 'pressure': {'samples': len(pressure), 'maximum_blocked_sessions': maximum([{'value': sum(int(a['blocked_sessions']) for a in r['activity'])} for r in pressure], 'value'), 'maximum_transaction_age_seconds': maximum([a for r in pressure for a in r['activity']], 'oldest_transaction_seconds'), 'maximum_active_query_age_seconds': maximum([a for r in pressure for a in r['activity'] if a['state']=='active'], 'oldest_query_seconds'), 'maximum_active_transaction_age_seconds': maximum([a for r in pressure for a in r['activity'] if a['state']=='active'], 'oldest_transaction_seconds'), 'maximum_idle_transaction_age_seconds': maximum([a for r in pressure for a in r['activity'] if a['state']=='idle in transaction'], 'oldest_transaction_seconds'), 'maximum_idle_query_age_seconds': maximum([a for r in pressure for a in r['activity'] if a['state']=='idle'], 'oldest_query_seconds'), 'states': sorted({a['state'] for r in pressure for a in r['activity']}, key=str)}, 'failures': [s for s in load['samples'] if s.get('status') != 200 or s.get('error') or s.get('violation') or s.get('release_failure')]}
            profile['source_sha256'] = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in (path, phase_path, pressure_path, evidence / (label + '-resources.jsonl')) if p.exists()}
            report['profiles'].append(profile)

report['available_profiles'] = len(report['profiles'])
report['missing_profiles'] = [f's{c}-{m}-v49r1-u{u}' for c in (500,5000) for u in (1,5,15) for m in ('baseline','current') if not (load_root / (f'focused-load-s{c}-{m}-v49r1-u{u}.json')).exists()]
target = evidence / 'paired-comparison-v49r1-observed.json'
assert not target.exists()
target.write_text(json.dumps(report, indent=2) + '\n')
print('catalog users mode operations successful/s p95-operation-ms p99-operation-ms p95-HTTP-ms p99-HTTP-ms success% passed')
for r in report['profiles']:
    s = r['summary']
    print(s['catalog_count'], s['users'], r['label'].split('-')[1], s['attempted'], f"{s['successful_operations_per_second']:.4f}", s['operation_p95_ms'], s['operation_p99_ms'], s['http_p95_ms'], s['http_p99_ms'], f"{s['success_fraction'] * 100:.3f}", s['passed'])

# Retain all late server outcomes separately from correlated client requests.
import subprocess
subprocess.run(['python3','/tmp/focused-all-server-v49r1.py'],cwd=root,check=True)
