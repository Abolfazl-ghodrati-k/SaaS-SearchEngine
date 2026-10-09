# Task 18 evidence

Task 18 status: **BLOCKED**. The declared P1 capability-parity blocker remains open.
The [audit matrix](../SEARCH_CATALOG_INGESTION_CAPABILITY_PARITY.md) identifies
implemented, tested, missing and future capabilities without narrowing P1 scope.

The continuation below supersedes the historical executable-failure and schema-head
statements. Both original failures are fixed, with their tests unchanged. Schema
head is now `0040`; required missing product capabilities still block Task 18.

## Historical runs

- `focused-first.log`: 26 passed, 3 failed, 0 skipped/errors, 2 warnings, pytest 55.18 s.
  Two new helpers incorrectly bypassed stale projection/visibility handling; the
  ZWNJ test exposed a real declared-analyzer mismatch. The original log is retained.
- `focused-second.log`: 34 passed, 2 failed, 0 skipped/errors, 2 warnings, pytest 70.72 s.
  Correct worker helpers now exercise incarnation supersession and obsolete
  visibility retry. ZWNJ matching and different-source tenant-wide search remain
  failing contract tests, without xfail/skips/weakened expected results.
- `full-suite.log` / `full-suite.json`: **698 passed, 2 failed, 0 skipped/errors,
  2 warnings, exit 1**; pytest **1087.90 s**, total command **1112.876 s**.
  All 664 pre-existing tests passed; both failures are new Task 18 counterexamples.
- `regressions.log` / `regressions.json`: **116 passed, 0 failed/skipped/errors,
  2 warnings, exit 0**; pytest **114.18 s**, total command **127.078 s**.
  Covers lifecycle, publication, snapshots/apply, search/visibility, canonical reads,
  release security/kill/transaction tests and migration 0039 regressions.
- `static-final.log`: whole-repository Ruff format/check and strict mypy. The
  static gate checks 301 Python files and 98 source files respectively.
- `analyzer-probe.log`: real OpenSearch analysis of the installed mapping rule and
  correctly escaped rule. No index mapping/settings/evidence was mutated by the probe.
- `public-contract.json`: actual OpenAPI route/parameter inventory plus entity and
  metadata schemas. `audit-inventory.json` records contract/implementation inventory.

The remaining two tests are executable release counterexamples. A green sub-suite
must not be used to suppress them or to declare capability parity complete.
All tests use isolated real PostgreSQL/OpenSearch services; the fixture resource
audit checks that pre-existing dependency tenants, generations, indexes, databases,
sessions and processes are preserved. No production campaign is claimed.

## Preservation

`initial-worktree.txt`, `initial-hashes.json` (530 inherited changed/untracked files)
and `inherited.patch` capture the pre-Task-18 worktree. `document-prefixes.json`
records original document bytes/hashes before append-only reconciliation.
`task18-source.diff` isolates the four source changes against reconstructed inherited
versions. The original inherited source reconstruction is verified against its
initial SHA-256 hashes. No reset/stash/revert/clean/staging/commit was performed.
Final exact preservation checks are in `preservation.json`: **525/530 inherited
files remain byte-identical**, five contain authorized source/document additions,
all five original documentation prefixes are intact, no inherited file is missing,
and no file is staged.

## Delivered fixes and open work

Snapshot completion now streams manifest records with bounded buffering and unchanged
canonical bytes. Search rejects unsupported/duplicate query parameters and malformed/
duplicate/oversized engine candidates, and compares returned titles to canonical truth.
No migration is installed; schema remains `0039`.

Versioned analyzer/compiler evolution, tenant-wide serving authorization, compiled
filter/facet/sort/cursor runtime, full catalog/taxonomy/groups/offers/inventory,
native/bulk/object-backed ingestion and distinct full-shape connectors remain open.
Production/restricted-traffic/performance/restore/pilot and release-timing decisions
also remain open. Historical Tasks 16–17 qualification is retained.

## Task 18 continuation

The original failures were independently reproduced before implementation:
`continuation-repro-zwnj.*` (3 passed, 1 failed) and
`continuation-repro-authority.*` (1 failed). Both are fixed by versioned analyzer
semantics and bounded tenant-authorized canonical serving proofs, respectively.
The original 36 tests and SIGKILL probe retain their initial hashes.

- `continuation-focused-reviewed.*`: **51 passed**, zero failures/skips/errors,
  two dependency warnings; pytest **156.30 s**, command **180.382 s**, exit 0.
  Includes all 36 original cases and 15 added Unicode/provenance/RLS/migration cases.
- `continuation-regressions-final.*`: **382 passed**, zero failures/skips/errors,
  two dependency warnings; pytest **1242.90 s**, command **1267.155 s**, exit 0.
  Covers catalog/publication/snapshot/search/projection and Tasks 6–17 lifecycle,
  concurrency, security, process recovery and migration compatibility.
- `continuation-full-reviewed.*`: **713 passed, 2 failed**, zero skips/errors,
  two dependency warnings; pytest **1353.79 s**, command **1408.239 s**, exit 1.
  One cleanup case failed while setting up validation, before its crash checkpoint:
  no validation work was claimable. Its cause is unconfirmed; it passed in the
  lifecycle run and targeted rerun. The other failure was the legacy outage-test
  stub accepting one argument after version-specific verification gained a second.
  Its signature was corrected; assertions and timing limits were not changed.
- `continuation-failures-rerun.*`: **31 passed**, zero failures/skips/errors,
  two dependency warnings; pytest **81.87 s**, command **96.299 s**, exit 0.
  All seven cleanup crash stages and the entire legacy validation suite passed.
- `continuation-full-final.*` and `continuation-static-latest.*` record the final
  exact full gate and whole-repository static gate. Their exact results are also
  summarized in `continuation-qualification.json` and release qualification.
- Failed migration-development and earlier qualification runs are retained under
  their original continuation names, including the stored-function SQL driver
  percent-placeholder error and its successful migration rerun.

`continuation-initial-worktree.txt`, `continuation-initial-hashes.json` and
`continuation-inherited.patch` capture 562 inherited changed/untracked files.
All 562 originals are recoverable from `continuation-baseline.tar.gz`, verified
against the initial hashes; recovery details name the immutable original image.
`continuation-source.diff` isolates this continuation's 27 modified and two new
Python files from that image. `continuation-preservation.json` records final
hashes, original-test/migration preservation and the empty staging area.

Required P1 filters, facets, sorts/weights, cursor/PIT, richer catalog/reference
fan-out, native ordering, async bulk, object-backed imports, full-shape connectors,
and broader atomic snapshot serving remain **BLOCKED** in the same Task 18 matrix.
They are not post-P1 and are not transferred to another task. Even a green final
executable gate does not close the capability-parity release blocker.

Final exact full gate (`continuation-full-final.*`): **715 passed, 0 failed, 0 skipped,
0 errors, 2 warnings, exit 0**; pytest **1116.92 s**, command **1151.001 s**.
Final whole-repository static gate: Ruff format/check **304 Python files**, strict
mypy **98 source files**, exit 0, **26.343 s**. `git diff --check` passed.
Final preservation: **538/562 byte-identical**, **24 authorized changed files**,
**0 missing**, all **562 original files hash-verified recoverable**, original Task 18
tests/probe and all **39 old migrations unchanged**, staging area empty.
**Task 18 remains BLOCKED: the required capability-parity blocker is open.**
