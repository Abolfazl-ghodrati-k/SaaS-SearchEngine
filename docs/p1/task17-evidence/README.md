# Task 17 qualification evidence

The [design and qualification report](../DURABLE_GENERATION_RECOVERY_AND_ABANDONMENT.md)
records the final decision. This directory retains development failures as well as
successful qualification; a failed draft run is never counted as a passing gate.

| Evidence | Purpose |
| --- | --- |
| `recovery-qualified.log`, `recovery-qualified.json` | 48 new real-infrastructure tests: 25 recovery, 21 abandonment, two populated/refusal migration cases. |
| `lifecycle-regressions.log`, `lifecycle-regressions.json` | Existing planning, construction, rebuild, catch-up, validation, activation, rollback, retirement, cleanup, serving/search and indexing regressions. |
| `final-focused.log`, `final-focused.json` | Final recovery/abandonment, migration and existing release/security checks after the PUBLIC-execute correction. |
| `full-suite.log`, `full-suite.json` | Exact required full command, complete output, exit code, test counts and total command runtime. |
| `static-final.log`, `static-final.json`, `git-diff-check.log` | Final whole-repository Ruff format/lint, unchanged strict mypy configuration, and whitespace verification. |
| `build-final.log`, `qualified-source-hashes.json` | Current built image and source/configuration fingerprints, including unchanged Compose and dependency lock. |
| `environment-before.json`, `environment-after.json`, version files | Qualified Engine/Compose and retained service identities across testing. |
| `initial-git-status.txt`, `initial-worktree-hashes.json`, `preservation.json`, `inherited-task17-changes.diff` | Initial inherited work, byte/prefix preservation and the reviewed Task 17 integration changes. |

The final command is exactly:

```bash
docker compose --env-file .env.example --profile test run --rm tests
```

The command runner only redirects output and measures wall time/exit status; it
does not change the command, environment, deadlines, concurrency or worker counts.
The existing supported Docker Desktop environment is used without a Docker restart.
The final full command reruns source/tests/migration Ruff and strict mypy as its
ordinary preflight. Separate static verification covers the whole repository.

Draft failures exposed view privilege/inspection assumptions, fixture mutation of
terminal validation, downgrade FK ordering, constrained topology setup, incomplete
test convergence draining, an incorrect construction timestamp column and a
source-scoped worker RLS assumption in the added controller-revocation check. They
were corrected through code/schema/fixture integration, without weakening worker
leases, terminal evidence immutability, ownership proof, timing or assertions. Raw
logs are retained (`initial-regressions`, `recovery-first/second/final`, debug logs).
The first exact full command is retained as `full-suite-initial`: 663 passed and
one failed security assertion because the new definer trigger function retained
PostgreSQL's default PUBLIC execute grant. Migration 0039 now explicitly revokes
it; `permission-forward-fix.log` records the same permission repair on the already
upgraded test database without deleting historical evidence. Final focused/full
qualification includes the unchanged assertion.
The migration re-downgrade refusal log is an intentional evidence-retention refusal;
inherited plan evidence was preserved and forward draft function definitions were
applied without erasing it.

Only Task 17's canonical drift/reclamation boundary is in scope. These results do
not qualify overall P1 capability, production performance, restore or pilot gates.
