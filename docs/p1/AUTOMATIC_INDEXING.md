# Automatic catalog indexing

The `automatic-indexer` service starts the first search index after committed item
data appears. It is included in base Compose. Customers do not need to call the
generation construction, rebuild, validation and activation endpoints for initial
setup. Deploy this role alongside the existing projection and indexing workers.
It uses application credentials for authenticated lifecycle requests and the
worker database role for tenant discovery and coordination, as the ingestion
worker does. It does not use database administrator credentials.

If the tenant has one saved lexical registry, setup freezes its current revision.
If none exists, it publishes the versioned `platform-default-v1` configuration:
title search, item-ID filtering and sorting, cursor pagination with a default size
of 20 and a maximum of 100. A default empty contextual facet policy permits basic
v2 search without assuming catalog categories or attribute values. More than one
registry requires operator selection through the existing explicit lifecycle;
automation stops with `AUTOMATIC_SETUP_CONFIG_AMBIGUOUS` instead of selecting an
arbitrary configuration. Saving a later configuration remains separate from
activating it; use the existing managed replacement workflow for that change.

Bootstrap waits for committed bulk work and snapshot apply to finish before
discovery. Completed bulk imports can contain rejected records: inspect their
outcomes. Valid accepted records can be indexed; rejection is never converted
into successful import. Individual mutations and connectors need no separate
completion callback: the persisted canonical catalog is the discovery signal.

Existing active indexes receive item additions, replacements, patches, publication
changes and deletions through the ordinary durable projection, index and visibility
workers. These changes do not rebuild the entire index. Search freshness is
asynchronous. Accepted data, an active index and visibility of a particular change
are distinct facts. Unpublished products remain hidden; import does not change
publication rules. Existing search journeys retain their normal pinned view.

## Progress and recovery

`GET /v1/catalog/search-status` requires the tenant's source bearer credential and
returns `empty`, `indexing`, `ready` or `needs_attention`, the serving generation,
the setup stage and a bounded error code. `ready` means a serving generation
exists; use mutation receipts for per-change visibility. The response also states
whether the deployment has enabled indexed serving. Enabling v2 serving remains
a deployment setting (`SEARCH_INDEXED_ENABLED=true`), independent of index setup.

Setup identities and phases are stored in schema 0087. The coordinator advances
the existing idempotent lifecycle requests; existing workers perform engine I/O.
Concurrent schedulers share a fenced lease. Restart or a lost response replays the
same immutable request, without creating another generation. Each stage checks
the lifecycle owner's current registration and authority. Source revocation pauses
progress; credential rotation uses the current registered version without storing
bearer tokens. Authority changes, conflicting external activation or terminal
validation errors stop safely for operator review. Transient failures retry with
bounded exponential backoff. Ordinary writes between validation and activation
trigger fresh catch-up/validation attempts, capped at 20 rounds to avoid an
unbounded rebuild campaign on a constantly changing catalog.

The initial setup does not take over an already manually building generation or
replace an existing active one. Operators retain the existing generation recovery,
activation and retirement APIs. Failed setup retains its evidence and index for
diagnosis; it does not delete data or publish an unfinished index.

Migration downgrade refuses to discard nonempty setup history. Stop the coordinator
to roll back automation while retaining canonical mutations and lifecycle evidence.
Normal index-update workers must remain running to maintain existing serving indexes.
