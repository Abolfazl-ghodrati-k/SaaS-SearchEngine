# P1 Task 5 public lexical search

`GET /v1/search?q=<query>` is the first public search endpoint. It uses the existing bearer credential. Tenant, generation, and physical-index selection are server-owned; they are not accepted as request parameters.

For each request, the API authenticates the source and resolves at most one PostgreSQL `search_generation` row whose state is `active` and whose seed is complete. No active row returns `200` with `{"items": []}`. The resolved generation ID is retained for the whole request, including visibility validation, so an activation change affects only later requests.

The private adapter queries only that generation's concrete `sp-title-v1-<generation>` index. Candidate production is an analyzed `match` query on `title`. Mandatory filters require the authenticated tenant, `lifecycle=active`, and `searchable=true`. Results sort by `_score` descending and `item_id` ascending. The API then requires exact matching PostgreSQL `visibility_progress` evidence for generation, tenant, item, incarnation, canonical revision, projection revision, and materialization hash. It also confirms that the matching canonical revision and incarnation are still active before returning the item.

The public response is intentionally small:

```json
{
  "items": [
    {"item_id": "item-123", "title": "Example title"}
  ]
}
```

OpenSearch transport errors, missing active indexes, timeouts, and shard failures return `503 SEARCH_UNAVAILABLE`; they never become a successful empty response. Missing or invalid credentials retain the existing `401 AUTHENTICATION_FAILED` response.

The lifecycle migration permits the frozen `active`, `unpublished`, and `tombstoned` values. Canonical create still produces only `unpublished`; Task 5 adds no publish mutation. Only an active materialization is emitted as searchable.

Run all checks with:

```powershell
docker compose up --build -d --wait
docker compose --profile test run --rm tests
./scripts/search-restart.ps1
```
