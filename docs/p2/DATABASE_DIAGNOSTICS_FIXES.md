# Database diagnostics engineering fixes

Updated: 2026-11-18. This continues Phase 2 Step 3 verification. Codex owns
implementation and fixes; Antigravity performs independent QA. The older
`pod-overhead-20261117` delivery is partial evidence, not performance acceptance.

## Changes

- The contextual journey test now independently checks the original search-core
  budget (3 SQL statements / 2 transactions), operator billing preparation (4 / 1)
  and complete route (7 / 3). Release remains 2 / 1 with no billing preparation.
  Authentication or billing was not bypassed to reduce counts.
- Opt-in diagnostics cover complete billed V2 search, facet paging and release,
  including driver SQL durations, failed statements, worker/backend identifiers,
  transaction sequence, pool acquisition/hold and completed commit/rollback calls.
  Acquisition is a client-side interval; it is not pure PostgreSQL execution time.
- Capture is bounded and reports dropped events/templates. A private per-process
  JSONL sink avoids interleaving large records from eight workers. SQL templates
  exclude parameters and literals, including ambiguous escape strings and Unicode
  dollar quotes. Diagnostics remain OFF by default.
- The fixture builder uses real HTTP acceptance/publication and durable worker
  processing, then verifies intended products/offers and full canonical,
  materialization and index agreement. It rejects nonempty or incorrectly named
  databases and checks the API belongs to the owned tenant before ingestion.
- The driver renews credentials without changing the fifteen-minute access-token
  contract, preflights both cohorts, stops on excessive failures, attempts context
  release on errors/cancellation, and records raw redacted HTTP/journey samples.
  Search RPS excludes release; latency slices retain operation/status/class.
- ON/OFF comparisons verify actual capture settings and counters in every worker,
  and require a healthy matching ON baseline. The driver no longer stops or
  recreates Docker containers or embeds development credentials.
- Resource sampling takes exact owned container IDs, uses a local Docker Unix
  socket, bounds probes and reports missed/incomplete samples. Query summaries
  join server request IDs and calculate tables from raw records; missing traces
  or dropped capture cannot be reported as complete.
- The old TestClient serial entry point now invokes the real-HTTP smoke driver.
  Saved bearer tokens, SQL parameters and cursors were redacted; unchanged originals
  and their hashes are retained privately. The old report has a partial-result notice.

## Engineering verification

The [evidence directory](evidence/engineer-fixes-20261118/) retains separate inputs
and results rather than claiming that the original failed run became successful.

- 84 focused unit/tooling tests passed, including direct HTTP connections,
  readiness preflights, safe transport-error reporting and summary integrity checks.
- 10 real PostgreSQL/OpenSearch tests passed, with zero failures, errors or skips,
  including the revised journey budget, V2 capture, failed SQL/rollback and real
  prepaid searches/replay/refunds. The unchanged resource guard passed inside an
  isolated runner. An initial diagnostics expectation failed and is retained;
  the observed facet contract is 7 SQL / 3 transactions.
- A small real fixture passed: one operator and one customer tenant, each three
  products with eight offers. Supported ingestion, activation and full content
  verification completed. This proves the fixture path, not catalog capacity.
- Scoped Ruff, formatting and strict type checks passed for the reported modules.

The local admin service was independently repaired: its QA database was backed up
before applying the existing additive 0090→0091 migration. Readiness changed from
503 to 200. See [admin restoration](evidence/engineer-fixes-20261118/admin-restoration.json).

The final short real-HTTP smoke passed with diagnostics ON (168 requests, 42
journeys) and OFF (140 requests, 35 journeys), with zero errors. Both cohorts and
ordinary/protected requests passed authentication, first pages, hit/facet
continuations and context release. Access credentials were renewed for both cohorts
in both modes. Every protected metrics snapshot covered all eight workers; ON
captured 168/168 request traces with no drops or write failures, while OFF capture
counters stayed zero. Seven workers served traced requests during ON; all eight
were verified through metrics. Each resource capture retained 55 one-second
samples with zero incomplete samples or missed slots.

