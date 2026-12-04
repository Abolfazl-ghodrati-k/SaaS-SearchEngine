# Exposure and outcome measurement

P3-03 provides an opt-in HTTP integration for a synthetic pilot on schema `0103`.
The customer backend authenticates registration, event collection, analysis, and
privacy operations. A storefront forwards its render and click observations to
that backend. Cart and purchase events come from the backend's commerce records.

## Customer flow

1. POST `/v1/measurements/searches` with a fresh `search_id`, an opaque `session_id`
   UUID, and the intended V2 search body in `search`. Reuse the same IDs and body
   for a transport retry. The response includes a `search_reference` valid for
   fifteen minutes. Registration records an assigned attempt even if the caller
   fails to send the search.
2. POST `/v2/search` with the same body, the ordinary billing `Idempotency-Key`,
   and `X-Search-Measurement` containing that reference. A successful response
   includes `X-Search-Results-Reference`, which binds its ordered items and
   positions to the authenticated tenant, source, session, pilot, and search,
   including the returned catalog generation, compiled configuration digest,
   and search policy digest. Accepted events retain those version identities.
   Register each cursor request with its own search ID to measure a later page.
3. POST `/v1/measurements/events` with `events`, an array containing up to twenty
   item events. Each event supplies `event_id`, `event_type`, `occurred_at`,
   `reference`, `item_id`, and `position`. Positions start at one within the
   returned page. Supported types are `impression`, `click`, `cart_add`, and
   `purchase`. A purchase also requires an opaque UUID `business_key` for the
   commerce order line. All requests fit the existing 16 KiB HTTP body limit.
4. GET `/v1/measurements/events/{event_id}` to confirm durable event acceptance.
   GET `/v1/measurements/report?since=...&until=...&as_of=...` to recompute the
   counts and outcome joins known by a specified receipt cutoff. Use timezone-aware
   timestamps and a window of at most thirty days. The report defaults to the
   configured pilot; pass `pilot=<pilot_id>` to audit a previous retained pilot.

An impression records an item actually rendered by the client. A search response
or an idempotent billing replay creates an impression when the customer submits a
render event. A new render observation gets a new event UUID. Retrying delivery
of that observation reuses its original event UUID. Shadow integrations submit
zero render observations for results that users never saw.

```json
{
  "search_id": "00000000-0000-4000-8000-000000000001",
  "session_id": "00000000-0000-4000-8000-000000000002",
  "search": {"q": "دفتر", "size": 20}
}
```

```json
{
  "events": [{
    "event_id": "00000000-0000-4000-8000-000000000003",
    "event_type": "impression",
    "occurred_at": "2026-12-03T12:00:00Z",
    "reference": "<X-Search-Results-Reference>",
    "item_id": "catalog-item-1",
    "position": 1
  }]
}
```

## Controls and trust

Collection defaults to disabled. Configure `MEASUREMENT_ENABLED=true`, an exact
`MEASUREMENT_SOURCES` JSON array of `tenant/source` pairs, and
`MEASUREMENT_SIGNING_KEYS` as a secret JSON object of one to four key IDs and
secrets. Each secret has 32 to 512 bytes. `MEASUREMENT_ACTIVE_KEY_ID` selects the
signing key. Keys are independent of account JWT credentials. Distribute the same
configuration to replicas, and retain old verification keys for outstanding
references during rotation. A removed key revokes its references.
Apply these variables to the API process itself. The base Compose file does not
forward measurement settings; a Compose deployment needs an explicit environment
override for them. Enabling or disabling collection requires restarting the API
processes so the receipt workers follow the selected setting.

`MEASUREMENT_PILOT_ID` defaults to `synthetic-pilot` and
`MEASUREMENT_VARIANT` defaults to `baseline`. Registration pins each session's
variant within a source and pilot for its retained history. These values label
the measured flow. Controlled traffic allocation is P3-05 work.

Customer integration keys use `events:write` for registration, event collection,
and session deletion, and `events:read` for status and reports. The source and
tenant come from authentication. Every measurement table has forced row-level
security for both identifiers. Keep integration credentials in the customer
backend. A valid signed result reference establishes which results were eligible.
The customer backend remains responsible for the truth of reported actions.

Opaque session and order-line UUIDs carry no personal identifiers. Raw search
queries, signed tokens, and credentials are excluded from persisted measurement
events and application metric labels. Search bodies are stored as SHA-256 digests.

