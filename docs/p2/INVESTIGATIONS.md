# Phase 2 investigation log

Recorded: 2026-11-16. Findings from the owner's assigned Phase 2 development are
recorded by step. The evaluator and synthetic collection are useful now; the open
evidence below prevents describing them as a real-customer relevance baseline.

| Finding | Evidence and consequence | Next investigation / decision |
|---|---|---|
| Real catalog/query collection absent from inspected assets | Existing pilot catalogs are synthetic (`qualification/pilot/catalogs.py`; `docs/p1/PILOT_QUALIFICATION.md`). P0 traffic exports are route/time aggregates, not query/filter replay data (`docs/p0/BASELINE_REPORT.md`). | Obtain an approved bounded catalog plus privacy-filtered query sample with matching price/stock/time/filter context. Approved test/staging samples are acceptable initial inputs under `docs/p0/READINESS_REVIEW.md`. Do not block on the proposed 3,000/1,000-query planning sizes. |
| Human assessment remains unassigned | No human-reviewed query-product collection was found. The 80 starter labels are proposed synthetic expectations. | Assign Persian-speaking assessors, double-label a sample and adjudicate disagreement. Include grade-1 related and grade-2 substitute cases. Maintain a frozen test subset by query family. |
| Incumbent comparison missing | No captured same-snapshot incumbent ranking run was found. | Establish read access or approved offline exports, pool candidates from both systems and manually identified products, then blind and judge them on matching eligibility context. |
| Capture automation needs an explicit endpoint/context mapping | The service has GET/POST `/v1/search` and POST `/v2/search`, with billing and cursor lifecycle (`src/search_platform/search/api.py`). Evaluation filters are generic assessment context, not executable API payloads. | Select the intended product-search contract and actual configuration. Map fields, grouping, offers and frozen-time semantics explicitly; use an isolated approved environment. Retain failures and release cursors. This step provides file exchange rather than an unverified live adapter. |
| Stock policy without an explicit filter needs confirmation | Starter availability cases constrain stock explicitly. Other cases do not silently assume all unavailable products are excluded. | Preserve the selected profile's existing behavior until product policy is agreed. Decide whether default search excludes unavailable products and apply the same rule to both engines and judgments. |
| Brand typo/alias and unit shorthand are proposed expectations | Starter examples include `شیاومی`, transliterated brands and `گیگ`; these are draft, not an approved expansion dictionary. | Review catalog-backed vocabulary and ambiguity with assessors. Build clean-query/typo contrast pairs and protect model IDs/SKUs/units before enabling correction. |
| Same-offer fixture is descriptive | One product has a readable `offers_summary` explaining a tempting cross-offer price/color mismatch. | Replace this with a frozen production-shaped offer snapshot when developing the capture adapter. Prove one eligible offer satisfies the complete constraint conjunction. |
| Image-only oracle has no image fixture | The red Pentel image-only product has hypothetical assessment metadata. | Obtain an actual image fixture and define evidence provenance. Exclude every `evaluation_oracle_*` field from indexing. Preserve the relevant-product label and record lexical coverage limits rather than relabeling a miss as irrelevant. |
| Recall cutoff wording differs in older plans | `docs/research/evaluation-roadmap.md` specifies @100/200; `docs/research/architecture-core.md` specifies @100/300. | Step 1 explicitly implements @100/200. Any future change must version the metric specification and preserve historical reports. |
| Release decisions need more than raw score differences | Current comparison reports are deterministic descriptive differences. Starter weights are equal, not sampled traffic. | Freeze critical slices and thresholds before qualification; obtain representative weights and judged-pool coverage, then implement family-clustered paired uncertainty analysis. Performance/reliability gates remain separate. |

Two implementation issues found during independent review were resolved: captured
runs now bind retrieval context separately from mutable assessor labels, and a frozen
evaluation time is part of that context. Reports also include the integer count of
known top-one hard-constraint violations as well as the rate.

Verification for this delivery is limited to the new offline workflow and its fixtures.
The targeted suite passed 66 tests; formatting, lint, strict type checking of the new
evaluation package and whitespace checks passed. The checked-in starter collection
also passed the CLI validator. No external service was used for these checks.
No current-engine relevance result, live benchmark, production deployment or overall
Phase 2 acceptance is claimed.

