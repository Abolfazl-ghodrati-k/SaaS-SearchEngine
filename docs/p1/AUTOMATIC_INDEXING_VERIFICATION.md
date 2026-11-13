# Automatic indexing verification — 12 November 2026

Implementation completed for automatic first-index setup and ordinary incremental
catalog updates. This is feature verification on local services, not a commercial
capacity or overall Phase 1 release qualification.

## Delivered behavior

- Base Compose starts a dedicated automatic setup coordinator with application
  and worker credentials, following the existing ingestion-worker trust model.
- A committed item catalog triggers durable discovery. Pending bulk imports and
  snapshot applies defer first-time discovery. A completed partial import retains
  its rejected outcomes while valid records are indexed.
- A single saved registry is used; an absent registry gets a versioned title-search
  default and an empty contextual facet policy. Conflicting multiple registries
  stop for explicit selection through the existing lifecycle.
- Existing compilation, planning, construction, rebuild, catch-up, validation and
  activation requests retain their authority, ownership and version fences.
  Deterministic request identities and a persisted, fenced scheduler lease allow
  concurrent scheduling, lost responses and restarts without duplicate indexes.
- Source revocation pauses progress; current registered credentials are checked at
  each stage. Ordinary drift before activation creates fresh immutable catch-up
  and validation attempts, bounded to 20 rounds. Terminal errors retain evidence
  and expose `needs_attention` rather than activating an invalid index.
- Existing active generations receive updates and deletion through normal workers.
  Publication remains explicit; indexing an unpublished item does not expose it.
- Authenticated `GET /v1/catalog/search-status` is available in Swagger.
- Worker probes read existing heartbeats with only standard-library imports,
  preserving the previous freshness limits. This fixes observed five-second probe
  timeouts while workers were running and producing fresh heartbeats.

## Verification

Final focused command, against isolated test PostgreSQL and OpenSearch 3.8:

```sh
docker compose --env-file .env.example -p swagger-pilot --profile test run --rm --no-deps \
  -v "$PWD:/workspace:ro" -w /workspace -e PYTHONPATH=/workspace/src tests \
  pytest -q -p no:cacheprovider --tb=short tests/test_automatic_indexing.py
```

**7 passed**, two existing dependency deprecation warnings, 111.65 seconds.
Coverage includes default compilation, no-config bootstrap, unpublished exclusion,
actual v1/v2 search and authenticated context release, updates/deletion without a
new generation, foreign-tenant status isolation, concurrent discovery/claim, expired
lease fencing and resume, drift immediately before activation, credential
revocation/rotation, a two-chunk import with an invalid record, transient engine
failure recovery, and terminal engine failure without activation. The existing
dependency inventory audit completed with the test fixtures cleaned.

A fresh disposable database completed `alembic upgrade head`, `alembic downgrade
0086`, then `alembic upgrade head`, exit zero. The final schema was 0087 and included
the worker's tenant-scoped ownership read policy. Existing setup history prevents
a destructive downgrade. Missing, fresh and stale heartbeat smoke checks passed.
Changed-file Ruff lint/format and strict typing across 153 source files passed.
The final local Compose startup passed with all runtime services healthy, including
the indexer and reconciler after the lightweight heartbeat-probe repair.
No whole-application regression or
performance qualification is claimed.

Development failures were corrected before the final run: the initial worker
could not read import metadata or lifecycle ownership under its existing grants;
the final migration supplies a tenant-scoped readiness function and a SELECT-only
ownership policy. Test setup initially ran before OpenSearch became healthy; test
helpers initially attempted to edit terminal lifecycle evidence, omitted companion
facet-policy cleanup, and used a wrong publication revision. Those harness defects
were corrected without weakening production assertions, fences or deadlines.

## Live Swagger result

The retained `swagger-pilot` tenant used its previously saved `catalog-default`
revision 1. Its coordinator completed setup and activated generation
`2864cff1-8140-4d88-845a-50e7e8bc43ab`. Swagger returned HTTP 200 and `status: ready`.
Publishing `pilot-item-001` through the ordinary mutation API returned HTTP 202;
the existing workers propagated the change into that same serving generation.
`POST /v2/search` with `{"q":"Saffron","size":20}` returned HTTP 200 and exactly
`pilot-item-001`, titled `Persian saffron tea`, with no retained context.

The local API explicitly enables indexed serving for this functional trial. The
earlier benchmark project's containers and data were not changed. See
[the operating contract](AUTOMATIC_INDEXING.md) for rollout and recovery boundaries.
