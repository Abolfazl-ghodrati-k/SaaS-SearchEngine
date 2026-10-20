"""Recompute bounded diagnosis, preserving all raw observations."""
import json
from pathlib import Path
from collections import Counter
from qualification.kafka.phase1_analyze import analyze, parse_logs, distribution
from qualification.kafka.phase35_cost_map import partition

p = Path('docs/architecture/kafka-search-migration/evidence/phase-3.6')
results = {}
for label in ('wal-u1-r1', 'wal-u1-r2'):
    folder = p / label
    analysis = analyze(folder)
    logs = parse_logs(folder / 'api.log.gz')
    traces = {t['request_id']: t for t in logs['trace']}
    load = json.loads((folder / 'load.json').read_text())
    commits = [e['ms'] for t in traces.values() for e in t['events'] if e['name'] == 'dbapi_commit']
    operations = []
    for sample in load['samples']:
        operation = {'tenant': sample['tenant'], 'user': sample['user'], 'sequence': sample['sequence'], 'case': sample['case'], 'utc': sample['utc'], 'operation_ms': sample['operation_ms'], 'requests': []}
        for http in sample['http']:
            t = traces[http['request_id']]
            operation['requests'].append({'request_id': t['request_id'], 'api_pid': t['pid'], 'utc_ns': t['utc_ns'], 'kind': http['kind'], 'server_ms': t['ms'], 'commit_intervals': [e for e in t['events'] if e['name'] == 'dbapi_commit'], 'engine_took_ms': sum(e.get('engine_took_ms', 0) for e in t['events'] if e['name'] == 'opensearch'), 'exclusive_ms': partition(t)})
        operations.append(operation)
    full_psi = analysis['resources']['postgres']
    def psi(body):
        return int(next(s for s in body.splitlines() if s.startswith('full ')).split('total=')[1])
    observations = []
    for line in (folder / 'observer.jsonl').read_text().splitlines():
        try: row = json.loads(line)
        except json.JSONDecodeError: continue
        for state in row.get('states', []):
            if state['wait_event'] == 'WalSync': observations.append({'utc_ns': row['utc_ns'], **state})
    results[label] = {'summary': load['summary'], 'commit_envelopes_ms': distribution(commits), 'http_correlations': analysis['http_correlations'], 'dropped_events': analysis['dropped_events'], 'postgres': analysis['postgres'], 'host': analysis['host'], 'postgres_full_io_pressure_seconds': (psi(full_psi['last']['io.pressure'])-psi(full_psi['first']['io.pressure']))/1e6, 'wal_wait_samples': observations, 'operations': operations, 'limitations': 'Application request IDs join exactly. Fast traces do not record backend PID; observer PIDs are sampled and cannot uniquely join each commit. No request exceeded 400ms slow-capture threshold. Commit envelopes include client/runtime and ACK latency. r1 eligibility query overlapped; r2 offline rebuild overlapped observation. These are diagnostics, not capacity qualification.'}
    (p / (label + '-analysis.json')).write_text(json.dumps(analysis, indent=2)+'\n')
before = json.loads((p/'before-postgres.json').read_text())
for label, first, last in [('r1-bounding', 'before', 'after-r1'), ('r2-bounding', 'after-r1', 'after-r2')]:
    a = json.loads((p/(first+'-postgres.json')).read_text()); b = json.loads((p/(last+'-postgres.json')).read_text())
    def delta(view):
        assert a[view]['stats_reset'] == b[view]['stats_reset']
        return {k: v-a[view][k] for k,v in b[view].items() if isinstance(v, (int,float)) and not isinstance(v,bool) and isinstance(a[view].get(k),(int,float))}
    results[label] = {'start_utc': a['utc'], 'end_utc': b['utc'], 'wal_delta': delta('wal'), 'checkpointer_delta': delta('checkpointer'), 'bgwriter_delta': delta('bgwriter'), 'database_delta': delta('database'), 'note': 'Cluster/database-wide bounding deltas include startup, background work, health checks and observers; not per-operation WAL.'}
rows = []
for line in (p/'wal-r2-samples.jsonl').read_text().splitlines():
    try: rows.append(json.loads(line))
    except json.JSONDecodeError: continue
results['wal_one_second_samples'] = {'count': len(rows), 'max_interval_sync_ms': max(b['wal']['wal_sync_time']-a['wal']['wal_sync_time'] for a,b in zip(rows,rows[1:])), 'max_interval_sync_count': max(b['wal']['wal_sync']-a['wal']['wal_sync'] for a,b in zip(rows,rows[1:])), 'note': 'Observer autocommit snapshots; counters may lag. A one-second aggregate interval does not measure any individual commit.'}
(p/'diagnosis-analysis.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps({k:{x:v[x] for x in v if x not in ('operations','summary')} for k,v in results.items()},indent=2))
