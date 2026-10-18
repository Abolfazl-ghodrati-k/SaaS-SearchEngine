# Background reconciliation and repair ownership

Forward reconciliation retains `reconciliation/store.py` durable checkpoints,
leases and repair history. It now independently assembles current catalog
references/offers/inventory when checking materialization content. A missing
fanout can therefore be detected even when the product head revision has not
changed. Repairs reopen the existing SQL projection/index intent; migration0072
reopens its same Kafka transport identity atomically. Requests never perform this
canonical reconstruction.

Reverse reconciliation (`reconciliation/reverse.py`, migration0075) scans one
owned concrete generation in pages of at most100 documents, with a60-second
engine scroll,30-second SQL claim and durable checkpoints. An expired scan lease
restarts from the beginning because advancing an engine cursor and committing a
SQL checkpoint cannot be atomic. Restart repeats idempotent findings/repair
requests, rather than skipping documents after a crash. Missing/partial shard
responses cannot advance progress. Each tenant receives one bounded reverse page
per existing reconciler turn. Epoch changes restart discovery and preserve old
findings.

Known stale canonical identities enqueue existing source-scoped reconciliation.
Orphan/foreign/malformed/future-version documents create durable
`generation_repair_request` rows. Foreign document identity is retained as a hash;
foreign product bodies and foreign tenant/source identifiers are not copied into
operator findings. These rows explicitly mean **replacement_required**, not
self-healing complete. Equal-version content cannot safely be overwritten with a
new invented canonical version. The reverse scanner never writes/deletes arbitrary
OpenSearch documents.

For replacement-required findings, use the existing authenticated managed
registry/planning/construction/rebuild/catch-up/validation/activation workflow,
then run an independent complete reverse/forward convergence check against the
replacement. Preserve old generation provenance and retire/clean it through the
existing lifecycle. `qualification/pilot/journey.py:generation` is the retained
synthetic workflow reference. Automatic handoff/confirmation of replacement
requests is still an open T10 subtask; no second activation/publication system has
been introduced.

```bash
python -m search_platform.reconciliation.reverse scan --tenant TENANT --pages 100
python -m search_platform.reconciliation.reverse status --tenant TENANT
```

The CLI page count is bounded1–1000 and reveals neither scroll IDs nor lease
secrets. Full observed cycle completion and zero current drift must be recorded
before claiming coverage. A canonical-forward count alone cannot prove absence
of extra engine documents.
