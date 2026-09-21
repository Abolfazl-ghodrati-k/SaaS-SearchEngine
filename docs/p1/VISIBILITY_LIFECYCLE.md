# P1.2 generic publication visibility lifecycle

`POST /v1/canonical/mutations` implements the frozen lifecycle-domain
`set_visibility` operation. Its payload is `{"active": true}` for publication and
`{"active": false}` for explicit unpublication. Tenant and source identity still come
only from the verified credential; the envelope carries current incarnation, authority
generation, scope epoch, head revision and metadata-domain revision fences.

The supported state machine is:

```text
unpublished --set_visibility(active=true)--> active
active --set_visibility(active=false)------> unpublished
```

Each accepted flip increments the canonical item head revision and scope mutation
revision. It preserves item ID, incarnation, incarnation generation, metadata,
metadata-domain revision and deletion floor. A tombstone rejects visibility mutation;
only explicit `recreate` can allocate a new unpublished incarnation. An exact event retry
returns its original receipt, while conflicting event reuse and stale head/domain,
incarnation, authority or scope fences reject without state or work side effects.

No second visibility store was added. Canonical `lifecycle` remains truth and the existing
mutation receipt, journal, outbox, projection, generation-bound indexing, strict external
projection revisions, visibility proof and search-time canonical head gate are reused.
Migration `0021` adds no table or lifecycle state; it only extends the narrow
`SECURITY DEFINER` canonical transition function so the RLS-bound application role can
perform the already-frozen bidirectional transition.

Unpublication is authoritative at canonical commit. Public search checks the exact active
canonical head, so an old OpenSearch document or late worker cannot restore visibility.
Workers subsequently materialize and index an `unpublished`, non-searchable document.
Receipt status can reach `indexed`, but `visible` is emitted only while that exact receipt
head is still the current active canonical head. Republish creates ordinary durable work
for current canonical metadata and the same incarnation.

Snapshot metadata updates preserve an existing active or unpublished lifecycle. Complete
owned-scope absence retains its existing tombstone semantics. Public canonical entity and
scope recovery reads expose lifecycle, incarnation, head/domain revisions and current
authority/scope fences required to resume safely after losing all client-local state.

Run the live restart proof with:

```powershell
.\scripts\visibility-lifecycle-restart.ps1
```