## Step 2 findings — 2026-11-16

The owner separately assigned Persian normalization development. The requested
kaf/yeh, digit and half-space rules were already present in analyzer 1.1. They are
now consolidated in a shared policy, with frozen compatibility snapshots and live
engine checks. No new analyzer version or schema migration was needed for this
behavior-preserving change. See the [implementation guide](PERSIAN_NORMALIZATION.md).

| Finding | Observed evidence | Disposition / next investigation |
|---|---|---|
| Primary Persian equivalents work in analyzed text | OpenSearch 3.8.0 produced matching tokens for `ك/ک`, `ي/ی`, ASCII/Persian/Arabic digits and ZWNJ/ordinary-space variants. Live searches exercised titles, descriptions and nested attributes. | Verified within the bounded test corpus; real-customer relevance remains pending Step 1 evidence. |
| Joined compounds are a different operation | `می‌رود` / `می رود` produce two tokens; `میرود` produces one. | Decide compound joining from reviewed Persian vocabulary and contrast pairs. Do not strip all spaces or silently equate arbitrary joined words. |
| Rich-text NFC asymmetry is real | Raw `café` and `cafe\u0301` produce different tokens. Title ingestion composes NFC (`contracts/acceptance.py`), while description and text-attribute contracts do not. Live searches characterize the resulting rich-text miss. | Design symmetric rich-text normalization and its compatibility/rebuild path before changing existing data or analyzer semantics. This gap is not fixed by normalizing queries again. |
| Existing filters fold broader distinctions | `آباد` / `اباد` share tokens; Arabic short vowels are removed. | Review brand/product-name precision cases. Any change to inherited analyzer semantics requires a new immutable analyzer/compiler and replacement generation. |
| Exact keyword preservation does not establish exact-intent ranking | Keyword filters preserve digit script, punctuation, leading zeros and letter forms. A free-text request can also match another configured text field because the existing query combines fields with OR. | Step 3 must define exact model/SKU detection, priority and fallback. Do not claim normalization alone suppresses other text candidates. |
| Exact-query preprocessing already differs from explicit filters | Free-text queries use NFC plus edge trimming before both match and term clauses; explicit keyword filter strings are unchanged. | Step 3 must address IDs with decomposed Unicode or significant outer whitespace. Preserve current query/cursor semantics until that contract is implemented. |
| Resource-limited temporary engine startup was unqualified | One 1-CPU/1-GiB, 256-MiB-heap temporary instance did not become ready within 90 seconds; it was stopped and removed. Existing local access was then resolved and the live checks passed on the development engine. | Preserve startup evidence without inferring search capacity or changing unrelated running environments. No production hosting conclusion follows from this drill. |

The first live attempt ran 20 cases: 16 passed and four failed. Three failures exposed
the unsupported raw NFC equivalence; one exposed an overly restrictive test assumption
about OR search. The final suite asserts those limitations explicitly rather than
claiming that the implementation fixed them. Both initial and final results are retained.

Final gate: **130 passed, 0 failed, 0 skipped** (64 normalization checks including
28 live engine checks; 66 relevance-evaluator regressions). Formatting, lint, strict
type checks on the 13 affected/new source files and whitespace checks passed.
Owned test indexes were deleted with an absence check; no matching test indexes
remained, and the unsuccessful temporary container was removed.

[Verification identity and counts](evidence/normalization-20261116/verification.json),
[initial failures](evidence/normalization-20261116/initial-live-failures.xml),
[final test results](evidence/normalization-20261116/final-tests.xml),
[token observations](evidence/normalization-20261116/engine-token-observations.json),
and [cleanup evidence](evidence/normalization-20261116/cleanup.json) define this
delivery's bounded evidence. Full API/database, production relevance and performance
qualification remain separate.

## Step 3 findings — 2026-11-16

