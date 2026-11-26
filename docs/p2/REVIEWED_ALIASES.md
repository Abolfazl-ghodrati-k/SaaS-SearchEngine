# Phase 2 Step 4: reviewed phrase aliases

Updated: 2026-11-20. **Phase 2 Step 4 development is complete.** All 157 selected
backend cases passed across the main and corrected continuation runs. The customer
panel passed its complete gate and browser workflows. Completion evidence is under
[evidence/reviewed-aliases-completion-20261120](evidence/reviewed-aliases-completion-20261120/).

## Delivered behavior

Search tuning is optional. Customers can start with catalog-backed suggestions,
review their effects and publish one-way word or phrase mappings. The customer
playground uses V2 for search, quotes, pagination, facet browsing and context
release. The V1 API remains available for existing integrations.

- **Catalog evidence:** canonical brand ingestion accepts an optional `aliases`
  list of up to sixteen names. These feed suggestions for any brand, alongside
  curated starter spellings. Unsafe code/unit forms and conflicting equivalence
  claims abstain. Suggestions retain a catalog reference when published.
- **Customer review:** dismissals persist per tenant and candidate content across
  sessions and configuration revisions. Customers can reopen individual
  suggestions or confirm clearing all dismissals, including stale candidates.
- **Positive and negative previews:** current and draft rules run against one
  frozen search snapshot. Diagnostics show expansions, preserved exact identifier
  selections and structured filters. Negative checks report whether exact totals
  and the displayed sample changed; they cannot approve publication.
- **Publication and history:** updates create immutable policy revisions with
  compare-and-swap preconditions and stable retry identities. History is
  paginated. Restoring an earlier alias list publishes a new revision while
  preserving current facets and other contextual settings. Existing search
  contexts retain their pinned revision.
- **Advanced import/export:** JSON export retains optional review provenance.
  Import validates the complete intended policy, reports validation errors and
  added/changed/removed counts, and requires explicit replacement confirmation.
  Empty imports intentionally remove all aliases and require confirmation too.
- **Customer experience:** Persian RTL and English are supported. Readiness
  guidance identifies missing prerequisites and offers explicit initial policy
  preparation when that is the only missing requirement.

## Bounds and API behavior

Previews are free, with up to five results per side, further bounded by the
active profile's page limit. A tenant can run twenty comparisons in a one-hour
window beginning with its first accepted preview. An admitted comparison that
later fails can consume an allowance. Normal search prices are unchanged.

Policies contain at most 256 rules and a 64 KiB alias section. Each source phrase
has one or two alternatives, with at most eight non-overlapping matches and two
additional complete query variants. Expansion never recurses or creates a
Cartesian product. Models, codes, units, caller-declared identifiers and typed
filters retain their existing exact semantics. Phrase matching uses NFC, case
folding, whitespace and ZWNJ equivalence; other orthographic mappings can be
explicitly reviewed rules.

Metadata reads at most 128 active brands. The review queue displays up to 32
pending candidates at a time; dismissing or publishing surfaces later candidates.
At most 256 dismissals are retained, with reset available when old catalog entries
have disappeared. History returns at most twenty revisions per page. Import
files and the publication proxy are bounded to 128 KiB before policy validation.

All endpoints below use `/v1/search-tuning/aliases` as their prefix and require
normal bearer authentication and tenant ownership.

| Method and suffix | Behavior | API role |
|---|---|---|
| `GET` | Readiness, current aliases, pending and dismissed suggestions | Search |
| `POST /prepare` | Create an empty initial contextual policy | Control |
| `POST /preview` | Positive or negative comparison with exact constraints | Search |
| `POST /revisions` | Publish a complete intended alias list using observed head | Control |
| `GET /history` | Verified revisions with `compilation_id`, optional `before_revision`, `limit` | Search |
| `POST /restore` | Publish aliases from `target_revision` under pinned CAS | Control |
| `POST /suggestions/decision` | Persist `dismissed` or reopen with `pending` | Search |
| `POST /suggestions/reset` | Clear the tenant's dismissals after confirmation | Search |

Step 4 requires migrations through **0095**. Migration 0094 adds durable
review decisions and restoration provenance; 0095 adds catalog brand aliases.
The subsequent [Step 5 source](CONSERVATIVE_CORRECTION.md) requires 0096.
Empty alias metadata preserves legacy catalog request hashes. Destructive
migration downgrades are guarded when retained alias data or restoration history
would be lost. Existing environments need the migration before using this source.

## Verification and remaining evidence

The customer panel passed **87 tests**, formatting, the architecture check
(589 source files, each at most 100 lines), type checking, lint and a production
build. A real browser completed publish/remove, dismissal/reopen/reset,
positive/negative preview, import/export and history/restore in English and
Persian, with no page errors or failed platform requests. See the
[customer verification](evidence/reviewed-aliases-completion-20261120/customer-panel/verification.json)
and [browser report](evidence/reviewed-aliases-completion-20261120/customer-panel/report.json).

Backend pure checks passed 107 tests and strict type checks passed sixteen
changed source modules. PostgreSQL/OpenSearch verification covered **157 selected
cases**: 132 passed in the main run, then the corrected case and all 24 remaining
cases passed in continuation. One new test initially expected `422` for an invalid
history query limit; the platform's established schema-validation response is
`400 SCHEMA_VALIDATION_FAILED`. Only that assertion changed. The unchanged
session-boundary resource audit passed in both runs.

An earlier attempt stopped after 75 passes on a fresh-token authentication
rejection. A host-clock rollback occurred during that run, but its causal role
is unconfirmed. The diagnostic rerun completed all customer journeys without a
JWT rejection; strict token validation was unchanged. Initial failures remain
in the [backend evidence](evidence/reviewed-aliases-completion-20261120/backend/verification.json).
All five task-owned containers, the database volume, network and temporary
credentials were removed; six other running containers were preserved. See the
[cleanup record](evidence/reviewed-aliases-completion-20261120/backend/cleanup.json).

Real-catalog judged queries and representative traffic remain a separate
relevance and release validation activity. Query-behavior learning and automatic
correction belong to later work; catalog metadata and synthetic browser fixtures
do not establish customer relevance gains.
