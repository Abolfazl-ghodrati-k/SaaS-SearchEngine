# Paired comparison and shadow preparation

P3-04 is engineering preparation for a synthetic product-search operation.
The `search_platform.pilot` package provides local paired-capture tools and an
opt-in asynchronous integration adapter. It adds no public HTTP endpoint,
database migration, live traffic hook or deployment configuration.

The incumbent remains the caller's response authority. Shadow work never calls
the paid HTTP route or measurement event intake. A comparison cannot establish
compatibility with a real incumbent until its actual adapter and frozen inputs
are supplied and independently verified.

## Frozen paired captures

The file-only CLI reuses the Phase 2 `Dataset`, ranked `Run`, scorer and blinded
human-review workflow. Read [the capture format](PAIRED_CAPTURE_FORMAT.md) for the
surface declarations and full commands. The workflow is:

1. Freeze a dataset's catalog/query/filter context, eligibility and freshness
   revisions, adapter boundary, judgment rubric, requested depth/pages, explicit
   sorts, protected identifiers and facets. Freeze primary NDCG@10, critical
   slices, uncertainty settings and any proposed margins before viewing runs.
2. Create separate incumbent and candidate capture templates. Replace their
   `not_run` entries only from actual adapter output or an explicitly labeled
   synthetic scripted stub. Match the frozen tenant/source and context on both
   sides. Preserve real failure/null behavior separately from valid empty results.
3. Compare caller-boundary pages and export the ranked portions to the existing
   review workflow. Hydrated IDs must preserve the surviving returned order.
   Facets, count units, total semantics, pagination and explicit sort differences
   are compatibility observations. Relevance ranking differences remain separate.
4. Pool candidates from both captures, blind engine identity and obtain human
   judgments. Import reviews through `search_platform.evaluation`, then compare
   complete reviewed runs. Missing judgments leave relevance open.

The uncertainty module uses deterministic paired family bootstrap within the
dataset's fixed dev/test split strata. Declared query weights set the default
fixed stratum masses; a frozen plan may provide explicit split weights. Critical
slices condition those masses on their original membership. Errors on relevant
queries contribute zero NDCG; no-relevant queries remain in the abstention
scorecard. Singleton families cannot establish between-family variation. These
intervals condition on supplied judgments, omit assessor/catalog uncertainty,
and have no multiple-comparison correction or release decision. Declared weights
do not establish production traffic proportions.

## Asynchronous adapter

`ShadowAdapter` is an SDK for a trusted customer adapter, rather than a newly
exposed search service. Its integration supplies:

- Claims authenticated at the existing tenant/source boundary.
- An explicit allowlist of at most 128 tenant/source pairs.
- An incumbent callback and a predicate matching its real success/null/error
  envelope. The default considers only a non-null result successful.
- A first-page `ContextualFirst` request translated behind that boundary, an
  opaque UUID for candidate deduplication, and an approved privacy filter.
- A cancellation-cooperative async candidate callback and optional bounded
  summary sink. Blocking work needs the isolated native callback described below.

The privacy filter can redact or return `None` to shed work. It must be a bounded
local function. A strict native request model excludes external cursors,
personalization tokens and arbitrary fields; it cannot recognize every personal
detail inside free text. Synthetic preparation does not approve a real-data
privacy policy. Incumbent classification and privacy callbacks must not perform
network/database work or block the caller loop.

An adapter starts disabled. `start()` or its async context manager owns the
workers. `call(...)` awaits the incumbent, returns its exact result object and
queues candidate work without awaiting that work. Exceptions/cancellation from
the incumbent propagate. A candidate error never replaces its result. Local
admission still costs validation, hashing and privacy-filter CPU, which Gemini
must characterize at the declared boundary.

Defaults are a 32-job queue, one worker, five admitted jobs per source per
monotonic-clock second, a one-second deadline including queue age, and a
1,024-entry dedup cache retained for 300 seconds. A full queue/cache or caller
overload sheds new work. Duplicate UUIDs with the same filtered search run once;
conflicting filtered bodies are counted and shed. The incumbent still executes
on every call. Deduplication and counters are per-process and expire; they are
not durable fleet-wide request identity. Three consecutive candidate errors
pause that source's work for thirty seconds by default.

`await set_enabled(False)` drops queued work and cancels in-flight workers;
`await close()` also permanently stops admission. Callbacks must honor
cancellation and clean their resources in `finally`. If they do not finish within
the configured shutdown bound, `ShadowShutdownTimeout` reports the still-owned
tasks rather than declaring cleanup successful. An integration must treat that
as a failed rehearsal and retain the adapter for later cleanup. Production hooks
are absent until this contract is qualified.

