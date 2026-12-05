# Controlled product-search routing

P3-05 adds a default-off SDK and operator tools for a synthetic product-search
integration on schema 0104. It builds on accepted Step 3 commit `9932938`.
The accepted synthetic Step 4 package is included byte-for-byte from its amended
`bbec9c29...` manifest. Its tested worktree remains separate and unchanged.
Combined schema-0104 A/A and rollback qualification await Gemini. Real incumbent
comparison, representative human judgments and agreed relevance margins remain
open; synthetic engineering acceptance does not complete that release gate.

There is no new public unpaid-search endpoint or automatic production routing
hook. A trusted adapter supplies authenticated tenant/source claims and its
existing incumbent/candidate callbacks. `PaidV2HTTPBackend` is an optional concrete
callback to the existing authenticated, paid `/v2/search` API. The caller owns
its HTTP client, credential selection and lifecycle.

## Assignment and dispatch

`RoutingAdapter.search(claims, RouteInput(...))` resolves and commits a decision
before invoking exactly one backend. The input includes opaque request and session
UUIDs, the ordinary paid `idempotency_key`, a typed first-search or cursor body,
and trusted eligibility/bot classification. A cursor additionally supplies its
original first-search `journey_id`. These SDK values do not replace authentication
or grant access to a source. Input snapshots prevent concurrent caller mutation
from changing the resolved scope or paid body.

Fresh eligible sessions receive a stable HMAC bucket bound to tenant, source,
experiment and session UUID. The assignment key is independent of signing keys
and never stored in policy/audit rows. Changing allocation or rotating the key
affects newly assigned sessions; retained assignments keep their original arm,
bucket and backend. Session lifetimes are fixed and do not slide on visits.

Candidate eligibility requires SDK enablement, `ROUTING_ENABLED=true`, an enabled
published policy, trusted non-bot eligibility, explicit source admission
(`source_search_policy.admitted IS TRUE`), and opted-in Step 3 measurement for
that exact source. An absent admission row is conservative ineligibility. Both
control and treatment assignments persist before retrieval. An eligible attempt
atomically registers Step 3 measurement with the canonical search ID and arm.
Its experiment must match `MEASUREMENT_PILOT_ID`. Conflicting prior session
measurement variants fail before backend invocation.

The SDK defaults to disabled. Missing configuration selects the incumbent. In
`aa` mode both assigned arms actually use the same incumbent callback. In
`candidate` mode treatment uses the candidate and control uses the incumbent.
Change the experiment ID and use fresh session UUIDs when changing arm backend
mapping; policy publication rejects conflicting modes for a retained experiment,
including an A→B→A sequence. Real integration requires reconciliation with the
selected customer's compiled adapter contract.

## Billing, retries and cursor ownership

The SDK does not charge, refund or automatically retry. Its callback owns the
existing authenticated paid lifecycle. A candidate failure or transport timeout
does not trigger an incumbent search: delivery and settlement may already have
occurred. Retry with the same key, body, session and journey. A new transport
request UUID returns the original canonical decision; conflicting paid input
returns 409. Updated bot/eligibility classification cannot reroute an existing key.

The concrete HTTP callback uses an operator-configured origin and a claims-aware
credential closure. Caller input cannot choose servers or credentials. It removes
ambient client auth, cookies, query parameters and old paid/measurement headers,
sends the current key/reference, disables redirects, and preserves bounded raw
response bytes and ordered headers. The body limit is four MiB; reference headers
up to eight KiB are supported within the header budget. These match the supported
native response envelope rather than failing an ordinary paid response at a
smaller arbitrary limit.

Paid retries remain pinned while the routing proof is retained, including after
the assignment/session expires. A short expired measurement reference is omitted
instead of moving the paid retry. New searches and continuation calls still obey
session/native expiry. Within this bounded SDK contract, raw keys must be globally
unique and reused only for a retained retry; physical routing-proof purge removes
that lookup. Retrying after its retention window is not a supported automatic
cross-backend recovery procedure. Live use needs an explicit compatible billing
and retention policy.

Observer completion records the first observed status and generation and binds
hashes of native cursor/context tokens to the original journey and scope. No raw
query, cursor, credential, response body or paid key is persisted by routing.
Failure to finish observation preserves the already completed paid response and
sets `observer_recorded=false`. An unrecorded cursor cannot be routed safely and
returns a typed lookup failure; replaying the original paid key against its same
backend can repair bindings from a successful cached response. The original
observed status stays immutable.

PostgreSQL repository calls use the established synchronous driver via worker
threads. The SDK's observer timeout bounds its async wait; an already-running
database operation can finish later under driver/server deadlines. Teardown must
wait for or audit this work, not equate a timeout with an immediately stopped
thread. The embedding service must bound its incoming concurrency and resources.

