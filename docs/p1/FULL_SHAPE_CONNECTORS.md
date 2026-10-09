# File/export and distinct REST/webhook catalog connectors

Run `python -m search_platform.connectors.catalog_cli export|rest|webhook --config
config.json`. Imports additionally require `--run-id`; export requires `--file`.
The JSON configuration supplies `platform_url`, fixed `source_id`,
`platform_token_env`, `state_path`, and, for REST, `remote_url` and optional
`remote_token_env`. Webhooks require `webhook_key_env` with at least 32 bytes.
Credentials are read from environment variables and are not stored in config or logs.
The webhook server defaults to loopback port 8098; TLS/authenticated ingress belongs
to the chosen deployment. The source is fixed by configuration and bearer claims.

Export files are UTF-8 NDJSON records with `entity_type`, `entity_id`, `payload`, and
optional `deleted`. All eight families are supported. Order referenced parents before
dependents; references contain source IDs and the adapter resolves current canonical
incarnations through public reads. Import uses normal canonical CAS mutations,
receipts, journals and outboxes. Visibility/publication is a separate explicit
canonical action, preventing accidental publication while an import is incomplete.

An SQLite WAL/FULL sidecar commits the export digest, routing binding, immutable
request/event and record checkpoint. Resume must use the exact file/run/routing;
a modified manifest fails. Concurrent execution is serialized and an ambiguous
canonical response retries the same request before advancing the checkpoint.
Concurrent first opens handle SQLite's WAL lock upgrade within the existing
ten-second state wait budget. An exhausted wait reports `CONNECTOR_STATE_BUSY`;
other initialization faults fail immediately. Failed initialization, including a
routing lookup failure, closes its connection. WAL/FULL durability remains required.

REST reads `/catalog?cursor=...`, expecting a closed `{records,next_cursor}` page
with at most 100 records and 1 MiB. Authoritative per-entity refresh reads
`/catalog/{entity_type}/{entity_id}`. Remote authentication headers are configured
outside Core. Timeout is 10 seconds; transport failures, 429 and transient 5xx have
four bounded attempts with exponential backoff. Malformed pages, cursor cycles,
record shapes and routing are rejected. Durable pages and immutable canonical
requests survive restart; remote state never becomes platform authority.

POST `/webhooks/catalog` takes `X-Delivery-ID` and `X-Signature-SHA256`, the hex
HMAC-SHA256 of exact body bytes. Body is exactly `{entity_type,entity_id}` and at most
1 MiB. Signed notifications enter a durable queue; a separate loop rereads current
remote state. Duplicate IDs must address the same entity. Out-of-order notifications
cannot apply old payloads. A definitive stale CAS loses; the adapter performs a fresh authoritative remote
read, persists a new event/request and its prior attempt, and retries at most four
times. An ambiguous response keeps the original immutable request. Core receives no customer database or engine credentials.

Real subprocess SIGKILL tests exercise canonical/checkpoint boundaries for all three
transports. Retain sidecar state and its routing binding across deployments. Distinct
adapter instances require distinct state files; do not copy another source's file.
