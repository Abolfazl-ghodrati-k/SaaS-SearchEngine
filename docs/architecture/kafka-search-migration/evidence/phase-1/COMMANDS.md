# Phase 1 reproducible commands and exits

Run from the repository root. Docker commands use the existing private pilot environment through the established `PILOT` Compose helper; no credentials are present here. Raw per-run logs and source/diagnostic hashes are retained alongside results.

## Bounded workloads

- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-driver1 --pools 5 --users 15 --seconds 60 --light --driver-cpus 1.0` — load exit2; wrapper exit0; 422/422 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-light --pools 5 --users 15 --seconds 60 --light` — load exit2; wrapper exit0; 405/405 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-u1 --pools 5 --users 1 --seconds 30` — wrapper exit1 before traffic; initial observer deadline failure preserved.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-u1-r1 --pools 5 --users 1 --seconds 30` — load exit0; wrapper exit0; 27/27 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-u15 --pools 5 --users 15 --seconds 60` — load exit2; wrapper exit0; 409/409 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label a-u5 --pools 5 --users 5 --seconds 30` — load exit2; wrapper exit0; 122/122 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label b-light --pools 10 --users 15 --seconds 60 --light` — load exit2; wrapper exit0; 411/411 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label b-u15 --pools 10 --users 15 --seconds 60` — load exit2; wrapper exit0; 390/390 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label c-light --pools 2,3 --users 15 --seconds 60 --light` — load exit2; wrapper exit0; 628/628 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label c-u15 --pools 2,3 --users 15 --seconds 60` — load exit2; wrapper exit0; 510/510 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label cpu-sample --pools 5 --users 15 --seconds 30 --light --cpu-profile --profile-every 20` — load exit2; wrapper exit0; 149/149 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label cpu-sanity --pools 5 --users 1 --seconds 30 --light --cpu-profile --profile-every 5` — load exit0; wrapper exit0; 25/25 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label d-light --pools 5,5 --users 15 --seconds 60 --light` — load exit2; wrapper exit0; 577/577 correct.
- `.venv/bin/python -m qualification.kafka.phase1_campaign --label d-u15 --pools 5,5 --users 15 --seconds 60` — load exit2; wrapper exit0; 516/516 correct.

Exit2 from a load means an expected frozen latency-gate FAIL, not a crashed test runner. CPU-sample CPU attribution is rejected independently of successful workload response checks. Reproduction after the observer/profile fixes uses the current guarded instrumentation; per-run checksums identify earlier variants.

## Plans, analysis and focused regressions

- `phase1_explain.py` was invoked with the frozen-image probe service, `PYTHONPATH=/qualification/kafka:/app/src`, read-only qualification/state mounts and existing private app-role settings — exit0, six scoped read-only plans; exact SQL fingerprints/plans in `explain.json`. No DML EXPLAIN or schema changes.
- `.venv/bin/python -m qualification.kafka.phase1_analyze` — exit0; regenerated `analysis.json`.
- `.venv/bin/pytest -q qualification/kafka/phase1_diagnostics_test.py tests/test_indexed_search.py tests/test_indexed_grouping.py tests/test_indexed_expiry.py -k 'not live'` — exit0; focused-tests-final.log.
- `.venv/bin/ruff check src tests qualification/kafka/phase1_analyze.py qualification/kafka/phase1_campaign.py qualification/kafka/phase1_diagnostics_test.py qualification/kafka/phase1_explain.py qualification/kafka/phase1_load.py qualification/kafka/phase1_observer.py qualification/kafka/phase1_runtime.py` — exit0; lint.log.
- `.venv/bin/ruff format --check qualification/kafka/phase1_analyze.py qualification/kafka/phase1_campaign.py qualification/kafka/phase1_diagnostics_test.py qualification/kafka/phase1_explain.py qualification/kafka/phase1_load.py qualification/kafka/phase1_observer.py qualification/kafka/phase1_runtime.py` — exit0; format.log.

Focused pytest uses `PYTHONPATH=.:src`; final result26 passed,1 skipped,1 deselected. Original missing-local-settings error remains in `focused-tests.log`.

## Final preservation

`final-verification.json` and `final-runtime-inventory.txt`: source manifest355/355unchanged; only healthy retained PostgreSQL/OpenSearch/Kafka active; three5K synthetic tenants intact by counts/revision sums; cursors/leases/open transactions zero. No Phase2 implementation or final deployment configuration adopted.
