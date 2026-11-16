# Customer search workflows — developer verification

2026-11-15. Implementation and developer checks are complete for the current
working trees. Independent Antigravity acceptance is pending.

Delivered: durable customer configuration rollout/status/active metadata,
source-owned catalog browsing, structured product attributes/references and
catalog entity management, custom attribute definitions and category facet
settings, contextual search/facets/filters/sorting/pagination/release, generated
customer API operations and restrictive proxy routing. Shared category attributes
receive distinct facet IDs. Customer sessions receive independent query caches.

Backend schema: 0092. Image: search-platform-customer-workflows:20261115,
sha256:6da4f333555b0c8b5742bcd995a6395a15a53dd9cb1e8a847014ffdf247184a6.
All 177 backend Python source files matched the running image byte-for-byte.
Input hashes are in customer-search-workflows-evidence-20261115/source-manifest.json.

Verification:
- 51 focused backend tests passed, including the empty-index validation regression.
- Strict MyPy passed on 177 files; Ruff and diff whitespace checks passed.
- API-only live verification passed onboarding/mock funding, exact rollout retry,
  conflict rejection, empty-index activation, tenant isolation, random attribute
  filtering, differently named facet IDs, facet-more through terminal completion,
  hit pagination/release and a second deployment while the first remained serving.
- An owned coordinator restart resumed the same persisted deployment successfully.
- Invalid facet policy left latest deployment unchanged; integration keys could
  neither inspect customer configuration nor deploy; oversized bodies rejected;
  collection continuation produced the next distinct product.
- All 57 customer-panel tests passed; formatting, 100-line/one-component
  architecture, TypeScript, ESLint and production build passed.
- Browser login and paid contextual search worked in the live customer panel.
  Selecting the returned 128gb storage facet reduced three products to p1 alone.

The normal migrations provisioned only a NEW isolated local developer database.
No manual business-data SQL writes or direct OpenSearch seeding were used by the
functional verification scripts. The earlier retained QA/pilot/benchmark databases
were not migrated or reset. Data and services remain running for independent QA
and owner inspection. This developer run is a small functional verification, not
acceptance of the independent 604-product dataset or performance qualification.

Live panel: http://127.0.0.1:3001
Live API/OpenAPI: http://127.0.0.1:8003/docs
Private environment and test credentials:
/home/babi/.local/share/jooya/customer-workflows-20261115/
Normal panel restart: python3 <private-directory>/start-panel.py --restart
Normal service restart: docker compose -p jooya-customer-workflows -f
<private-directory>/compose.yaml up -d api projection indexing automatic postgres opensearch
Never use down -v or delete retained datasets during independent QA.
