# Release decision assembly

P3-06 is preparation only. Step 5 Gemini QA and Codex acceptance are pending.
Engineering readiness is `not_evaluated`; customer release is `no_go` and live
traffic is unauthorized. This guide and the
[decision template](../../qualification/p3/p306-release-decision-template.json)
assemble a reviewable decision. They introduce no executable release command and
authorize no service, migration, benchmark, deployment or traffic stage.

## Provisional source identity

The release preparation checkout inherits these identified inputs:

| Input | Identity | Qualification boundary |
|---|---|---|
| Accepted Step 3 | `9932938d8a9cd559f24d8349f6c84a7ad33f4665` | Exposure and attribution engineering checkpoint |
| Step 4 packaging commit | `21da84819dadf4aab6255ffc0ec35da3b4783f36` | Accepted synthetic replay/shadow preparation; selected real incumbent and human relevance remain open |
| Provisional Step 5 input | `45128f25521ef944abbb31abe414c41ea4b1147d3b35372e8e6cc913dbd47dd2` | Combined 35-file source manifest, pending Gemini QA and Codex acceptance |

The checkout base is the Step 4 commit; Step 5's eighteen changed/new files were
copied from that provisional manifest. Step 6 documentation does not turn those
bytes into an accepted release candidate. Freeze a new complete candidate after
accepted fixes, with its Git base/commits, dirty-file manifest if present, image
digests, schema/configuration and artifact hashes. HEAD alone is insufficient.
The inherited migration and runtime guard target schema `0104`; no migration is
performed by this preparation.

## Assemble the decision

1. Preserve the original Step 3–5 manifests, failed attempts and QA reports.
   Record Codex's exact Step 5 acceptance or remaining defects before claiming an
   accepted integrated engineering candidate. Reuse historical evidence only
   with matching candidate inputs, behavior, workload and topology, explaining
   the match; otherwise request a current-candidate run from Gemini.
2. Fill the template's release scope: selected lexical operations and compiled
   adapter, customer/source approval, data/privacy/retention/deletion policy,
   deployment images and physical topology, representative workload/catalog,
   metrics, margins, freshness/recovery objectives, owners and approvals. These
   inputs are currently missing; null fields are blockers rather than defaults.
3. Assign each gate `required`, `not_applicable` or `unresolved`, with a reason
   and decision owner. A scoped non-applicability decision needs its approval
   reference. Missing evidence or authorization cannot justify marking a gate
   inapplicable. Reconcile the declared target with
   [CUSTOMER_PILOT](../p1/CUSTOMER_PILOT.md),
   [regional qualification](../p1/PERFORMANCE_RESTORE_HA.md), the
   [migration ledger](../architecture/kafka-search-migration/README.md) and the
   [evaluation roadmap](../research/evaluation-roadmap.md).
4. For each applicable gate, attach evidence records using the template's
   slots: exact candidate, workload and topology identities, raw artifact/hash,
   command, observed outcome and failed-attempt references. Keep local synthetic
   characterization separate from the selected regional/customer requirements.
   Existing regional requirements remain open; this preparation authorizes
   neither a 24-hour soak nor a 500-QPS campaign and does not waive them.
5. Record an explicit `go` or `no_go` before each authorized expansion. A `go`
   requires applicable passing evidence, approved scope/thresholds, named owners,
   a verified rollback and stage authorization. A `no_go` names the missing or
   failed gates and records the incumbent serving state. Preparation leaves all
   execution stages at `no_go` with engineering assessment `not_evaluated`.

Current human-reviewed offline parity, selected real-incumbent comparison,
successful shadow rehearsal, dependable attribution and approved regional
requirements cannot be replaced by synthetic stub rankings or a local pass.
Preregister the live experiment using the
[Step 5 template](../../qualification/p3/p305-ab-preregistration-template.json):
independent assignment unit, repeat visits, outcome maturity, missingness,
primary metric, sample size/power, margins, guardrails and stopping rules all
need explicit approval before live evaluation.

## Preserve serving and rollback boundaries

Measurement and routing remain default-off. An approved isolated native shadow
rehearsal requires `SEARCH_INDEXED_ENABLED=true` in its inherited child
environment, as described in [shadow preparation](INCUMBENT_SHADOW.md). That
rehearsal setting does not authorize global measurement, source admission,
routing, live mirroring or customer traffic. Follow the existing
[measurement](EXPOSURE_MEASUREMENT.md) and
[routing](CONTROLLED_ROUTING.md) guides for the actual contracts and operator
commands; this assembly guide does not replace them.

Name the rollback operator and approver, trigger/stop thresholds, observation
boundary, measured rehearsal envelope, retained configuration/generation and
recovery evidence. The audited traffic switch sends new first requests to the
incumbent after its fenced commit. Already admitted/in-flight requests retain
their recorded backend. Same-key paid retries remain pinned through routing
retention, including after session/native expiry; physical proof purge ends that
guarantee. Owned continuations follow the original backend's native expiry, and
releases use its recorded backend and cleanup rules. A candidate or observer failure
must not cause an automatic second paid backend call. Account for observer
threads, billing/refunds and context/PIT/lease cleanup when establishing recovery.

Traffic rollback, retained-generation/configuration recovery and schema
downgrade are separate operations. Traffic rollback keeps schema `0104` and its
audit/assignment history. It is not permission to downgrade a populated database;
the migration's history-preservation guard must remain intact. Any future schema
change or recovery drill needs its own authorized scope and preservation plan.

Keep incumbent-primary as the release plan until applicable gates pass; record
the actual serving state separately rather than inferring deployment state from
source defaults. The final decision must distinguish engineering readiness from
customer release status, identify the last authorized stage and retain all open
gates. No production or live stage is authorized by this document.