These are functional checks on a six-product fixture. Original workloads remained
running during the successful checks. Warmups were two seconds and measured
windows four seconds; this does not establish throughput, tail latency, capacity
or instrumentation overhead. ON checked one and five users; OFF checked the
matching healthy five-user level. Raw results are in
[HTTP totals](evidence/engineer-fixes-20261118/http-verification-totals.json).

Observed complete-route SQL/transaction counts were stable within each operation:

| Cohort | First page | Hit continuation | Facet continuation | Release |
|---|---:|---:|---:|---:|
| Operator | 7 / 3 | 7 / 3 | 7 / 3 | 2 / 1 |
| Prepaid customer | 11 / 4 | 12 / 4 | 12 / 4 | 2 / 1 |

The original three-statement assertion measured the search core. Complete billed
routes include credential/billing preparation and, for customers, wallet work.
These counts alone do not demonstrate a database efficiency defect. The
[per-query timing table](evidence/engineer-fixes-20261118/query-summary-verified-on/QUERY_TIMINGS.md)
and [machine-readable summary](evidence/engineer-fixes-20261118/query-summary-verified-on/query-summary.json)
retain all 1,246 SQL calls, split by window, cohort, request class and operation.
Empty campaigns, missing identities/templates, truncated capture and inconsistent
trace metadata cannot be reported as complete capture.

Failed attempts remain separate: Docker missing exit events, runtime exec timeouts,
incomplete cold worker coverage and a temporary controller's stale random port.
The unchanged resource probe passed after runtime recovery. Only the owned test
API was recreated for the final check, with a thirty-second worker startup grace
period; source, CPU/memory, worker count and pool limits stayed frozen.

[Final cleanup](evidence/engineer-fixes-20261118/cleanup-final.json) verified zero
pending billing, lease, session, snapshot or cursor rows before deleting the two
exact owned indexes and owned Docker resources. All 21 original services were
running, configured health checks were healthy, and application readiness on ports
8000, 8001 and 8003 returned 200. Private backups and original redacted artifacts
remain available for audit.

## Independent QA

QA should verify the implemented tools without editing application behavior,
assertions, credentials policy or instrumentation to obtain passes:

1. Use current source at schema 0091. Run the focused diagnostic tests and real
   journey/billing tests with private disposable-dependency settings and the
   unchanged process/resource guard. Reconcile all failures, skips and identities.
2. Prepare an explicitly owned empty database and an all-role setup API. Run
   `scripts/build_experiment_fixture.py --help` and build matched cohorts using its
   supported CLI. Default shape is three tenants per cohort, 500 products and eight
   offers each; small engineering fixtures do not establish that larger shape.
   Public output and mode-0600 private credentials must have separate paths.
3. After preparation, serve search from one 4-CPU/1-GiB replica, eight workers and
   pool one per worker/zero overflow. Use a control-only API for customer credential
   refresh. Freeze dependency/driver/observer budgets and record effective settings.
4. Enable diagnostics and an existing private mode-0700 directory through
   `QUERY_DIAGNOSTIC_DIRECTORY`. Set a private `TELEMETRY_TOKEN`. Capture every
   worker's `queries-<pid>.jsonl`, protected metrics and source/configuration hashes.
5. Run `scripts/run_diagnostic_load.py` with a new output directory and explicit
   private credentials, base/auth URLs and boundary manifest. The bounded ramp is
   1/5/10/15 users, one-second think time, fifteen-second warmups and three paired
   sixty-second measured windows. Test credential rotation and stopping on errors.
   Keep scheduled load under thirty minutes; preserve failed outcomes.
6. Use `scripts/capture_diagnostic_resources.py` for one-second resource sampling.
   Perform an OFF comparison only against a successful ON level with identical
   fixture, source, resources and request mix. Reject missing worker coverage,
   dropped capture, write failures or incomplete observer evidence.
7. Generate per-query tables with `scripts/summarize_diagnostic.py`, supplying raw
   HTTP samples and the query-directory path. Report client timing boundaries,
   operation/class/sample counts, transaction and pool intervals separately. Do not
   add phase percentiles or infer billing cost solely from HTTP median differences.
8. Restore exact prior running states and health, release owned contexts and verify
   exact-owned cleanup. Report product/engineering defects back to Codex to fix.

Full-size load, production capacity and overall Phase 2 acceptance remain separate
from these focused engineering checks.
