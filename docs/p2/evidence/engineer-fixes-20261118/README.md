# Engineering verification — 2026-11-18

Phase 2 Step 3 database diagnostics fixes are implemented. These checks verify
correctness and observability; they do not qualify capacity or instrumentation
overhead. See [the engineering report](../../DATABASE_DIAGNOSTICS_FIXES.md).

## Final results

- [Final verification](verification-final.json) records current identities and
  the final results. [Earlier verification](verification-base.json) preserves the
  earlier 68-test checkpoint and the live-test source phase distinction.
- [84 focused tests](unit-tests-complete.xml) and [10 real dependency tests](live-tests-final/tests.xml)
  passed with zero failures, errors or skips. The unchanged resource guard passed
  in the isolated live runner. Scoped Ruff, formatting and strict Mypy passed.
- [Fixture](fixture-smoke/fixture.json): supported HTTP ingestion/publication,
  durable worker processing and full content audit passed for six products and
  48 offers across one operator and one prepaid customer tenant.
- [HTTP totals](http-verification-totals.json): 168 ON and 140 OFF requests passed,
  including ordinary/protected first pages, hit/facet continuation and release.
  Both modes renewed both credential types and verified all eight workers.
- [Raw ON requests](http-verified-on/requests.jsonl) correlate with all 168
  [raw query traces](query-capture-verified-on/). The [selection manifest](query-capture-selection.json)
  records unchanged selected lines and excludes eight prior-attempt requests.
  Seven workers served these requests; all eight had live capture proof.
- [Query timing table](query-summary-verified-on/QUERY_TIMINGS.md) and
  [JSON summary](query-summary-verified-on/query-summary.json) retain 1,246 SQL
  calls, with no missing requests, dropped events, truncated or missing templates.
- [ON resources](resources-verified-on.jsonl) and [OFF resources](resources-verified-off.jsonl)
  each retain 55 one-second samples, zero incomplete samples and zero missed slots.
- [Cleanup](cleanup-final.json): zero pending billing/context rows; exact owned
  indexes and Docker resources removed; 21 original services running with healthy
  configured checks and application readiness 200 on ports 8000, 8001 and 8003.
- [Admin restoration](admin-restoration.json): private backup before additive
  schema 0090→0091 migration; readiness restored from 503 to 200.

## Measurement limits

Successful HTTP checks kept the original workloads running and used two-second
warmups and four-second measured windows. ON used one/five users; OFF used the
matching five-user level. Fixture size, durations and interference preclude
performance acceptance. Timings are client-driver elapsed intervals, including
transport/waiting. Connection hold overlaps SQL and commit; phase percentiles must
not be added. Low sample counts do not establish tail latency.

[Functional source/configuration](measurement-source-functional.json) and
[boundary](boundary-functional.json) freeze the measured application and resource
settings. The owned test API used a thirty-second worker startup grace period.
SQL templates are redacted; credentials, raw parameters, bearer tokens, context
tokens and cursors are not part of the new evidence.

## Preserved failed attempts

Earlier XML, `http-smoke-on*`, `http-verified-on.startup`, `resources-on*`,
`resources-verified-on.jsonl.startup`, and restoration records retain their
original failed/partial outcomes. Docker missing exit events required runtime
recovery. [Sampler investigation](resource-sampler-investigation.json) distinguishes
Docker exec failures from database timing. [Forward repair](continuation-forward-repair.json)
and [OFF startup attempt](off-startup-attempt.json) record temporary controller
and cold-start issues; the final HTTP and cleanup artifacts supersede their
disposition without changing their contents.

[Historical redaction](historical-redaction.json) and
[report correction](historical-report-correction.json) describe sanitization and
the old report's partial-result notice. Unchanged originals and database backups
remain private. Full-size independent QA is still required.
