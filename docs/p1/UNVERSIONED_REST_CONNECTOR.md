# Unversioned authoritative REST connector fixture

This reference connector proves the generic Core boundary for sources whose REST API is authoritative and whose unordered, duplicated webhooks are triggers only. It never derives chronology from webhook order, hints, timestamps, receipt order, or connector-local counters.

Every claimed webhook work item rereads the source REST item and the public canonical entity, computes the desired generic mutation, and submits current public CAS, incarnation, authority, and scope fences. `REVISION_CONFLICT`, `INCARNATION_CONFLICT`, and `SNAPSHOT_FENCE_CONFLICT` cause a complete source/platform reread and recomputation. Confirmed REST absence may tombstone; timeouts, 5xx responses, malformed responses, and incomplete enumeration never imply deletion.

SQLite stores only tenant-scoped webhook dedupe, pending/retry/quarantine state, attempts, and leases. Correctness does not depend on the optional platform cache table. Removing that cache and restarting recovers from REST plus `GET /v1/canonical/entities/...` and the public scope checkpoint.

Complete reconciliation captures a scope checkpoint, performs an authoritative enumeration, uploads bounded snapshot chunks, completes the canonical manifest, and requests generic snapshot apply. An empty catalog uses zero chunks and `digest([])`. Partial enumeration stops before snapshot creation. A stale or superseded observation is rebuilt under a new snapshot identity after a new checkpoint and enumeration.

The Core package imports no connector module. The connector uses public HTTP APIs and has no PostgreSQL or OpenSearch dependency. The local fixture exposes REST truth and controlled failures; its webhook payload contains only `event_id`, `item_id`, and a non-authoritative hint.

## Verification

```powershell
docker compose --profile test run --rm tests pytest -q tests/test_unversioned_connector.py
.\scripts\unversioned-connector-live.ps1
```