## Attribution and reports

Each accepted event is committed to PostgreSQL before HTTP `202`. Retries with
the same event ID and semantic payload return the original event. A conflicting
payload returns `409`. The purchase business key also deduplicates a commerce
retry that uses a different transport event ID and returns the original accepted
event ID. A changed search, item, timestamp, position, or result version conflicts.
Batches commit atomically; one invalid event rejects the entire batch.

Clicks join to an impression for the same search, item, position, catalog
generation, compiled configuration, and policy whose occurrence time precedes
the click. Carts join to the last eligible click for the same session,
pilot, and item within thirty minutes. Purchases use a twenty-four-hour click
window. Ties use event UUID order. A click can arrive before its impression, and
the report recomputes the join once both facts are present. Purchases become
mature forty-eight hours after their occurrence. An event received more than
five minutes after occurrence is counted as late. Event clocks may be at most
five minutes ahead of receipt time.

Reports include registered attempts, successful and failed response receipts,
attempts with unknown receipt, eligible item counts, actual renders, joined and
unjoined actions, duplicate submissions, late events, and purchase maturity.
Attribution details are capped at one thousand rows, with a truncation flag.
Counts cover all retained facts within the report's bounded scope. Historical
reports are reproducible while those facts survive retention and privacy deletion.
Search and assignment counts use registration time in `[since, until)`. Action
counts use event occurrence time in that interval; duplicate counts use receipt
time. Joins can use earlier retained clicks and renders outside that interval,
provided they were known by `as_of`. Comparisons must retain these window
definitions rather than treating every count as a single registration cohort.

The search route submits response receipts to a per-process queue of at most 256
entries. A worker uses one separate database connection. Queue overflow or write
failure increments its delivery counters. GET `/v1/measurements/diagnostics`
reports saved, suppressed, failed, and dropped counters for this source on the API
process that serves the call. Suppressed receipts include retries of already
observed searches and receipts for deleted or expired registrations. A
registered attempt without a receipt can represent a request never sent, a client
failure, or lost observer work. It has an unknown response outcome. The response
receipt describes what the API produced. The render event describes exposure.

Search response bodies and pricing use their existing lifecycle. Measurement
adds signed headers and asynchronous receipts. An oversized result reference
sets `X-Measurement-Status: reference_unavailable` and preserves the paid response.
Signed references have a maximum of 8 KiB, so proxies must allow the required
header size. Use smaller page sizes if an integration's header budget is lower.

## Retention and deletion

`MEASUREMENT_RETENTION_DAYS` defaults to seven and supports one to thirty days.
Searches, events, and duplicate receipts inherit the original search's retention
deadline. Replays preserve that deadline. Expired facts are excluded from status
and reports immediately. Reducing the configured retention can also invalidate
outstanding longer references.
Retentions shorter than the forty-eight-hour maturity period cannot produce
mature purchase observations. The default seven days covers the v1 windows.

DELETE `/v1/measurements/sessions/{session_id}` removes the source's retained
searches and their events in one transaction. A deletion fence remains for
thirty-one days to reject late submissions and concurrent receipt writes.
Reports, event status, session deletion, and maintenance remain available while
collection is disabled.

An authenticated account can POST `/v1/measurements/retention/purge` to physically
delete up to one thousand expired searches and fences per call. Operators can
run `python -m search_platform.measurement.maintenance --tenant TENANT --source SOURCE`
with a privileged database role. Schedule maintenance for every enrolled source
and keep calling bounded batches until both counts reach zero. Physical removal
of idle-source data requires that maintenance job to run.

Per-source retention is bounded to 100,000 rows per measurement table. Admission
allows 1,000 search registrations and 2,000 events or duplicate receipts in a
rolling minute. Quota exhaustion returns a retryable `429`.

## Delivery state and rollback

Implementation awaits Gemini's execution of the P3-03 QA handoff. Migration
`0103` creates the measurement tables and extends API-key event scopes. Disable
collection to stop enrollment and collection, and continue retention and privacy
operations for the retained data. Downgrade requires clearing measurement history,
deletion fences, and event integration keys first.

Real-data enablement requires the integration owner's event source, identity,
consent, and retention decisions. This implementation supplies the synthetic
foundation for that integration.

Collected actions are facts for measurement. Search ranking and customer-defined
action weights are future work and have no effect on these APIs' current results.
