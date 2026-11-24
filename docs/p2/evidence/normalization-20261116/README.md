# Normalization verification — 2026-11-16

These are bounded correctness and compatibility results for Phase 2 Step 2.
`verification.json` records source/input hashes and scope. `final-tests.xml` and
`final-tests.log` record 130 passing tests, including 28 live OpenSearch 3.8.0 cases.
`cleanup.json` records owned-resource removal.

The initial live run's four failures are retained in `initial-live-failures.xml`.
Three expose unsupported raw Unicode composition; one was an incorrect assumption
that an exact clause makes a multi-field OR query exclusive. The final suite
characterizes those boundaries and verifies exact keyword filters separately.

`engine-token-observations.json` and `additional-token-observations.json` contain
synthetic text/token observations only. `temporary-engine-startup.log` preserves
the bounded unsuccessful 1-CPU/1-GiB/256-MiB-heap engine startup. That container was
removed; successful checks used a disposable owned index on the existing local
development engine. No serving indexes or cluster settings were changed.

This evidence does not establish latency, representative customer relevance,
full API/database qualification or production release readiness.