The optional sink receives only allowlisted scalar summaries: generation and
configuration/policy identities, item count/digest, totals and status. It receives
no query, ranked body, cursor, session or user token from this adapter. The trusted
callbacks must not write shadow render/outcome facts or invoke paid settlement.

## Internal native callback

`NativeCandidate` can be supplied as the candidate callback for low-rate isolated
rehearsal. It defaults disabled and has its own exact scope allowlist. The child
process inherits the private server environment and receives an already-filtered
first-page request and verified claims over a private stdin pipe. Credentials and
requests never appear in command arguments. There is no public unpaid-search
endpoint. Use a dedicated runtime environment and resource budget for this
internal integration.

The child constructs `Settings()` from the parent process environment. Set
`SEARCH_INDEXED_ENABLED=true` there, together with the private database, auth and
OpenSearch configuration. Changing only an in-memory parent Settings instance
does not configure the child.

The child invokes `search.contextual.run` directly. That implementation rechecks
source authority, admission, generation binding, permissions and item eligibility.
It bypasses only the HTTP billing/measurement wrappers, as shadow work requires.
It opens one database-pool connection and closes both database and engine clients.
Any returned context is released in `finally`, including malformed response
metadata. Context/PIT lifetimes are capped at thirty seconds. Dependency failure
or a hard process kill can defer cleanup to existing expiry/reclamation; Gemini
must audit those resources through expiry, not assume immediate physical removal.

The parent limits running child processes, validates bounded output and applies
a deadline. Cancellation sends termination, then kill after a finite grace period
and reaps the owned child. Process startup and cleanup add overhead, so this path
is intended for low-rate preparation. It is not a claim of production shadow
capacity. Existing authorization and serving resource budgets still apply.
Gemini's December 4 read-only-container characterization measured a complete fresh
`NativeCandidate` call at 5.428 seconds, while direct in-process `execute_once`
took 142.22 ms in a separate sample (0.299 seconds in the diagnostic run). The
fresh-call timing includes process creation, imports, retrieval and cleanup; it
does not isolate startup cost or establish which environment factor caused it.
Four calls submitted as one burst all timed out with a
five-second native deadline and an eight-second shadow deadline. The successful
native rehearsal used ten-second deadlines on both classes, two workers, at most
two native processes, an eight-job queue, and two waves of two calls with the queue
drained between waves. The configured per-source admission ceiling was twenty per
second; that ceiling was not a demonstrated sustained rate. Deadline and burst
shape both changed, so the pass does not isolate a deadline-only effect.

Use those explicit settings and offered workload for this measured synthetic
profile. The generic one-second shadow and two-second native defaults were not
directly exercised in that failed live case; their budgets being shorter than
the observed whole-call duration is a reason to expect native timeouts there.
Queue age consumes the shadow deadline, so a larger burst can still shed work
with ten-second budgets. These are background-work observations with a separate
incumbent return path, not production capacity or timing guarantees.
An operating-system stall during process creation is retained as owned work and
can trigger the adapter's shutdown-timeout report. Absolute host recovery during
an OS stall is not established by these async deadlines; the isolated rehearsal
needs an independent host supervisor and cleanup inventory.

## Scope, QA and rollback

The integrated engineering candidate retains Git base `5f1f349` and includes
accepted Step 3 measurement/schema 0103 at its `da425c2f...` manifest. The tested
Step 3 worktree remains frozen separately. This combination needs its own Gemini
QA, including the measurement-isolation rehearsal. Step 3 acceptance does not
certify these shadow components. No live mirroring is enabled by importing this
package.

Gemini owns static checks, unit/integration tests, performance characterization
and isolated runtime drills. Codex authored regression cases and performed source
review; no execution result is claimed. The required rehearsal covers timeout,
saturation, source isolation, duplicate handling, error shedding, disablement,
shutdown, zero wallet/ledger changes, zero false exposures and context/PIT/lease
cleanup against an exact source identity.

Rollback for this preparation is to leave the adapter disabled or remove the
external integration hook. The caller continues to use the incumbent. Never
switch caller traffic to the candidate through this shadow adapter. Controlled
routing and its rollback switch belong to P3-05.

The owner-selected real customer/source, compiled caller contract, approved
catalog/query/response fixtures, retention/privacy policy, assessor owner and
relevance margins remain inputs for real comparison. The GeneralData product
interface in the P0 design record is a candidate boundary, not an implemented or
owner-selected production integration. Synthetic work does not retire the other
operations in the [replacement scope](../p0/REPLACEMENT_SCOPE.md).
