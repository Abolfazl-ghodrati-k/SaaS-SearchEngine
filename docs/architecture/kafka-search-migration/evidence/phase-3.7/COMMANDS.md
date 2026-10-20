# Phase 3.7 reproduction and interpretation

Run from the repository root with the existing private pilot environment and retained fixture state. No private values are included here. Every helper uses the existing selected local image, original Compose project/services and fixed limits. Image IDs are local-only; rebuilds need their own verified identity and qualification.

Executed baseline sequence:

```sh
PYTHONPATH=. .venv/bin/python docs/architecture/kafka-search-migration/evidence/phase-3.7/collect.py before
PYTHONPATH=. .venv/bin/python docs/architecture/kafka-search-migration/evidence/phase-3.7/coverage.py --pools 3,3
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_probe_controller
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_baseline
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_campaign
```

The campaign is a one-shot recorded plan: native 5K/u15/120s, native500/u1,u5,u15/60s each, separate diagnostic5K/u1/30s. It collects read-only PostgreSQL snapshots outside each load window; stops each temporary API/observer/driver; and refuses existing workload directories. It does not rerun equivalent source pairs after fusion was rejected. `campaign-plan.json`, per-run `result.json`, source manifests and controller logs preserve exact runtime arguments, worker PIDs and resource identities. The underlying frozen five-case driver checks totals, membership/order, exact facets, provenance and every required release. No slow sample is removed.

Final sequence, after all traffic stops:

```sh
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_regression
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_analyze
PYTHONPATH=. .venv/bin/python docs/architecture/kafka-search-migration/evidence/phase-3.7/collect.py final
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_verify
PYTHONPATH=. .venv/bin/python -m qualification.kafka.phase37_report
```

Focused/static command arrays and elapsed/exit values are in the corresponding `*-result.json`. No new whole-repository suite is claimed: the source/tests/migrations and selected image are unchanged, so historical Phase3.5 isolated full-suite1337/3skip/16warnings is explicitly reused. Future production/shared-contract changes require the established isolated full-suite roles, not this focused-probe runner.

These commands refuse or would overwrite some analysis-only generated summaries. For a new campaign, choose new evidence/private roots and unique workload labels first; do not overwrite these historical observations. The single-run `reproduce.py --label new-unique ...` command in the report is the preferred bounded benchmark replay. Recheck eligibility immediately before traffic. No retained fixture repair is part of these commands.

To rebuild portable source on another host, export the recorded final commit's committed build inputs into a fresh temporary directory, then build there:

```sh
git archive HEAD Dockerfile .dockerignore pyproject.toml uv.lock alembic.ini src migrations infrastructure tests > /tmp/phase37-source.tar
mkdir /tmp/phase37-build-unique
tar -xf /tmp/phase37-source.tar -C /tmp/phase37-build-unique
docker build --pull=false -t search-platform-phase37:rebuild /tmp/phase37-build-unique
```

The Dockerfile pins Python3.12.13 and uv0.10.9 by digest and installs the frozen lock. Network/base-image/dependency cache availability affects rebuild success. Do not promote the resulting new local image without manifest/runtime checks and required qualification. `source-manifest.json` covers364 source/test/migration paths; `build-runtime-inputs.json` separately freezes Dockerfile, dependency lock, Compose and infrastructure inputs. The unchanged selected image's package versions are recorded in `starting-baseline.json`.

Official documentation consulted: OpenSearch rolling [composite aggregation](https://docs.opensearch.org/latest/aggregations/bucket/composite/) and [aggregations](https://docs.opensearch.org/latest/opensearch/aggregations/). Installed3.8 compatibility was verified by real read-only PIT requests; rolling docs are not represented as a pinned3.8 manual.
