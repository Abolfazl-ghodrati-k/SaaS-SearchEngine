# T09-C: deferred work across a generation switch

Source review during suite3 found a Kafka integration gap that must be resolved
before application workers or generation-switch fault qualification begin.
`indexing/store.py:claim` admits retained generations only while an exact rollback
job is pending. Activation moves the former active generation to retained without
cancelling its unfinished index rows. `events/worker.py:process_event` currently
keeps seeking an unclaimable pending event. Processing attempts never increase,
so retry exhaustion cannot move that partition forward.

The original lifecycle intentionally retains those pending rows for rollback.
Marking them cancelled/superseded would break rollback: its scan inserts with
ON CONFLICT DO NOTHING and relies on existing pending work remaining executable.
Kafka mode also disables the ordinary lifecycle index-claim loop, so simply
acknowledging the event without a durable wakeup would strand rollback work.

The proposed correction preserves original index rows and uses explicit durable
transport outcomes: completed versus deferred for a dormant generation. Under
the existing tenant/generation and exact-work fences, a consumer can persist the
deferred outcome for an unleased retained-generation intent and then advance
the broker offset. This does not assert an engine acknowledgement. A bounded
publisher pass must reset/re-publish the same retained event identity when the
exact retained target becomes rollback-eligible (or active/building again), before
normal delivery claims. Dedicated metadata must survive a concurrent producer SQL
acknowledgement; last_error alone is insufficient because delivery_result clears
it. No ordinary catalog mutation or artificial projection revision is needed.

Required tests before completion:

- Queue an old-generation index event, switch generations, deliver it late: no
  retained-index write, persisted deferred evidence, broker progress continues.
- Persist an exact supported rollback request: bounded publisher wakeup replays
  the same event; original source row remains pending until fenced processing.
- Crash between deferral/offset commit and between wakeup/broker acknowledgement:
  replay is safe; no lost work or fabricated index progress.
- Concurrent switch/rollback/lease races and foreign tenant/generation IDs fail
  closed. Active leases cannot be stolen.
- Health exposes deferred work separately and does not call it engine-completed.

Current state: source audit only; no correction applied to the frozen0079 image.
Suite3 and its guarded schema/bootstrap workflow deliberately leave application
writers off. The retained read-only audit can continue independently.

A reviewable pending patch is retained at
`evidence/T09/deferred-generation.patch`; it is **not applied** to the current
source or image. Its isolated shadow source passes strict mypy141 files, Python
syntax checks and patch applicability checks. It includes migration0080, explicit
legacy/pending/completed/deferred/dead-letter metadata, bounded wakeup, producer
ack/lease race handling, health separation, and three managed rollback/lease
integration tests. Runtime migration and those tests have not executed. Apply and
qualify it only after the frozen0079 suite/bootstrap completes; keep writers off
until this gate passes.

The prepared patch also makes unfinished historical/unlinked timing explicitly
unknown and degraded immediately (T05-B). Original catalog_fanout has no creation
timestamp or root receipt link, so an imported capture-time age cannot establish
healthy freshness. No original mutation time is invented. This fourth integration
scenario is prepared but not run. The explicit unknown count and oldest-age
scope accompany the existing measured-age field.
