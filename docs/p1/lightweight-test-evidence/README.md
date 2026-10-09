# Lightweight development smoke test — 2026-10-03

The user requested a smaller test run and deferred heavier qualification. This is
an additional development check, not a replacement for Task 16's environment gate.

**16 passed, zero failed/errors/skipped, two inherited warnings, exit 0, 7.12 seconds.**

Coverage: tenant context validation, non-finite lexical weights, closed serving
contracts/provenance, recovery OpenAPI schema, tombstone projection, canonical snapshot
digest, connector dependency boundaries, and SQLite cleanup on success/interruption.

The existing tests were run unchanged against the read-only workspace using the
existing development image. The temporary container had a 512 MiB memory cap with
no additional swap allowance; this is a configured ceiling, not measured peak use.
No CPU cap or worker/concurrency change was made. Neither PostgreSQL nor OpenSearch
was needed by these selected cases. No service was started or restarted, other apps
were not stopped, and no application, test, migration, Compose, deadline, retry,
assertion or Docker Desktop setting was edited.

The container is removed after execution. Python caches and test scratch SQLite data
are temporary container data. The repository's existing autouse resource audit already
supports dependency-free unit invocations; its implementation was not changed.

The exact repeatable command and selected test identities are in results.json.
Full, randomized and soak testing remain deferred. Search HTTP behavior, database
integration and long-run stability are not qualified by this smoke result. Task 16
remains BLOCKED; no overall P1 release qualification is claimed.
