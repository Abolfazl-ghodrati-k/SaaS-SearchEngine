# P1.2 atomic bounded-scope publication

`POST /v1/publications` atomically promotes a bounded set of staged items from `unpublished` to `active`. Tenant and source come only from the verified bearer credential. The request supplies a durable publication ID, current authority generation, current scope epoch, scope ID, and 1–1000 unique item IDs.

```json
{
  "schema_version": "1.0",
  "publication_id": "catalog-release-42",
  "authority_generation": 1,
  "scope_epoch": 1,
  "scope": {
    "scope_id": "items",
    "item_ids": ["item-123", "item-456"]
  }
}
```

The API locks the source's ownership scope and staged items in deterministic order. Before changing any item it validates source ownership, lifecycle authority, authority generation, scope epoch, item ownership, item scope, and unpublished lifecycle. One PostgreSQL transaction then:

1. inserts the immutable publication header and journal;
2. changes every item to `active` and advances its head revision once;
3. records every prior and resulting item revision;
4. creates one normal projection outbox job per item;
5. advances the scope mutation revision.

The API returns only after this transaction commits. It acknowledges canonical publication with `202`; it does not claim indexing or search visibility. Projection, generation-bound indexing, and search-path visibility continue asynchronously without a forced OpenSearch refresh.

The `search_app` role has no general canonical update permission. Two `SECURITY DEFINER` database functions provide only deterministic staged-row locking and the exact `unpublished` to `active`, revision-plus-one transition for the transaction's verified tenant and source. Existing RLS remains forced on canonical and publication tables.

`publication`, `publication_item`, and `publication_journal` retain the publisher principal, tenant, source, publication identity, authority fences, affected item set, time, request identity, and resulting revisions. `publication_kind` plus the JSON affected-scope descriptor allow a later snapshot/chunk protocol to reuse this boundary.

An exact retry returns `200` and the original result. The normalized request hash is checked before current generation and epoch fences, so fence advancement does not duplicate a completed publication. Reusing the publication ID with different content returns `409 IDEMPOTENCY_CONFLICT`.

Run verification with:

```powershell
docker compose --profile test run --rm tests
.\scripts\publication-restart.ps1
```