The owner assigned the next development step after Persian normalization. The
delivery adds optional caller-declared exact identity constraints to POST V1 and
contextual V2 search. The [implementation guide](EXACT_IDENTIFIERS.md) specifies
the contract, examples, pagination rules and required schema revision **0091**.

| Finding | Evidence and resulting behavior | Further investigation / decision |
|---|---|---|
| Existing exact clauses do not guarantee exact intent | Ordinary multi-field search can match another product's title. New `protected_identifiers` become mandatory AND conditions, with no textual fallback for missing or contradictory codes. | Clients must declare protected values. Automatic extraction from arbitrary Persian/Latin query text requires reviewed catalog-backed recognition rules and contrast pairs. |
| Free-text words cannot safely stand in for hard constraints | With declared protection, `q` ranks only within the protected set. Required size, capacity, color, price and stock conditions must use structured filters. | Define any future text-to-filter interpretation separately, including ambiguity and interaction with protection. |
| Canonical model reference and model label differ | `model_id` is an opaque canonical reference; `model_name` is analyzed text and is rejected as a protection selector. A tenant can declare a model code as an `identifiers` alias. | Agree the catalog convention before exposing a model-code control or implementing automatic recognition. No universal model-code field is invented here. |
| Identifier spelling can carry meaning | Raw values preserve case, script, punctuation, zeros, outer spaces and Unicode composition. Tests distinguish `A15/A15s`, digit scripts, NFC/decomposed values and similar partial codes. | If a customer needs equivalence, define and ingest explicit reviewed aliases. Do not normalize identifiers with the Persian text analyzer. |
| Identity values need not be unique | Two canonical products may legitimately share one declared identifier; the API paginates all qualifying products. | Decide duplicate-SKU/catalog validation policy using actual customer conventions. Exact equality alone does not imply a single product. |
| Units and sizes need declared context | Numeric filters correlate attribute key, kind, unit and scale on one nested value; categorical sizes correlate key and kind. Existing same-offer filters remain conjunctive on one offer. Tests reject tempting cross-attribute and cross-offer matches. | Bare `128`, `گیگ`, `M` and numeric clothing/shoe sizes remain ambiguous. Obtain vocabulary, unit and scale policy before extraction or conversion; GB/GiB are not silently converted. |
| Saved contextual requests have a database authority contract | Adding a normalized request key requires extending the closed validator, not only accepting it at the API. Migration 0091 checks the pinned registry and preserves old requests and grants. | Upgrade each matching application database before starting this source. Verification used an isolated temporary database; existing running application databases were not migrated. |
| Host cleanup audit includes unrelated processes | All four new host API scenarios passed their assertions, but the unchanged process-leak guard scans the host's entire process namespace and reported unrelated pre-existing processes. Independent before/after resource inventories were identical. | Preserve the unsuccessful host qualification and run the final API gate in an isolated process namespace with the original cleanup guard enabled. |
| Existing request-budget assertion predates billing | The isolated runner passed all four new journeys and cleanup, but `test_real_journeys_and_driver_budgets` observed 7 SQL statements / 3 transactions instead of 3 / 2 on an ordinary unprotected request. The existing `BilledSearchRoute` performs four preparation statements in one transaction, exactly the difference. That wrapper is committed in `04eee77`; the assertion originated in `bb800a4`. Neither is edited in this delivery. | Preserve the failed regression and unchanged expectation. Decide whether the budget measures the complete billed route or the underlying contextual operation, then qualify billing overhead separately. Search/PIT counts remained 1 / 1; no latency conclusion follows. |
| Pricing counts the existing `filters` array | `accounts/search_billing.py::request_quote` still uses `len(value.filters)`. New protected selectors are accepted through the shared request contracts but do not add a per-filter fee. No tariff or agreement is changed by this delivery. | Decide whether protected selectors should count as paid filter conditions before customer rollout. Any pricing change must follow the existing versioned tariff/agreement process. These API journeys use operator credentials and do not qualify new-selector wallet reservation/settlement. |

Protection is opt-in and requires a registered keyword identity field; omitting it
or passing an empty list preserves frozen request bytes, query bodies and cursor
fingerprints. No new analyzer, compilation, physical index generation, customer UI
or additional engine lookup is introduced. Automatic correction, extraction,
production relevance and latency remain outside this bounded correctness delivery.