## One operator switch

Policies are source-scoped, versioned and audited. The operator CLI requires a
privileged database role (superuser or BYPASSRLS). Application roles can read
policy but cannot publish it. Set private credentials through the environment;
do not put them in command arguments or public evidence. A reason is required;
the optional actor label is supplied by the trusted operator.

Inspect the current revision:

```bash
python -m search_platform.routing --tenant TENANT --source SOURCE report
```

An initial synthetic A/A policy file can contain:

```json
{
  "version": "1.0",
  "revision": 1,
  "experiment_id": "synthetic-pilot",
  "enabled": false,
  "mode": "aa",
  "candidate_bps": 5000,
  "session_seconds": 3600,
  "retention_days": 7
}
```

Publish with compare-and-swap revision checking:

```bash
python -m search_platform.routing --tenant TENANT --source SOURCE publish \
  --policy POLICY.json --expected-revision 0 --reason 'synthetic preparation'
```

For an isolated approved rehearsal, a later same-mode revision may enable the
policy; the embedding SDK and runtime flags must also be explicitly enabled.
`ROUTING_ASSIGNMENT_KEY` requires 32–512 characters and `ROUTING_ENABLED=true`
requires enabled, correctly configured measurement. Share assignment/signing
configuration across participating replicas. The base Compose environment needs
an explicit override for these optional variables.

The rollback operation publishes one new disabled revision atomically:

```bash
python -m search_platform.routing --tenant TENANT --source SOURCE rollback \
  --expected-revision CURRENT --reason 'synthetic safety rollback'
```

The shared source fence orders this commit with new routing decisions. New first
searches resolved after the commit use the incumbent, including fresh requests
from a previously treated session. Already-admitted requests continue using their
captured backend. Same-key retries and owned cursor/release calls use their
retained target. A stale expected revision returns 409; inspect the actual state
instead of forcing over a concurrent change.

The switch does not rewrite generation artifacts, paid responses or rendered
exposures. For retained-generation recovery, use the existing authenticated
`POST /v1/generation-rollbacks` and status API with the recorded rollback ID and
target generation. Wait for its durable terminal state and verify configuration
and query parity. Native stale/expired cursor outcomes remain explicit. Gemini
must rehearse traffic switching and generation recovery together before any claim
about the rollback envelope; no elapsed-time guarantee has been measured here.

## Analysis, retention and privacy

`routing.analysis.reconcile` accepts retained routing decisions, first response
metadata and already-authenticated measurement metadata for one source/experiment.
It does not verify client event assertions. Tenant/source/session/pilot/variant
bindings must come from the durable authenticated intake. Search references and
result references are different tokens and are never compared as event identity.

Allocation counts use distinct assigned sessions. Repeat first searches are
separate attempts and cannot inflate the sample-ratio unit. Failed and unknown
attempts remain in the denominator. Response missingness uses attempts; render
missingness uses assigned sessions. Success is 2xx; informational, redirect,
failure and unknown outcomes are reported separately. Events can arrive late,
and facts after an explicit `as_of` stay outside that snapshot. Shadow outcomes
and events are excluded. Allocation/Pearson numbers are descriptive, with no
automatic significance, margin or stopping decision. Analyze one predeclared
allocation regime/cohort rather than mixing allocation changes under one expected
ratio. Restrict analysis to retained observation windows; expired event facts
must not be mistaken for measured transport loss.

Routing metadata is bounded to 100,000 rows per table per source. Physical purge
uses batches up to one thousand parent assignments/policy revisions, with bounded
dependent cascades. Expired sessions reject new visits under the same UUID while
their history is retained; use fresh UUIDs. Measurement expiry does not delete
routing assignment/attempt evidence early. The existing measurement session
deletion API triggers deletion of routing session history in the same transaction
and source fence, preventing in-flight observers from resurrecting it. Policies
and operator audit metadata are not session facts.

```bash
python -m search_platform.routing --tenant TENANT --source SOURCE purge --limit 1000
python -m search_platform.routing --tenant TENANT --source SOURCE delete-session --session UUID
```

The unapproved [A/B preregistration template](../../qualification/p3/p305-ab-preregistration-template.json)
leaves customer scope, independent unit handling, baseline evidence, primary
metric, margins, sample size, power, guardrails, timing and stopping decisions
unfilled. Synthetic A/A does not approve live allocation.

Codex authored implementation/tests and performed source review. Gemini alone
executes checks, A/A, migration, paid-path drills, timing and baseline restoration.
P3-05 engineering acceptance awaits that evidence. Full selected-customer
qualification also requires the open Step 4 relevance and adapter gates. No live
traffic, production policy, customer rollout or P3-06 work is enabled here.
