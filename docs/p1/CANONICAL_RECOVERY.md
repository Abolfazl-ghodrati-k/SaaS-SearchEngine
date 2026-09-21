# Canonical CAS recovery reads

External integrations recover generic platform concurrency state through authenticated public
reads; they never query Search Platform PostgreSQL. `GET /v1/canonical/entities/{type}/{id}`
returns the caller-owned entity identity and current incarnation, lifecycle, head revision, the
source-authorized metadata domain revision/payload state, and its scope fence. Tombstones retain
their incarnation and revision floors but expose the cleared metadata domain with no payload.

`GET /v1/canonical/scopes/{scope_id}/checkpoint` returns the caller-owned selector, lifecycle
permission, authority generation, scope epoch, and durable mutation revision. These values let a
CAS client resume after local state loss, snapshot application, or concurrent accepted work. They
are platform fences and checkpoints, not source versions or evidence of upstream chronology.

Both routes derive tenant and source only from the verified credential. Existing forced RLS and
explicit tenant/source predicates prevent cross-tenant or cross-source reads. A missing entity and
an inaccessible foreign entity both return the same `RESOURCE_NOT_FOUND` response. No projection,
index, worker, journal, credential, or foreign-domain state is exposed.

An authorized `REVISION_CONFLICT` includes only expected/current head and metadata-domain
revisions. The failed request has no side effects. The platform never changes the caller's
precondition, merges the payload, or retries it. A CAS integration must reread its authoritative
source, reread canonical state, recompute the desired mutation, and use a new event identity.

CAS detects platform concurrency; it does not establish source chronology. Webhook IDs, arrival
order, receive timestamps, and platform acceptance order are not source versions.

No migration is needed: canonical identity/revisions/lifecycle are already durable in
`canonical_item`, and authority/scope/mutation fences are already durable in `ownership_scope`.
This surface implements only the existing item/metadata P1 shape; it adds no connector, offer,
inventory, unpublish, OpenSearch, or generation behavior.

Run `./scripts/canonical-recovery-restart.ps1` for the live PostgreSQL/API restart proof. It
commits two revisions, restarts both services, recovers the entity and scope CAS basis through the
public API, and submits revision three without connector-local revision state.