Focused results: **64 protected-identifier tests passed**, including five real
OpenSearch checks; **90 real PostgreSQL migration tests passed**. The isolated API
run recorded **four new journeys passed, one existing budget test failed**, with
the full unchanged resource audit enabled and no cleanup error. The retained
failure means the combined API gate is not wholly green. The old host run is also
retained rather than presented as a clean qualification.

The V2 journey was then extended to browse an additional allowed brand-facet page,
replay it, exhaust the protected set and reject the facet cursor after release.
That changed case **passed separately**, with the unchanged full resource audit.
An initial fixture tried to publish an unsupported global identifier facet and
was rejected by the existing policy; that failure is retained. The final fixture
uses distinct brands on protected products plus an unprotected brand on another
product. No facet-policy restriction was changed to make the test pass. Both
temporary database containers, all task-owned runners and private inputs were
removed, with zero retained owned request resources.

The separate normalization/evaluation/contextual-unit regression run passed
**123 tests**, with **28 optional normalization engine cases skipped** in that
invocation. Those engine cases have their earlier Step 2 evidence; they were not
rerun or claimed as passing in this Step 3 invocation. Scoped lint, formatting,
strict source type checks and whitespace checks passed. See the
[Step 3 evidence directory](evidence/protected-identifiers-20261116/README.md) for
the exact scope, source identity, preserved failures and cleanup records.

## Step 3 customer billing follow-up — 2026-11-17

The owner resumed development and requested final verification. This continues
Phase 2 Step 3; reviewed aliases (Step 4) are not implemented. The
[follow-up report](CUSTOMER_BILLING_VERIFICATION.md) records the bounded scope.

| Finding | Evidence and disposition | Remaining investigation |
|---|---|---|
| Billing fingerprinted malformed Unicode before schema validation | Four billed V1/V2 query/identifier cases raised `UnicodeEncodeError`. The guard now returns `400 INVALID_REQUEST` before reservation. Valid request hashes and prices are unchanged. Initial failures are retained. | The fix covers the billed search boundary; no universal operator/standalone-quote input-hardening claim. |
| Existing customer testing included a real unprotected journey | `test_endpoint_only_signup_to_published_search_with_real_workers` uses real workers/search; some other customer billing tests mock search. The earlier Antigravity handoff's broad wording was corrected. | Keep real protected evidence distinct from mocked pricing checks. |
| Protected prepaid customer correctness is now exercised | Real customer V1/V2 searches, pages/facets, raw saved selectors, billing quotes/headers/ledger, retry conflicts, cross-account and released cursors, chargeable empty results, refunds and free release passed. | Pricing of protected selectors remains a product decision. Existing ordinary-request SQL-budget failure remains open. |
| Reviewed query aliases have no runtime implementation yet | Read-only design review found an immutable contextual-policy extension could support bounded reviewed whole-query phrase aliases without changing analyzers/index mappings. No alias schema, compiler, migration, dictionary or serving change was made. | Review a finite tenant vocabulary, scope/provenance and contrast cases before Step 4 implementation. |

Final focused gate: **11 passed, 0 failures, 0 errors, 0 skips**. The original full
resource audit remained enabled; source hashes match current code and owned
resources were cleaned. The [new evidence](evidence/customer-billing-20261117/README.md)
preserves the four initial failures and final results separately from historical
Step 1–3 qualification. This is not overall Phase 2 acceptance or production release.

## Step 5 conservative spelling alternatives — 2026-11-20

The owner delegated UX, UI and cost choices for Step 5. The implementation uses
explicit alternatives for empty V2 results, with the existing architecture and
ordinary search pricing. See [the feature guide](CONSERVATIVE_CORRECTION.md).

