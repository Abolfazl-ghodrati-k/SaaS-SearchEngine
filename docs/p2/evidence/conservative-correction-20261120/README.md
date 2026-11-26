# Step 5 completion evidence

2026-11-20, Asia/Tehran. UTC timestamps may fall on the previous calendar day.
**Development complete; no deployment or production relevance/load claim.**

Delivered scope: [conservative spelling alternatives](../../CONSERVATIVE_CORRECTION.md).

## Backend

All **142 selected cases** passed across verified runs. The main run passed 136
cases, then stopped at an old downgrade test that traversed intentionally
irreversible migration 0090 before reaching the intended 0085 guard. The test was
corrected to run that actual guard in a rolled-back transaction. The targeted
continuation passed the remaining six cases with no failures or skips. This was
not one uninterrupted green 142-case invocation. All 66 new Step 5 cases passed
in the main run.

- [Verification and scope](backend/verification.json)
- [Main run, including its retained failure](backend/pytest-main-legacy-failure.log)
- [Corrected continuation](backend/pytest-continuation.log)
- [Final scoped static checks](backend/static-checks.json)
- [Main-run source manifest](backend-source-main-run.json)
- [Final source manifest](backend-source-manifest.json)
- [Actual engine version](engine-version.json): OpenSearch 3.8.0

Only `tests/test_contextual_facet_journeys.py` changed between main and
continuation; application and migration inputs match. The final backend manifest
covers 497 inputs with identity
`3d0bc4aab96a3a11d3280e1945ccc53898b29a4ecdbdf9115f3bc525ff853532`.

Earlier development failures are retained separately: a SQLAlchemy JSON-literal
bind in the new migration test, missing commercial freshness in the reused
category-capable fixture, and an incorrect multiword AND expectation where
existing search uses OR. The fixes changed test setup/oracles, preserving serving
and migration protections. See `backend/pytest-*-failed.log` and
`backend/pytest-focus.log`; credentials are redacted.

The real-engine feature checks cover Persian/English alternatives, unchanged
original results/facets, one search plus seven SQL statements, no database
connection during engine I/O, structured/nested/category scope, protected values,
suppression changes, ambiguity/overflow, malformed candidates, cursor-only
continuations, unchanged quote components, real prepaid debit and cached replay.
Migration checks cover strict booleans, original bytes, privileges and guarded
rollback. Original dependency resource audits stayed enabled and reported no
resource leak.

The isolated correctness runner used four CPU cores and 2 GiB memory with an
owned 1 GiB PostgreSQL container and the existing engine. This is not a serving
envelope or a performance benchmark.

## Customer panel

[Verification](customer-panel/verification.json) records passing format,
architecture (604 files, at most 100 lines), type, lint, **97-test** and production
build gates. Ten tests are new for Step 5. The [browser report](customer-panel/browser-report.json)
covers English and Persian keyboard interaction, a default-off checkbox, original
empty results, zero selection search requests/debits, and a separate explicit
search with its ordinary debit. No console or page errors occurred.

Both screenshots were visually inspected:
[English](customer-panel/en-suggestion.png), [Persian RTL](customer-panel/fa-suggestion.png).
Browser fixtures demonstrate UI and billing behavior; their catalogue matching
is not production relevance evidence. The [full customer source manifest](customer-source-manifest.json)
covers 613 inputs; the [focused change manifest](customer-panel/source-manifest.json)
matches the agent's build/browser source.

## Cleanup and limits

[Cleanup](backend/cleanup.json) removed eight task-owned containers, the owned
network and PostgreSQL volume, and all three temporary credential files. Six
existing running containers retained their identities, running state, start time
and restart count. The customer server and browser were stopped and private demo
sessions removed. No commit, push, deployment or unowned service stop occurred.

Migration 0096 is required before running this source in an environment. The
earlier local admin QA database remains on 0091. Real catalogue judgments,
coverage of common terms that exceed the conservative candidate window, and
representative opt-in suggestion traffic remain qualification work.
