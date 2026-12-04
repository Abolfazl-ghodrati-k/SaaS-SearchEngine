# Paired replay capture format

This is a synthetic product-search rehearsal boundary. It is a local exchange
format for comparing adapter output; it is not the compiled GeneralData DTO or
proof of Searchia compatibility. The actual customer/source, compiled adapter,
allowed data source, retention and human-review owner remain unselected.

The workflow uses the existing Phase 2 `Dataset`, `Run`, rubric and blind review
commands. Keep each input and output version; output files use exclusive creation.
Inputs are capped at 32 MiB, at most 1,000 queries, 1,000 ranked items per query,
100 items per page, 100 pages, sixteen facets per page and 1,000 buckets per facet.
No command calls a search service, settles a wallet or records an exposure.
Gemini executes the commands and verification.

## Freeze the protocol before capture

```bash
PYTHONPATH=src python -m search_platform.pilot plan dataset.json \
  --eligibility-revision synthetic-published-stock-v1 \
  --freshness-context synthetic-snapshot-price-stock-v1 \
  --critical-slice persian --critical-slice mixed-script \
  --critical-slice typo --critical-slice tail --output replay-plan.json
```

Use only slices present in that dataset. Before either capture, review and freeze
the plan's per-query `sort`, `protected_identifiers`, `requested_facets` and any
expected dependency-failure cases. `expected_status` defaults to `ok`; an expected
`error` has an explicit `error_null_result` mapping. Freeze the plan file hash,
rubric, retrieval depth, page size/bound and uncertainty settings. A plan records
declarations rather than independently proving capture chronology or approval.

`noninferiority_margin` defaults to null. A supplied margin is a frozen input,
not evidence of owner approval. This tool never declares release readiness.
The primary metric is the existing NDCG@10 specification. Bootstrap seed,
resamples, confidence, critical slices and optional fixed dev/test masses are
bound to the plan. Family-clustered uncertainty is characterization; the report
retains its sampling and multiple-comparison limitations.

The dataset context fingerprint includes tenant/source, catalog revision,
evaluation time, catalog contents, query text and filters. The plan adds caller
sort/identifier/facet, eligibility, freshness and page inputs. Both captures must
match all of these declarations. Engine, index and adapter revisions remain
separate so distinct implementations can be compared on the same logical inputs.

## Capture the caller boundary

```bash
PYTHONPATH=src python -m search_platform.pilot template dataset.json replay-plan.json \
  --output incumbent-template.json
```

Templates have `not_run` status and cannot be scored or compared. Populate each
capture from actual adapter output on the frozen snapshot. Do not copy judgment
grades into retrieval output. Record native ranking metadata in `ranking` using
the Phase 2 `Run` contract and fill every query's `surfaces` entry, for example:

```json
{
  "query_id": "persian-red-pen",
  "status": "ok",
  "sort_applied": "relevance",
  "protected_identifiers_applied": [],
  "constraint_violations": [],
  "context_released": true,
  "null_result": false,
  "pages": [{
    "page_number": 1,
    "request_offset": 0,
    "item_ids": ["item-a", "item-b"],
    "hydrated_ids": ["item-a", "item-b"],
    "pinned_ids": [],
    "item_total": 2,
    "group_total": 2,
    "total_unit": "item",
    "facets": [],
    "has_next": false
  }]
}
```

Use actual IDs from the frozen catalog. Native `ranking.queries[].item_ids` must
equal the concatenated page order, with no duplicates. A successful empty result
has one empty page and explicit zero totals. A failed provider response has
`status: error`, no pages, a redacted `error_code`, and its observed `null_result`
mapping; native ranking uses `status: error`, no IDs and `exhausted: false`.
Keep transport errors distinct from successful empty output.

`hydrated_ids` records the surviving caller entities after hydration. It must
preserve the selected result order and contain no added IDs. Missing hydration is
reported explicitly; this format does not settle unverified legacy missing-entity
semantics. A changed hydration membership or pinned state for commonly returned
items is a parity observation requiring integration review. `context_released`
must reflect actual release/expiry evidence. Raw cursors, PITs, credentials and
personal identities have no field in this exchange.

## Rehearse a synthetic scripted provider

A script contains `schema_version: pilot.scripted-provider.v1`, adapter/engine/
configuration/index revision strings and a `surfaces` array in the above format.
The stub returns those predetermined surfaces without network access:

```bash
PYTHONPATH=src python -m search_platform.pilot scripted-capture dataset.json replay-plan.json \
  incumbent-script.json --run-id synthetic-incumbent-1 --output incumbent-capture.json
```

Repeat with a candidate script and a separate output. `scripted-capture` accepts
only a synthetic dataset and marks its output `capture_method: synthetic_stub`.
It exercises exchange and comparison behavior; it measures no incumbent engine,
search quality or latency. Real outputs use `capture_method: external_capture`
and need independently verified source/adapter evidence. Setting that label alone
does not prove an external capture occurred.

`qualification/p3/replay-synthetic-v1.json` and the accompanying
`replay-incumbent-stub-v1.json` / `replay-candidate-stub-v1.json` provide a small
Persian, mixed-script, typo and tail rehearsal. Their output lists are authored
fixtures, with no human relevance judgments. Freeze a plan for that dataset,
run each script through `scripted-capture`, then compare their separate capture
outputs. The pair demonstrates a ranking-order difference without a relevance
decision. Neither script is an incumbent measurement.

## Compare and obtain human judgments

```bash
PYTHONPATH=src python -m search_platform.pilot compare dataset.json replay-plan.json \
  incumbent-capture.json candidate-capture.json --output paired-report.json
PYTHONPATH=src python -m search_platform.pilot export-ranking dataset.json replay-plan.json \
  incumbent-capture.json --output incumbent-run.json
```

Export both native runs and reuse `search_platform.evaluation review-pack` with
both `--run` inputs, then `apply-review` for the existing blind assessor workflow.
Judgment changes can preserve the same retrieval context while the full dataset
fingerprint changes. Preserve the original plans, captures and submissions.

The paired report distinguishes ordered ranking differences from severe surface
defects: status/empty mapping, totals and count units, facet values/counts,
explicit sort ordering, dropped protected identifiers, invalid hydration order,
pinned changes, pagination inconsistencies and unreleased contexts. Capture
declarations about eligibility and hard constraints need independent verification.
Relevance remains open with unreviewed outcomes or draft labels. Approved catalog
comparison requires explicit human outcome and judgment provenance. Synthetic
characterization cannot establish representative customer relevance or a rollout
decision; `release_ready` is always false.
