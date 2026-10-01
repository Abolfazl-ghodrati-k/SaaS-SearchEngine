# Canonical item lifecycle

PostgreSQL is the item authority. Every accepted mutation commits the canonical row, immutable receipt, journal entry, and outbox work in one transaction. OpenSearch receives only asynchronous, rebuildable materializations.

```mermaid
stateDiagram-v2
    [*] --> Unpublished: create
    Unpublished --> Unpublished: replace / patch
    Unpublished --> Active: atomic publication
    Active --> Active: replace / patch
    Unpublished --> Tombstoned: delete
    Active --> Tombstoned: delete
    Tombstoned --> Unpublished: explicit recreate\nnew incarnation
```

`create` is valid only for an identity with no retained canonical row. It starts incarnation generation 1 at head revision 1 and metadata domain revision 1. A create for a live, unpublished, active, or tombstoned identity is rejected; deletion never makes ordinary create valid. An exact event retry returns its original receipt before current fences are evaluated.

`replace` replaces the complete metadata domain. `patch` uses an explicit field mask. The current title-only contract accepts exactly `field_mask: ["title"]`; the payload must supply that field, duplicate or unknown paths are rejected, and title cannot be null. Both operations preserve lifecycle and incarnation, increment head and metadata domain revisions once, and require exact current CAS values.

`delete` retains the row as a tombstone. It increments head once, keeps the last metadata domain revision, clears metadata, records `deleted_at`, and sets `deletion_head_revision` to the new head. A repeated delete is rejected as `ENTITY_TOMBSTONED`. Search joins every hit to current canonical and visibility state, so the item becomes ineligible immediately even before the tombstone reaches OpenSearch.

`recreate` is valid only at an exact tombstone head and domain revision. It creates a fresh UUID incarnation, increments the monotonic incarnation generation, increments head and metadata domain revisions, retains the deletion floor, and starts `unpublished`. It does not inherit deleted metadata. Publication is required before public serving.

## Revision and fence invariants

- `head_revision` never resets. Create initializes it to 1; every accepted replace, patch, delete, recreate, or publication transition advances it once.
- `domain_revision` never resets. Create initializes it to 1; replace, patch, and recreate advance it. Delete and publication do not change metadata content, so they retain it.
- `projection_revision` is worker-owned and monotonic. Worker retries never change canonical revisions.
- Platform CAS requires exact expected head and domain revisions. Stale requests create no records and advance no revision.
- Authority generation, scope epoch, tenant, source, principal registration, credential version, and domain ownership remain mandatory fences.
- `incarnation` identifies one lifetime. Asynchronous work carries it through outbox, materialization, index, and visibility state. Work from an older lifetime is superseded and cannot acknowledge the current one.
- `deletion_head_revision` is a durable lower bound. Recreation retains it while advancing beyond it.

The application role cannot update canonical rows directly. Security-definer functions check authenticated session context and constrain allowed transitions; PostgreSQL RLS continues to isolate tenant reads and writes.

Generation rollback cannot bypass these invariants. Before a retained index serves again,
Task 13 reapplies current materialization for every item through immutable boundary R.
Deleted items are represented by retained tombstone materializations, unpublished items
remain `searchable=false`, and recreated items carry the new incarnation and higher
revision. Any authority, scope, placement, or mutation drift after R invalidates the
rollback instead of resurrecting historical searchable content.

