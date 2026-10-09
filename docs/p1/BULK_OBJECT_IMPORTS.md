# Resumable bulk and object imports

The authenticated source uploads content using `POST /v1/canonical/objects`, creates
`POST /v1/canonical/bulk-operations`, and registers numbered objects with
`PUT /v1/canonical/bulk-operations/{id}/chunks/{ordinal}`. The equivalent `/records/`
route stores bounded NDJSON records as an owned object. The manifest declares exact
chunk and record counts. Actions are `validate`, `commit`, and `abort`; status and
paginated outcomes are source-private GET operations.

Limits are 1 MiB per object, 100 records per chunk, 1,000 contiguous chunks and
100,000 records per operation. Validation checks complete manifest ownership,
checksums, ordered chunks, UTF-8 NDJSON and declared counts. It reads one object at a
time. Commit queues durable work; it does not synchronously apply the import.

The ingestion worker claims a bounded lease and applies one chunk per transaction.
Each record uses the ordinary typed canonical mutation service and a savepoint;
invalid records receive durable rejected/conflicted outcomes while other records
continue. Canonical changes, receipts, outcomes and the checkpoint commit together.
A worker whose token or database-clock lease expired cannot commit. Exact retries
reuse canonical event identities. Abort and processing serialize on the operation
row. GET outcomes uses a stable chunk/record offset and a maximum page size of 100.

Objects use source/tenant-separated content-addressed namespaces with SHA-256,
atomic rename and file/directory fsync. Reads verify byte count and checksum. Missing,
corrupt and temporarily unavailable bytes do not advance the durable checkpoint.
The filesystem volume is required durable state: back it up with canonical import
metadata. PostgreSQL remains canonical; object contents never write to OpenSearch.

Start the dedicated worker with `docker compose --profile ingestion up -d
 ingestion-worker`. The service uses application credentials only for authenticated
source-scoped writes; scheduling uses the restricted worker role. Its health probe
checks a fresh successful-loop heartbeat. Mount the same persistent `catalog-objects`
volume on API and worker. Source revocation pauses unfinished source-authorized
imports; operators must reauthorize pending work after credential rotation rather
than bypass authentication. Preserve operation records and bytes until completion
and the selected retention/backup policy permits removal.
