# Canonical catalog, references and asynchronous convergence

Task 18 adds explicit `brand`, `model`, `taxonomy`, `category`, `group`, `offer`
and `inventory` families alongside canonical items. `POST /v1/catalog/mutations`
accepts closed typed create/replace/patch/delete/recreate/visibility records;
`GET /v1/catalog/{entity_type}/{entity_id}` recovers source-owned canonical state.
Identity is tenant-wide. Ownership is fixed to the authenticated source. Recreate
changes incarnation and retains revision floors. Full replacement is explicit;
patches require an exact field mask and current CAS base.

Every accepted mutation commits canonical state, immutable normalized receipt and
a durable fan-out root together. Retry the exact event/body after an uncertain
response. A changed body requires a new event. Native source ordering is registered
before history exists and maintains separate metadata/lifecycle floors; equal
versions permit semantic noops, never conflicting state. CAS remains the default.
Operator source priority is an explicit integer registered before canonical history.
It is independent of arrival timing, worker order and physical document order.

References carry ID and incarnation. Acceptance checks current same-tenant,
same-source nondeleted parents under scope/tenant fences, consistent model/brand,
category taxonomy and bounded cycle-free ancestry. Offer item/seller/market and
inventory seller are fixed within an incarnation. Inventory has its own quantity,
unit, stock state and verification deadline; changing stock does not replace an item.

A category taxonomy change refuses `REFERENCE_TAXONOMY_CONFLICT` while a current
nontombstoned child still references that incarnation. Detach/move the child through
normal CAS first; the rejected parent mutation leaves its head and canonical body
unchanged. Reparenting also checks existing descendant depth before commit, with
at most 1,000 affected categories (including the moved category). Larger structural
changes receive `CATEGORY_REPARENT_SCOPE_LIMIT`; a resulting chain over 32 levels
receives `CATALOG_DEPTH_LIMIT`. These bounded canonical reads do not synchronously
rewrite dependents. Accepted changes still enqueue the normal durable fan-out.

Changing a model's brand similarly refuses `REFERENCE_INVALID` while a current
nontombstoned item explicitly binds that model to a different brand. Remove/change
the explicit association through normal CAS first. A model-only item does not
prevent the parent change. Rejected parent changes preserve the prior canonical
head/body and cannot create an inconsistent brand/model search representation.

Item metadata can contain description, identifiers, typed attributes, ranking
signals, created time and optional brand/model/group/category references. Attribute
kinds are categorical, numeric with exact unit/scale, boolean and text. Offers keep
minor-unit price/currency/scale separate from inventory and carry commercial
coverage, discount, delivery, payment and service-area fields.

Projection assembles a consistent dependency manifest, at most 32 category levels
and 64 offers per item. Offers are correlated by canonical identity and pinned
inventory. Changes use leased reverse-edge jobs, batches of 100 dependents and
durable cursors. Retries and lease takeover are fenced; process loss leaves committed
work resumable. Dependency/offer-set proofs immediately suppress stale public
results until the normal projection/index/visibility pipeline converges.

Catalog reads and receipts retain forced source RLS. Search uses bounded,
authenticated tenant-wide proof functions without granting source access to another
source's canonical rows. Workers receive only the permissions needed for scheduling,
materialization and delivery. They cannot mutate bulk objects or native floors.

`catalog-index-v1` preserves the original rich profile shape. Extended fields and
attributes compile to `catalog-index-v2`. Historical title and rich artifacts retain
their own mapping, analyzer and projection conversion. Generation-pinned grouping
recipes admit singleton, canonical group, or canonical group plus configured
categorical keys. Missing/inactive groups or missing/multivalued keys fall back to
a collision-free singleton; representatives follow the configured sort and final
item-ID tie-break. Facets count distinct eligible items before grouping.
