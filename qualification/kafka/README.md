# Kafka migration qualification

`paired_load.py` retains the five timed cohorts, one-second think time, two-page
operation and actual authenticated cursor-release cost of the retained focused
v48 workload. It extends dataset choices to 50K and user choices to
1/5/10/15/30/50, explicitly verifies v3/indexed versus v2/verified response scope,
and records p50/p95/p99, successful operations/sec, actual cohort cardinality,
per-tenant and per-cohort success, and harness/target hashes. The original
`qualification/pilot/focused_load.py` and historical results are preserved.

The oracle is constructed outside the timed window using the retained
`scalability_queries.canonical_oracle`. Only run stable-snapshot paired workloads
after independent fresh canonical/engine identity and dependency convergence.
That retained oracle uses materializations for category/offer metadata and alone
cannot prove dependency correctness. Mixed mutation workloads need a separate
snapshot-aware oracle and cannot reuse a latest-canonical membership assertion.

Example (inside an explicitly owned pilot driver, dependencies and environment
following `qualification/pilot/common.py`):

```bash
python /qualification/kafka/paired_load.py --label s1-indexed-u15 --count 500 --users 15 --seconds 60 --serving-path indexed
```

`PILOT_EVIDENCE_ROOT` must hold the owned `state.json` and a byte-for-byte copy of
`qualification/pilot/targets.json`. Choose append-only labels; an existing output
is never overwritten. `PILOT_BASE_URL`, trusted issuer settings and the read-only
oracle's `TEST_ADMIN_URL` must refer to that declared environment. Do not emit
bearer credentials into evidence. The complete public operation includes release;
HTTP-only percentiles are recorded separately. No performance PASS exists until
actual runs meet p95<400ms, p99<800ms, success>=99% with all retained conditions.

Run the independent `qualification/pilot/load.py` 50 operations/sec profiles,
selectivity, sorting/weights, mixed ingestion and noisy-neighbor qualifications as
separate declared workloads. The paired five-case profile does not substitute for
them. Record fixed Docker CPU/RAM allocation, index sizes, broker/worker lag and
all API/backend errors. Do not run regression tests concurrently with benchmarks.

`convergence.py` provides the stronger offline prerequisite: fresh canonical
product and reference/offer/inventory assembly in a repeatable-read snapshot,
full owned-index scroll including nonsearchable tombstones, exact identity/version
and whole-document hashes, and canonical/dependency/generation boundary hashes
before/after. Its disk ledger bounds memory; shared canonical reference reads are
cached only within that immutable SQL snapshot (4096 entries/8MiB serialized).
It never updates canonical or engine documents. Writers must be stopped for a
qualified result; unchanged boundaries and all three complete catalog counts are
also required. Private SQLite ledgers stay in ignored runtime; publish only
`result.json`.

`convergence_probe.py` verifies the oracle against real isolated dependencies:
a fresh document converges, an equally stale materialization and engine fail
against fresh canonical content, and an injected extra engine document fails.
Both probe passes use disposable fixture tenants and clean their engine indexes.

`fixture_validity.py prepare` is read-only and freezes current CAS heads plus
seven-day synthetic offer/commercial/stock verification windows into private
NDJSON. `apply` submits those exact records through the existing authenticated
bulk API in operations of at most5000 records, with100-record chunks. Stable
event/operation IDs and frozen checksums support lost-response replay. Conflicts
or rejected outcomes stop the workflow; source authority is never bypassed.
Prices, stock states, IDs, filters and cohort sizes are preserved. A completed
submission explicitly remains unqualified until Kafka delivery and a fresh
independent convergence audit finish. S1/S2 retained preparations completed with zero renewal mutations required;
S3 preparation is tracked separately in T13 evidence. No retained renewal
mutations have been applied yet.

`advance_after_regression.py` is a one-shot host workflow for the active suite3,
not a recurring automation. It checks the frozen1245/3 test result, source/image
hashes, retained project ownership and fully restored backup checksum before
upgrading the owned database. It then resumes the paused read-only audit and
initializes the pilot broker; application writers and serving cutover stay off.
Its status and exact step logs live in migration `evidence/T12/`.

`qualify_deferred_after_bootstrap.py` is a dependent one-shot qualification of the
reviewed T09-C patch. It checks both patch and frozen source hashes, uses the
isolated smoke broker (never pollutes real pilot topics with test-database event
IDs), runs targeted real-dependency tests before retained metadata migration, and
restores the read-only audit and pilot broker in cleanup. Its result is separate
from the previous0079 full regression; final0080+ full regression remains due.

`shadow_generation.py` prepares a new physical managed generation from the
currently active exact compilation through existing authenticated APIs. It uses
a new activation intent/plan against the existing published revision; it does
not publish an identical configuration or change weights to force a rebuild.
`build` constructs the index and requests baseline work; `ready` waits for
rebuild/catch-up/validation. Both leave serving unchanged. Stale canonical
validation requires the platform's explicit attempt APIs; the driver stops
rather than bypassing them. No retained shadow workflow has run yet.

The new `convergence.py --generation-map generation-map.json` option audits
owned building/active target UUIDs and fences all building/active control rows.
`shadow_generation.py activate` requires a complete qualified result for all
three exact target UUIDs, then uses the normal fenced activation API. Only a
private copied working state is updated; prior physical-generation records are
preserved. The normal indexed-serving flag stays separate and disabled.

The original pre-upgrade audit loaded an archived earlier helper and terminated
when its paused engine scroll expired. It did not qualify S3. The replacement
fresh S3 baseline passes all three50K tenants with helper SHA256 and full content,
identity/version and boundary checks recorded in T13 evidence. S1/S2 baselines
also pass. These remain separate from later shadow/Kafka/renewal qualification.

`association_probe.py` prepares bounded read-only diagnosis of declared product
identities against current product, offer and inventory references. The S3
validity preparation stopped before submission on49,999 associated inventories;
offline evidence identifies `inv-PRD-NEW` as the only missing expected identifier
for its first customer. Historical correctness setup creates that product without
an offer/inventory. Confirm current associations before changing preparation
assumptions. Preserve the incomplete payloads; do not submit them.

`qualify_retention.py --label 5 --broad` freezes the separately reviewable0081
candidate and tests it in a disposable database, leaving the retained pilot and
main migration chain at0080. See `candidates/transport_retention/README.md`. Its
broad gate now passes146 cases (3 broker opt-in skips), and the isolated real-broker
follow-up passes21 with no skips. Rebuilt image0081 also passes55 cases. Retained
schema0080 still requires explicit upgrade authorization following automatic
approval review rejection; the concrete plan is in T03/image81 evidence.
