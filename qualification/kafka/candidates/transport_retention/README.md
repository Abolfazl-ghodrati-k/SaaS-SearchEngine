# Transport retention source0081

The reviewed migration and17 tests have been promoted unchanged into the
application migration/test chain after146 broad checks passed (3 optional broker
skips), then21 real-broker follow-up checks passed with0 skips. Exact artifacts:
`docs/architecture/kafka-search-migration/evidence/T03/retention5/` and `retention7/`.
This directory preserves the qualified candidate provenance; future fixes belong
in the application files and need a new qualification freeze.

Image0081 also passes55 cases (3 broker opt-ins covered separately) under
`evidence/T03/image81/`. The retained
pilot remains at0080 and requires explicit approval before its schema upgrade.
Automatic maintenance scheduling, measured cleanup capacity, unresolved backlog
disk sizing and noisy-tenant fairness remain open T11-B work.

`python -m qualification.kafka.qualify_retention --label NEW_NUMBER --broad` freezes
these files and the current database readiness source, creates a disposable
database, upgrades it, runs checks and drops that database. Add `--real-broker`
for the isolated fixture broker. Its private network has no host-port binding.
Evidence labels are append-only; retained data is never migrated by this helper.

Earlier failed candidates, fixture corrections and source hashes remain preserved.
The qualified source includes explicit fixture refresh, fixed UTC replay timing,
proof-preserving downgrade guards and bounded selection that prevents old
unproved visibility obligations from starving unrelated completed history.