| Finding | Engineering disposition | Remaining investigation |
|---|---|---|
| A raw term suggester ignores the search query's filters | Collect candidate titles through a filtered aggregation in the same PIT request, retaining compiled scope, frozen time, suppression and strict tenant/item identity checks. | Retain real catalogue visibility and suppression contrast cases during release qualification. |
| Bounded matching cannot establish global vocabulary uniqueness | Limit to two targets, one edit, fixed prefix, sixteen term expansions and sixteen candidate documents per target; abstain on ambiguity or overflow. No percentage confidence or automatic replacement. | Human-reviewed typo/clean-query contrast pairs and real catalogue coverage remain required. |
| Existing multiword search uses OR text matching | Preserve positive original results; a typo beside a valid matching word does not trigger empty-result assistance. The test oracle was corrected rather than changing search semantics. | Phrase/operator/fuzzy retrieval controls require their own later scope and evaluation. |
| Same-request alternatives still consume engine CPU | Default the feature off, retain admission/deadline/byte limits, and add no service, SQL lookup or second search. Quotes and prices remain unchanged. | Representative search/suggestion load, including positive queries with the opt-in enabled, is not qualified by synthetic correctness tests. |
| Category-capable fixtures select catalog-index-v2 | Give reused fixture offers their required commercial freshness through normal mutations before asserting correlated price/stock eligibility. Independently verify the ordinary corrected query first. | No serving freshness rule was relaxed. |

## Step 6 explicit text matching — 2026-11-24

The owner continued Phase 2 development with UX, UI and expense choices delegated.
The [feature guide](TEXT_MATCHING.md) records the explicit V2 controls and the
[completion evidence](evidence/text-matching-20261124/README.md) records the gate.

| Finding | Engineering disposition | Remaining investigation |
|---|---|---|
| Existing multiword matching is OR within each analyzed field | Preserve `any_words` default bytes and V1 behavior. Add explicit `all_words` and analyzed phrase choices instead of changing existing searches. | Use real query judgments to assess precision/recall by mode; all-word matching does not combine words across separate fields. |
| Approximation can alter model/unit meaning | Prefix only an eligible last word; fuzzy only the first two eligible occurrences, with one edit, prefix two, no transpositions and sixteen expansions. Codes, units and mixed scripts remain ineligible; declared protected identifiers reject approximate modes. | Catalog-specific short brands and vocabulary outside the conservative script/length guards need reviewed evidence before relaxing bounds. Other words still use the inherited analyzer. |
| Bounded term expansion is incomplete | Explain limits in Persian/English; never switch modes or rewrite automatically. Preserve full-query keyword equality. | Measure missed completions and typo contrast pairs; a sixteen-expansion cap cannot guarantee global vocabulary coverage. |
| Combining aliases and approximate modes obscures intent and multiplies work | Apply aliases only to any/all-word modes. Disable Step 5 candidate collection for every nondefault mode. Report only actual alias use and pin the accepted mode to results. | A future combined interpretation pipeline requires separate design and evaluation; none is assumed here. |
| Same call count does not prove equal cost | The observed strict V2 request retains one engine search, seven SQL statements and no database connection during engine I/O. Editing controls is free; execution retains the ordinary tariff. | Representative engine CPU, latency, throughput and mixed-mode traffic remain unqualified. No serving capacity claim follows from correctness tests. |
| Legacy V1 tests encode a specific serving path | The main runner forced indexed mode and hit a canonical-scope assertion after 171 passes. Run the remaining nine unchanged cases in their intended legacy mode; contextual fixtures opt into indexed mode locally. | Preserve the failed log and environment flags. Future combined gates should partition legacy/indexed tests explicitly. No assertion or runtime behavior was weakened. |
| Demo matching is not the production analyzer | Verify the real modes with OpenSearch 3.8 and characterize the demo as UI evidence. Repeated-word fuzzy selection now uses positions in both implementations. | The demo retains its historical default substring/AND behavior; do not infer production OR or language-analysis relevance from demo results. |

All 180 selected backend cases passed across the main run and corrected
continuation, including 64 new Step 6 cases. The customer panel passed 108 tests,
static/build checks and bilingual desktop/mobile browser workflows. Scoped backend
static checks and original dependency resource audits passed. Migration 0097 was
verified only in the isolated test database. Owned resources and temporary
credentials were removed; six existing containers were preserved during cleanup.
Real-catalog judgments, representative load and deployment remain separate work.
