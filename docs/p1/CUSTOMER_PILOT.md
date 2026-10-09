# Chosen-customer P1 pilot

The frozen Task 15 P1.5 requirement is a literal chosen real customer with an
affected source and query adapter. The synthetic Task 18 corpus, full-shape
connectors, controlled admission and rollback checks are local preparation.
They do not count as that customer's acceptance.

## Inputs and configuration

Record the consenting customer owner, admitted tenant/source IDs, actual export,
REST or signed-webhook endpoint, source field mapping and incarnation/reference
policy. Select native ordering only when the source supplies durable monotonic
versions; otherwise select platform CAS. Register ordering and explicit source
priority before history. Keep credentials in the deployment secret store and out
of evidence. Record the customer query adapter's exact profile, typed filters,
facets, grouping recipe, currencies/scales and deterministic sort choices.

Use the [regional candidate](../../qualification/task18/deployment/README.md) with
actual immutable image digest, approved private PostgreSQL/OpenSearch CIDRs,
three provider zones, independent worker resources and durable shared object
storage. Reserve database connections for all processes, surge, workers and
operator recovery. Migrate serially to the current head before starting APIs.
Provision the protected metrics credential and actual trace exporter/collector;
verify exported traces in the chosen backend before claiming trace delivery.

## Admission and acceptance

Keep the customer source's operator-managed `source_search_policy.admitted=false`
while the representative complete catalog flows through normal canonical APIs
or the [full-shape connectors](FULL_SHAPE_CONNECTORS.md). Verify durable input
checksums/checkpoints, zero unexpected rejected records, reference ownership,
publication and normal projection/index/visibility convergence. Construct the
configured generation through compilation, managed construction, rebuild,
catch-up and validation. Preserve all original receipts and artifacts.

Capture a customer-approved expected result set for representative text,
filter/facet/sort, multiple-offer inventory, grouping and full cursor traversals.
Include empty/missing values, Unicode/ZWNJ, multiple authorized sources and a
different-tenant negative credential. Require exact eligible counts, no leaked,
duplicate or skipped results, same-offer selection and immutable provenance.
Open admission only for that source under explicit shared rate/concurrency limits;
record the operator change and verify another closed source still receives 403.

Execute the frozen regional performance protocol, including repeated warmup and
steady rates, separate ten-replica 500-QPS measurement, noisy-neighbor fairness,
24-hour soak, independent worker/engine scaling and admitted-scope ingestion.
Retain raw requests, status codes, latency percentiles, achieved rates, backlog,
resource/connection/WAL metrics and exact configuration/image/corpus hashes.
Do not substitute this workstation's shorter diagnostics for those gates.

## Rollback and recovery

Before each serving change, record the active generation, retained rollback
target, registry/compiler/analyzer digests and canonical checkpoint. Run the
normal controlled configuration rollout while customer traffic continues. A
generation change may produce typed stale/expired cursor responses; the adapter
must start a fresh traversal and preserve explicit error evidence. Recheck the
approved query set and all tenant/source fences after activation.

On a failed acceptance gate, close source admission, request retained-generation
rollback through the public controller and wait for its durable terminal state.
Verify original query/profile semantics before reopening. Do not rewrite old
generation artifacts or bypass serving authority through engine aliases.

Take a canonical backup plus owned object bytes. Restore into an isolated fenced
database, compare canonical/configuration/workflow inventories and reconstructed
engine ownership, then resume imports and the managed generation lifecycle. Keep
admission closed until current canonical proof and query parity pass. Exercise
API loss, worker termination, PostgreSQL interruption/reconnect, engine replica
loss and WAL/PITR according to [recovery qualification](PERFORMANCE_RESTORE_HA.md).

## Evidence and sign-off

The customer owner signs the affected source mapping, query adapter, observed
acceptance results and rollback procedure. The regional operator signs physical
zone/resource placement, exported telemetry and measured performance/recovery.
Store sanitized source/configuration hashes, exact commands, raw failed and
successful runs, migration head, backup hashes, checkpoints and decisions.
P1 release admission stays closed until the literal customer and regional gates
are supplied and executed. The currently available Docker Desktop context is
neither an available managed regional cell nor a chosen customer's environment.
