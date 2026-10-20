"""Render final measured Phase3.5 report only after all validation has finished."""

import json
import re

from qualification.kafka.phase35_analyze import EVIDENCE
from qualification.kafka.qualify_deferred_after_bootstrap import ROOT


def main():
    analysis = json.loads((EVIDENCE / "analysis.json").read_text())
    verification = json.loads((EVIDENCE / "final-verification.json").read_text())
    assert verification["passed"]
    full = json.loads((EVIDENCE / "isolated-full-suite-result.json").read_text())
    assert full["exit"] == 0
    full_summary = next(
        line
        for line in reversed((EVIDENCE / "isolated-full-suite.log").read_text().splitlines())
        if re.search(r"\d+ passed", line)
    )
    candidate = (EVIDENCE / "final-facet-snapshot-image.txt").read_text().strip()
    control = (EVIDENCE / "final-baseline83-image.txt").read_text().strip()
    runs = {name: value for name, value in analysis.items() if "summary" in value}
    total = sum(r["summary"]["attempted"] for r in runs.values())
    correct = sum(r["summary"]["successful"] for r in runs.values())

    def table(names):
        lines = [
            "|Run|Users|Correct/attempts|Ops/s|p50 ms|p95 ms|p99 ms|All original gates|",
            "|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for name in names:
            s = runs[name]["summary"]
            lines.append(
                f"|{name}|{s['users']}|{s['successful']}/{s['attempted']}|{s['successful_operations_per_second']:.2f}|{s['operation_p50_ms']:.1f}|{s['operation_p95_ms']:.1f}|{s['operation_p99_ms']:.1f}|{'PASS' if s['passed'] else 'FAIL'}|"
            )
        return "\n".join(lines)

    primary = ["final-control-r1", "final-candidate-r1", "final-candidate-r2", "final-control-r2"]
    native_primary = [
        "final-native-control-r1",
        "final-native-candidate-r1",
        "final-native-candidate-r2",
        "final-native-control-r2",
    ]
    resources = [
        "|Run|API CPU cores|API throttled s|API sampled peak MiB|Host busy %|Host CPU PSI some s|",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in primary + native_primary:
        r = runs[name]
        api, host = r["resources"]["api"], r["host"]
        resources.append(
            f"|{name}|{api['cpu_core_equivalents']:.3f}|{api['throttled_seconds']:.2f}|{api['peak_memory_bytes'] / 1048576:.1f}|{host['cpu_busy_fraction'] * 100:.1f}|{host['cpu_pressure_some_seconds']:.2f}|"
        )
    comparison = ["|Pair / query|Control p95/p99 ms|Candidate p95/p99 ms|", "|---|---:|---:|"]
    for number in (1, 2):
        before, after = (
            runs[f"final-control-r{number}"]["summary"],
            runs[f"final-candidate-r{number}"]["summary"],
        )
        comparison.append(
            f"|{number} / aggregate|{before['operation_p95_ms']:.1f}/{before['operation_p99_ms']:.1f}|{after['operation_p95_ms']:.1f}/{after['operation_p99_ms']:.1f}|"
        )
        for case in before["cases"]:
            a, b = before["cases"][case], after["cases"][case]
            comparison.append(
                f"|{number} / {case}|{a['p95_ms']:.1f}/{a['p99_ms']:.1f}|{b['p95_ms']:.1f}/{b['p99_ms']:.1f}|"
            )
    native_comparison = [
        "|Native pair / query|Control p95/p99 ms|Candidate p95/p99 ms|",
        "|---|---:|---:|",
    ]
    for number in (1, 2):
        before = runs[f"final-native-control-r{number}"]["summary"]
        after = runs[f"final-native-candidate-r{number}"]["summary"]
        native_comparison.append(
            f"|{number} / aggregate|{before['operation_p95_ms']:.1f}/{before['operation_p99_ms']:.1f}|{after['operation_p95_ms']:.1f}/{after['operation_p99_ms']:.1f}|"
        )
        for case in before["cases"]:
            a, b = before["cases"][case], after["cases"][case]
            native_comparison.append(
                f"|{number} / {case}|{a['p95_ms']:.1f}/{a['p99_ms']:.1f}|{b['p95_ms']:.1f}/{b['p99_ms']:.1f}|"
            )
    restart = json.loads(
        (EVIDENCE / "final-candidate-native-restart/cursor-restart-result.json").read_text()
    )
    assert restart["passed"]
    throughput = "; ".join(
        f"{runs[f'final-control-r{n}']['summary']['successful_operations_per_second']:.2f}→{runs[f'final-candidate-r{n}']['summary']['successful_operations_per_second']:.2f}"
        for n in (1, 2)
    )
    focus_log = (EVIDENCE / "final-focused-tests.log").read_text()
    focus_summary = next(
        line for line in reversed(focus_log.splitlines()) if re.search(r"\d+ passed", line)
    )
    detail_summary = runs["final-candidate-detail"]["summary"]
    cpu = json.loads((EVIDENCE / "final-facet-metadata-cpu.json").read_text())
    cpu_rows = "\n".join(
        f"|{n}|{row['persisted']}|{row['encode_cpu_ms']:.4f}|{format(row['restore_cpu_ms'], '.4f') if row['restore_cpu_ms'] is not None else 'not stored'}|"
        for n, row in cpu.items()
    )
    small_names = ["final-candidate-n500-u1", "final-candidate-n500-u5", "final-candidate-n500-u15"]
    small_names += [
        f"final-candidate-n500-u{u}-r2" for u in (1, 5) if f"final-candidate-n500-u{u}-r2" in runs
    ]
    small_names += ["candidate-n500-u1", "candidate-n500-u1-r2", "candidate-n500-u15"]
    text = f"""# Phase 3.5 — Search and pagination stabilization

Campaign started: 2026-10-19 (UTC timestamps are retained per run). **Engineering COMPLETE; original performance qualification FAILED.** Phase 4A was not started. Raw evidence and exact commands: [phase-3.5](../evidence/phase-3.5/).

## A. Executive result

Retained a focused optimization: exact public facet buckets and completeness metadata are persisted once in the existing owned PIT cursor, then reused across continuation/replay/final pages. The measured ordinary bounded-facet pagination operation executes **8→6 OpenSearch requests**, with continuation aggregation requests **2→0**. The final interleaved 120-second control/candidate pairs and every query outcome are reported below; no preliminary image is substituted for final-image qualification. Original latency qualification remains failed.

Across all {len(runs)} timed workloads, **{correct:,}/{total:,}** operations satisfied the original response assertions, including required authenticated release. This correctness result is separate from failed latency qualification. A single-user 5K outlier also exposed a directly observed PostgreSQL `COMMIT/WalSync` stall; it is retained rather than excluded. The full repository regression passes: **{full_summary.strip()}**.

## B. Starting baseline and identities

The actual starting image was `sha256:b1debec4545fac76e37d36a5aa56b7b903a50098f0896ec386d405a79f60ffd7`, queried locally before traffic; schema **0082**. The inherited worktree contains Phase 1–3 implementation beyond HEAD `1ce46714f4adfae4e709f2accf3020359f1a3a9c`. [starting-status.txt](../evidence/phase-3.5/starting-status.txt) and [inherited-manifest.json](../evidence/phase-3.5/inherited-manifest.json) freeze its real bytes.

All timed search runs retained **two workers × pool three, six combined connections, overflow zero**, shared API **1.5 CPUs / 768 MiB**. PostgreSQL 1.25 CPUs / 1 GiB; OpenSearch 2 CPUs / 3 GiB / 1 GiB heap; Kafka 1 CPU / 1.5 GiB; driver 0.5 CPU / 512 MiB; observer 0.25 CPU / 256 MiB. No quota sensitivity or new serving infrastructure was used. Disposable existing correctness-test roles are described in section O. Existing runtime versions and per-worker initialization remain those verified in Phase 3.

Fresh full indexed-content/identity and current offer eligibility scans pass for all three 5K and all three 500-product tenants. No retained catalog data, validity windows or indexing work was modified. The 50K expiry/metadata-only failure remains untouched.

Historical Phase 3 D p95/p99 were 554.0/844.0 and 520.9/753.4 ms; pagination 775.9/1081.9 and 745.4/993.1 ms. Those failures remain historical, rather than being mixed into a matched speedup estimate.

Controlled comparison images share schema **0083**, its readiness marker, migrations, settings and dependency base. The control search module is byte-identical to Phase 3. An assertion verifies that the only production source difference between the comparison images is `search/indexed.py`; every candidate manifest path matches the host and every actual API image path matches its frozen manifest. Different baked test-file versions do not execute in timed serving.

- Control: `{control}`; [manifest](../evidence/phase-3.5/final-baseline83-source-manifest.json).
- Selected candidate: `{candidate}`; [manifest](../evidence/phase-3.5/final-facet-snapshot-source-manifest.json).
- [Scoped source diff](../evidence/phase-3.5/final-indexed-source-change.diff) is against the inherited Phase 3 module, not Git HEAD.

## C. Correlated pagination cost breakdown

[exclusive-pagination-cost-map.json](../evidence/phase-3.5/exclusive-pagination-cost-map.json) joins each logical operation's first page, continuation and release to server-generated request IDs. It partitions SQL, commit, pure pool queue, facet adapter, other adapter and residual intervals. [pagination-attribution.json](../evidence/phase-3.5/pagination-attribution.json) retains nested initial/final transactions, connection hold, cursor persistence, parsing, facets, thread dispatch, PIT creation/closure and other envelopes. No independent stage percentiles are added.

For 56 original-image baseline pagination operations, mean exclusive contributions were server residual 103.0 ms, application SQL 83.1 ms, other engine adapter 60.8 ms, facet adapter 56.9 ms, commit 37.3 ms, client/transport/assertion residual 30.3 ms and pure queue 7.0 ms. Residuals contain runtime, pre-ping, dispatch, transport and scheduling; they are not asserted to be pure Python CPU or network time.

Baseline first/continuation HTTP medians were 116.6/110.0 ms; initial authority through commit 25.8/27.8 ms, final 20.6/17.8 ms, facet envelopes 26.1/20.1 ms, cursor persistence calls 3.5/1.8 ms. Release HTTP median was 29.9 ms, PIT close 4.9 ms. Raw detailed logs retain chronological events, engine took, response processing, every request and all outliers. Detailed short windows are attribution evidence, not matched capacity controls.

## D. Exact facet semantics and durable reuse

Facets enumerate the full filtered query at a fixed PIT, frozen commercial-validity time and suppression context. They do not depend on page membership, search_after or the set of already emitted grouped representatives. Offer/attribute nesting retains reverse-nested root item counts. Only the public top buckets and honest completeness metadata are stored, not the result catalog.

Migration **0083** adds nullable `facet_snapshot jsonb` to `indexed_search_session`, with a database **64 KiB** serialized limit. The existing private invoker/VOLATILE helper inserts it in the same session-persistence statement/transaction. The initial session write includes the bounded JSONB payload; complete-operation timing includes that persistence cost. RLS, grants, quota locking/counting, boundary/group writes, delete/expiry cascades and lost-ack recovery remain intact. The application checks a conservative JSON/UTF-8 size bound before model dumping or JSON encoding, leaving representation room under the database and aggregate caps. Oversize public responses do not allocate a cache copy. Escaping and Unicode boundary tests cover this preflight. Empty-facet, legacy and oversize cursors recompute exactly; supported searches are not rejected merely because reuse is unavailable.

The enclosing immutable session binds tenant, source, authenticated principal/credential, generation/version/epoch, verified compiled digest, request fingerprint, suppression hash, PIT, frozen time and fixed expiry. Fingerprinting includes query/filters, facet selection, size/sort and relevant grouping/currency/scale. Both fresh initial and final authority checks remain. Restored bucket/metadata models are strict fresh objects; no process cache, stale global cache or authority cache exists. Public response fields, exact counts, completeness flags and cursor expiry are unchanged.

## E. OpenSearch execution investigation

[opensearch-exchanges.json](../evidence/phase-3.5/opensearch-exchanges.json) reports adapter requests, facet requests, wall time and engine took separately, including per-query counts in the light runs. For the measured ordinary bounded-facet pagination operations, first/continuation/release counts are **4/3/1→4/1/1**. The final candidate diagnostic is {detail_summary["successful"]}/{detail_summary["attempted"]} correct; its actual latency gates are retained in the tables.

First-page exact enumeration is unchanged: independent after_key boundaries, four-facet batches, reverse-nested counts, all-shard success, bounded response/aggregate bytes and bucket limits. Reuse removes the whole continuation enumeration, including its otherwise necessary terminal request. Empty-tail checks remain when computation is required. Exact hit totals are still obtained from the same PIT on every page; no approximation is introduced.

Reviewed persistent per-worker HTTPX client lifetime/pooling, streamed response limits, JSON decoding, PIT create/close and exact totals. Combining hits with first-page aggregation changes shared response-size and failure boundaries and needs a separately controlled benefit; it was not added to this scoped change. No client dependency or transport semantics changed. Adapter-minus-took includes transport/runtime/response work and is not labeled pure network delay; isolated JSON parsing CPU was not established by these traces.

## F. Python/application investigation

Existing request dependency, artifact verification, query construction, parsing, SQL processing, dispatch/loop scheduling and serialization residuals remain visible in the correlated traces. Query compilation/signing are small relative to control/adapter envelopes; no GIL-only explanation is claimed. The source change adds only bounded metadata encode/restore and avoids all such work for requests without facets.

[final-facet-metadata-cpu.json](../evidence/phase-3.5/final-facet-metadata-cpu.json) records 200 thread-CPU samples per size for one requested facet. The zero-bucket row still requests that facet:

|Buckets|Stored|Encode median CPU ms|Restore median CPU ms|
|---|---|---:|---:|
{cpu_rows}

These are diagnostics, not operation-latency predictions. The final conservative bound may decline to cache a large response even when its eventual serialized size would fit; exact recomputation preserves the public result. [encoder-memory-comparison.json](../evidence/phase-3.5/encoder-memory-comparison.json) isolates prepared public models from extra cache allocation: a four-facet × 1,000-bucket oversized response drops from 9,160,444 to 322 extra traced bytes. Both variants return no stored snapshot; tracemalloc perturbs CPU. The preliminary encoder's full-copy behavior is rejected and is not the final candidate. No async migration, worker increase, API type change or speculative serialization refactor was retained.

## G. PostgreSQL control-plane preservation

Ordinary first-page application SQL remains **6/7**, continuation **8**, explicit release **2**; a two-page operation plus release remains **17 statements / five transactions and checkouts**. No extra statement is introduced by facet storage or restore. Both live authentication/authority boundaries, admission acquisition/release, immediate revocation, credential rotation, suppression, activation/rollback and fixed expiry remain.

These are application-visible statement counts, not an invented total of wire packets: pre-ping, implicit BEGIN, commit and driver protocol exchanges are additional. Pool checkout includes readiness/pre-ping; detailed pure-queue spans are separate. No PostgreSQL connection is held during engine calls. Tests and captured counters assert zero canonical product verification/reconstruction, canonical facets and full matching-set reconstruction.

A first 5K/u1 run was 100/100 correct but failed p99 at **2,255.9 ms**, with a **6,280.8 ms** pagination operation. Its first/continuation/release commit envelopes were about **1,363/4,026/712 ms**, while continuation engine work was **12.7 ms**. The matching observer recorded **24 active COMMIT/WalSync samples, no blockers**. PostgreSQL defines this as WAL waiting to reach durable storage ([official PostgreSQL 17 wait events](https://www.postgresql.org/docs/17/monitoring-stats.html#WAIT-EVENT-IO-TABLE)). [commit-tail-investigation.json](../evidence/phase-3.5/commit-tail-investigation.json) preserves the operation, request IDs and surrounding states. The bounding 9.78-second resource window adds about 5.26 seconds of PostgreSQL full I/O pressure, database CPU only 0.092 cores and 0.0046 seconds of database throttling; host disk read/write await averages 48.8 ms. These sampled bounds corroborate I/O waiting without isolating the device/VM cause. This establishes the immediate wait, not the physical device/VM root cause. Durability settings and required commits were not weakened. The read-only [protected settings capture](../evidence/phase-3.5/protected-postgresql-settings.json) confirms fsync, synchronous_commit and full_page_writes are on, wal_sync_method is fdatasync and max_connections remains64. The later bounded control/u1 and candidate/u1 repeat are both reported below; the original failure is retained.

## H. Correctness and security evidence

- Final selected-pool-three focused suite: **{focus_summary.strip()}**; `final-focused-tests-result.json` and its configuration preserve the exact command/environment. The earlier default-pool focused run was 80 passed / 2 upstream warnings; the earlier final-snapshot run was 13 passed. These are preliminary evidence, not substitutes for final-image checks.
- Snapshot tests cover empty/sparse/oversize metadata, preallocation refusal, escaping/Unicode, strict corruption rejection, first/continuation/replay/final/release, foreign source/query, fixed expiry, connection replacement, legacy fallback and mid-continuation revocation/rotation/suppression.
- Migration round-trips: **2 passed**, 10 upstream warnings; repeated 0082↔0083 validates schema/ACL/RLS and invoker/VOLATILE helper preservation. The historical Phase 2 test explicitly targets 0082 rather than future head, retaining its original guarantee; no existing assertion was weakened.
- Existing focused coverage includes authentication/isolation, exact/grouped/nested facets, generation/security/config binding and corruption, quota/concurrent pagination, expiry/cleanup, OpenSearch failure and lost commit acknowledgements. Full suite below rechecks all stabilized-source contracts.
- Native public-API probe kills and replaces both workers while a durable cursor exists, then verifies continuation/replay/exact facets/generation/release. This is a between-request replacement guarantee, not an untested in-flight transaction retry claim. [restart result](../evidence/phase-3.5/final-candidate-native-restart/cursor-restart-result.json).
- Ruff, format and strict mypy pass; exact commands/results are in `final-static-results.json` and the current helper-inclusive `completion-static-results.json`. Full-suite counts overlap focused counts; they are not added as unique tests.

## I. 5K results

All rows use three unchanged eligible catalogs, original cases, one-second think time, complete releases and original tenant/query gates, for 120 seconds. Rows prefixed `final-candidate-` use the allocation-bounded final image31379c6; all control rows use the schema83 control imageed867c4. Unprefixed candidate failures/repeats use preliminary e4ba519 and remain explicitly identified; the conservative allocation preflight is the only subsequent search-source change.

{table(primary + ["final-candidate-n5000-u1", "final-candidate-n5000-u5", "candidate-n5000-u1", "candidate-n5000-u5", "control-n5000-u1", "candidate-n5000-u1-r2"])}

Every tenant/query p50/p95/p99, success and gate is published in [cohort-and-resource-tables.md](../evidence/phase-3.5/cohort-and-resource-tables.md). Tenant×query distributions, first/continuation/release timing and all samples remain in `analysis.json` and each `load.json`. A later passing repeat never relabels the original WAL-stall failure.

The separate native/default-off 15-user comparison uses the actual production entrypoint with aggregate and detailed capture disabled, under the same limits and frozen workload:

{table(native_primary)}

These rows do not overwrite any instrumented gate failure. Native SQL/stage counters are unavailable rather than asserted zero; the live focused tests and separate detailed captures prove those invariants.

## J. 500-product results

{table(small_names)}

Historical Phase 3 p95 at 1/5/15 users was 189.1/210.0/675.1 ms (p99 228.3/312.8/900.2 ms). The final first one-user p99 (1168.0 ms) is worse than the historical 228.3 ms; the final fifteen-user p99 (812.9 ms) is lower than the historical 900.2 ms. Both final workloads still fail required full gates, and the one-user repeat fails cohort gates even though its aggregate passes. This is not a uniform performance improvement. These historical windows are not paired controls, so no statistically established small-catalog speedup is claimed. All tenant/query gates and failures remain in the linked tables; low-count per-cohort p99 is an extreme order statistic rather than sustained-tail confidence.

## K. Benchmark validity and resource evidence

Primary order was **control1 → candidate1 → candidate2 → control2**, reducing monotonic temporal bias without claiming randomization. Actual baked images/manifests, limits, worker/pool identities and schema were checked before traffic. The original five-case driver and targets hashes are unchanged. No slow samples, failed releases, tenants, cases or startup operations were excluded. Closed-loop completion shares vary with query service time; every original cohort has its own gate.

{chr(10).join(resources)}

All service CPU/throttling/memory, host CPU/PSI/swap/disk and driver lateness are retained in the cohort/resource tables and raw `resources.jsonl`/`observer.jsonl`. Limits are shared-host ceilings, not reservations. Detailed attribution, aggregate-light comparisons and native/default-off comparisons are separately labeled. The native block tests whether qualification depends on diagnostic/factory overhead; it does not isolate a single logging cost. All background writers/indexers remained stopped; regression tests ran outside performance windows. No throughput or fairness under simultaneous Kafka indexing is inferred. Sampled memory is not a worst-case many-tenant capacity guarantee.

## L. Before/after by query

{chr(10).join(comparison)}

Final pair outcomes for every query are shown above. The preliminary e4ba pairs improved aggregate p95 705.1→596.4 and 589.5→541.5 ms, but those results do not replace final-image measurements. Successful throughput in the final pairs was {throughput} operations/s. Both gains and regressions are retained; no uniform improvement is assumed. Host pressure and quota bursts limit precise causal percentages. Candidate resource/request reduction is deterministic; original aggregate and cohort latency qualification still fails. A 500-ms exploratory pilot objective does not replace the original 400/800-ms gates.

Native/default-off per-query comparison (runtime/capture mode is kept separate from the aggregate-light table):

{chr(10).join(native_comparison)}

Native pagination p95 improved in both pairs (902.6→671.9 and 814.4→720.5 ms), while p99 was mixed: 1114.3→1096.0 ms in pair1 and **1011.3→1368.8 ms regression** in pair2. This is an explicit tail tradeoff, not a uniform latency win. The retained change has deterministic bounded-request reduction and avoids oversized cache allocations; this evidence does not establish improved p99 or production qualification.

## M. Failed experiments and setup failures

The preliminary e4ba full-suite attempt was deliberately interrupted after 95 passed, exit 2, when the allocation review found its avoidable oversize copy; it is not a full-suite PASS. Cleanup inventory matched.

The first stabilized-image full suite finished with 1 failed, 1336 passed and 3 skipped: `test_multiple_worker_processes` exceeded its unchanged 20-second child join deadline. This attempt used a 1.5-CPU/768-MiB probe runner rather than the established 2-CPU/1536-MiB full-regression runner. Observed memory events were zero and peak memory was 390950912 bytes; no OOM was observed. The timeout cause is not established. The unchanged isolated case also timed out under that profile. Diagnostic 12-second child stacks show Python imports/compilation and model construction before database work. With bytecode precompiled to a temporary container directory, the unchanged isolated case passes (1 passed, 2 warnings, 15.10 seconds). 

The complete retained-service follow-up then finished **1 failed, 1336 passed, 3 skipped, 16 warnings and 2 cleanup errors in4463.24seconds**. Its earlier worker test passed, but an existing snapshot-apply happy-path request returned503/DURABILITY_UNAVAILABLE; its pending row was committed and fixture deletion hit a foreign-key race. The row requested_at17:54:22.035 and first cleanup error17:54:27.828 are consistent with the existing5.5-second client deadline and lost commit acknowledgement; the underlying handled SQLAlchemy exception was not logged, so that cause is an inference. Only the two recorded UUID test tenants were cleaned, with before/after evidence proving the original retained catalog/head/work inventory was restored exactly. This exposed use of the focused-check probe for a full suite. The final full regression uses the existing `tests`, `test-postgres`, `test-opensearch` and `test-migrate` roles in an isolated Compose project, immutable final image and established resource limits; all prior failed attempts remain retained. This establishes import/startup overhead in the captured attempts without attributing every earlier timeout to a single cause. See [regression-harness-decision.md](../evidence/phase-3.5/regression-harness-decision.md). 

All failed latency/cohort outcomes remain in raw results, including the 5K/u1 WAL-stall sample and every 15-user primary failure. No expensive query was removed. Two early build attempts failed before producing a candidate: an image ID was interpreted as a FROM registry reference, and the control's source was excluded by `.dockerignore`; a verified new local base alias and temporary build context corrected them without changing historical tags. The initial baseline setup stopped before traffic while the read-only coverage probe was active. Initial migration tests lacked the required worker bootstrap environment; a new pure test initially supplied an invalid Settings bound. Corrected reruns and original failures are all retained. One approval-review usage failure was resolved on user continuation without bypassing review.

Rejected source changes: authority caching/commit removal, asynchronous durability, pre-ping removal, process/quota increases and broad sync-to-async migration lack acceptable semantics/evidence here. Hits/aggregation fusion remains a separately measurable subsequent experiment, rather than an unproved retained optimization.

## N. Remaining performance problems and next actions

Pagination still fails original tail gates after two redundant engine requests are removed. Required control/commit, host/quota scheduling, first-page exact enumeration and adapter/response overhead remain measurable. The single-user event now supplies direct COMMIT/WalSync evidence; the underlying storage/VM cause remains unresolved. Next bounded work should correlate PostgreSQL WAL/IO counters and VM/block synchronization latency around trigger-captured outliers without disabling durability, then separately test first-hit/facet request fusion with unchanged response/error bounds. Do not add connections, CPU entitlement or services based on one outlier. No repeated identical full matrix or unbounded refactor is recommended.

## O. Full repository regression

Fresh stabilized-candidate result: **{full_summary.strip()}**, exit **{full["exit"]}**, controller elapsed **{full["elapsed_seconds"]:.2f} s**. [isolated-full-suite.log](../evidence/phase-3.5/isolated-full-suite.log) and [isolated-full-suite-result.json](../evidence/phase-3.5/isolated-full-suite-result.json) retain the exact command, warnings and skip reasons. The runner uses the repository’s existing isolated full-suite roles: tests2CPU/1536MiB, pool5 for default-specific tests, PostgreSQL1.25CPU/1GiB and OpenSearch2CPU/3GiB with1GiB heap. The same immutable final image and unchanged assertions execute against disposable test dependencies. The existing tests role enables writable temporary bytecode caching; explicit precompilation uses that temporary cache before pytest. This is regression preparation, with no production code or performance-campaign change. The unchanged previously failing snapshot case passes separately:1passed,2warnings in3.94seconds. [Runtime verification](../evidence/phase-3.5/isolated-runtime-verification.json) checks the actual image, schema, CPU/memory limits and cache flags. The two test dependencies are removed after the run; retained serving services and catalogs remain unchanged. Qualification API/driver limits remain fixed. It ran after all performance windows. Full-suite dependency inventory before/after and the session-wide resource audit confirm test-owned resources were cleaned. No historical full-suite result is substituted for this run.

## P. Reproducible Phase 4A handoff

Selected image **`{candidate}`**, native schema **0083**, two Uvicorn workers × pool3, overflow0, API1.5CPU/768MiB and unchanged infrastructure/driver ceilings above. The qualification overlay pins application roles consistently; `SEARCH_INDEXED_ENABLED` remains an explicit opt-in. Native command: `uvicorn search_platform.main:app --host 0.0.0.0 --port 8000 --workers 2 --limit-concurrency 128 --no-access-log`. Per-worker clients/engines are created after worker startup.

The exact original base image must exist locally; `python3 -m qualification.kafka.phase35_build` rebuilds control/candidate offline from verified base bytes without changing historical tags. A rebuilt image receives its own verified identity; do not silently substitute the stale development tag. The existing private pilot environment and retained fixture state are required and are not copied into public evidence.

A new, unique-label candidate measurement is reproducible with:

```text
python3 -m qualification.kafka.phase35_campaign --label phase35-reproduce-unique --image {candidate} --schema 0083 --pools 3,3 --count 5000 --users 15 --seconds 120 --light --source-manifest docs/architecture/kafka-search-migration/evidence/phase-3.5/final-facet-snapshot-source-manifest.json
```

The exact isolated full-suite command and configuration are in `isolated-full-suite-result.json` and `isolated-regression-configuration.json`; `qualification.kafka.phase35_isolated_regression` records setup, migration, the unchanged previously failing snapshot case, full suite, disposal and retained inventory. For a future replay, choose fresh project/container/evidence labels before invoking this helper, which refuses to replace existing configuration/logs. The earlier retained-probe helper `phase35_regression` remains investigation evidence. This is distinct from the fixed-resource performance command above.

Recheck current eligibility with the read-only coverage scanner before future traffic; use a fresh output directory. Keep the five cases, result sizes, one-second post-operation think time and every release/tenant/query gate. Raw plans and commands permit exact replay with new labels. Schema0083 is nullable/backward compatible for old cursor rows; rollback restores the old helper and recomputation path.

Phase 4A may subsequently introduce three small startups/two medium catalogs, tenant fairness, controlled synthetic validity repair and concurrent Kafka freshness/resource isolation under a separately verified global connection budget. The existing50K expiry/PRD-NEW evidence and canonical inventories remain unchanged. No category prediction, embeddings, ML, tenant placement or new serving database/search/cache service was introduced. This is an exact failed-qualification baseline, not a release PASS. **Stop before Phase 4A.**

## Q. Worktree preservation

[final-verification.json](../evidence/phase-3.5/final-verification.json) passes: every unrelated inherited path is byte-identical; TASKS/PROGRESS and the decisions ledger retain their complete starting prefixes; all retained catalog/head/work/config inventories match. Forced RLS and invoker privileges remain intact; active cursor sessions, request leases and other client transactions are zero. Only the original healthy PostgreSQL/OpenSearch/Kafka services remain running. Scoped inherited changes are indexed facet reuse, schema marker, explicit historical-migration test target, qualification image and appended ledgers/decisions. Migration0083, tests, helpers, report and evidence are new. No reset, stash, unrelated overwrite, commit or push occurred.
"""
    (
        ROOT / "docs/architecture/kafka-search-migration/performance/PHASE-3.5-STABILIZATION.md"
    ).write_text(text)


if __name__ == "__main__":
    main()
