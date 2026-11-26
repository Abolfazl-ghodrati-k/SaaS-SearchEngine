# Step 6 completion evidence

2026-11-24, Asia/Tehran. **Development complete; no deployment or production
relevance/load claim.** Delivered scope: [explicit text matching](../../TEXT_MATCHING.md).

## Backend

All **180 selected cases** passed across verified runs, including **64 new Step 6
cases**. The main run passed 171, then stopped at a legacy V1 assertion expecting
`canonical_verified_pit_matches` while the runner forced indexed serving. That
path correctly returns `indexed_pit_matches`. The remaining nine cases passed
with the original legacy runner flags. Their contextual fixtures independently
enable indexed serving where required. No application, migration, fixture or
assertion changed between runs. This was not one uninterrupted green 180-case run.

- [Verification and counts](backend/verification.json)
- [Main run with retained runner-mode failure](backend/pytest-main-harness-mismatch.log)
- [Corrected nine-case continuation](backend/pytest-continuation.log)
- [Exact selected cases](backend/collection.log) and [targets](backend/selected-tests.json)
- [Scoped static checks](backend/static-checks.json): Ruff, formatting, strict mypy
  on ten source files with silent imported-module following, and whitespace
- [Backend source manifest](backend-source-manifest.json) and
  [source reconciliation](source-reconciliation.json)
- [Environment and verified schema](backend/environment.json): revision 0097,
  real PostgreSQL and [OpenSearch 3.8.0](engine-version.json)

The new tests cover default request/body compatibility, strict mode validation,
analyzed phrase order and Persian normalization, final-only prefix, positional
two-word fuzzy limits, numeric/unit/code protection, exact keyword clauses,
aliases and Step 5 interactions, same-offer/typed/source/category filtering,
tenant and suppression boundaries, pinned mode/policy/replay, and real prepaid
quotes, debits, invalid-input rejection and idempotency. The migration tests
exercise old request bytes, closed enum types, privileges, invoker/search path,
foreign-tenant rejection, round trips and live/expired session/lease downgrade
guards, including explicit default values.

The observed ungrouped strict V2 request used **one engine search, seven SQL
statements and zero checked-out database connections during engine I/O**. This
checks request structure and budgets, not engine CPU or latency. Grouped and
facet paths retain their separate established call patterns. The original
dependency resource audit stayed enabled and passed teardown in both runs.

The correctness runner used four CPU cores and 2 GiB memory; its owned PostgreSQL
used 1.25 CPU cores and 1 GiB. The existing engine was shared. These are test
limits, not a qualified serving envelope.

Earlier unit development exposed three assertions that assumed title was the
first compiled field; the fixture sorts its identifier field first. Tests now
select the title clause by field name, preserving runtime behavior. The retained
main-run failure above is separately identified as a harness mode mismatch.

## Customer panel

[Verification](customer-panel/verification.json) records passing format,
architecture (**623 source files**, at most 100 lines per file), types, lint,
**108 tests** and production build. Eleven tests are new for Step 6. The
[browser report](customer-panel/browser-report.json) and
[responsive report](customer-panel/responsive-report.json) cover English/Persian,
keyboard interaction across all five choices, disabled incompatible spelling
controls, free mode editing, explicit ordinary-priced execution, accepted-mode
pinning and desktop/390px mobile layouts. No browser console/page error or
horizontal overflow was observed.

The [source manifest](customer-panel/source-manifest.json) covers 628 inputs and
matches the final build and browser source. Independent review found and fixed
repeated-word fuzzy eligibility that initially reused a word-set budget; final
tests use token positions. See [review](customer-panel/review.json).

Screenshots were recaptured at scroll position zero with blurred focus, after
an earlier full-page capture retained scroll/focus artifacts. Assertions verify
desktop sidebar top, hidden skip link and viewport width. Agent and root visual
inspection found no layout defect. The build and source did not change; see
[recapture report](customer-panel/recapture-report.json).

- [English all words](customer-panel/en-all-words.png),
  [English phrase](customer-panel/en-phrase.png),
  [English mobile](customer-panel/en-mobile-fuzzy.png)
- [Persian all words](customer-panel/fa-all-words.png),
  [Persian phrase](customer-panel/fa-phrase.png),
  [Persian mobile](customer-panel/fa-mobile-fuzzy.png)

Browser/demo matching is UI evidence. The demo retains its historical default
substring/AND behavior and approximates token matching in the new modes; it does
not reproduce every OpenSearch language-analysis rule. Real-engine tests above
establish the delivered backend behavior within their bounded corpus.

## Cleanup and remaining qualification

[Cleanup](backend/cleanup.json) removed four owned containers, their network and
PostgreSQL volume, and three temporary credential files, with zero owned Docker
resources remaining. Six pre-existing containers retained identity, running
state, start time and restart count through cleanup. The customer server and
browsers were stopped, the port closed and private demo sessions removed. Evidence
was checked for the task's temporary credentials. No commit, push, deployment or
unowned-service stop occurred.

Migration **0097** is required before running this source in an environment. Only
the isolated test database was migrated; the earlier local admin QA database
remains on 0091. Representative real-catalog judgments, coverage under bounded
term expansion and production-shaped engine CPU/latency/capacity qualification
remain outstanding. This completes Step 6 development, not all of Phase 2.
