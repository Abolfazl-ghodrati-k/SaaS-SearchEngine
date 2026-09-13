# P0 exact-route verification — E05

Recorded 2026-09-12. Task 03a is complete for the observed QuickCommerce host/window. The user supplied the aggregation response in conversation as the result of the [prepared query](queries/verify_quickcommerce_exact_routes.http). No query changes were reported. This workspace did not execute Elasticsearch or independently inspect the cluster.

The [saved response](evidence/quickcommerce_exact_routes_response.json) is a normalized transcription of the supplied JSON: HTML space entities and Markdown-escaped underscores were decoded. It is not a raw network capture. The [provenance record](evidence/quickcommerce_exact_routes_provenance.json) contains file hashes, query association and reconciliation checks. Execution wall-clock time was not supplied; `took=1658` is the response's elapsed-millisecond field, not a timestamp.

## Result and reconciliation

The associated query selects `nginxlogs-production-*`, host `qcommercegw.tapsi.shop` and `[2026-08-31T00:00:00Z, 2026-09-07T00:00:00Z)`, using exact methods and bare paths or `path?` prefixes.

| Bucket | Observed requests | Difference from E04 |
|---|---:|---:|
| searchview_v1 | 0 | 0 |
| searchview_v2 | 0 | 0 |
| searchview_store | 0 | 0 |
| storeview_search_v1 | 0 | 0 |
| storeview_search_v2 | 0 | 0 |
| searchview_v3 | 490,548 | 0 |
| suggestion | 476,841 | 0 |
| suggestion_prefix_other, diagnostic only | 0 | No prefix-only matches observed |
| Seven-route total, excluding diagnostic | **967,389** | **0** |

The response has `timed_out=false`; 252 total and successful shards, 174 skipped, zero failed. Skipped shards are included in the reported total, not additional shards. E04 reported 260 total/successful and 182 skipped. Both report 78 non-skipped shards; the reason for the changed total is unknown. Matching counts do not prove an unchanged index set or complete retention.

All seven totals match E04. The diagnostic is zero, so this verification finds no extra suggestion-prefix traffic. This closes the exact-path and five-zero-route query/result gaps for the supplied response and associated query. Retain the existing minute export; another CSV is not required by this check. Totals-only reconciliation does not independently verify every minute's distribution or rule out changes that offset one another.

The current observed baseline is **967,389 requests/week**, **138,198.43 per calendar day**, **1.599519 RPS** at this ingress. E04's minute maximum of 285 and computed minute percentiles remain E04 evidence; E05 adds no minute/second distribution. E01's 967,407 remains historical path-only evidence, with the investigator's method-filter explanation for the -18 difference preserved.

## Decision and remaining boundary

Accept Task 03a as completed observed-log verification. Preserve `coverage=observed`: successful queries, equal totals and zero diagnostic counts do not certify log production, ingestion, sampling, deduplication or retention completeness. No exact execution timestamp is inferred from `took`.

The five zero routes remain source-confirmed compatibility paths; zero observed at one host/week does not establish global inactivity or remove store search from replacement scope. Direct GeneralData Web/Admin and Catalog Admin traffic, source attribution, runtime provider selection, cache suppression and actual Searchia attempts remain unmeasured. Keep those overlapping hops separate from BFF ingress.

E05 itself made no capacity change; subsequent R03 extends the minimum to ≥50 QPS individually per retained primary synchronous operation per API pod; measured horizontal scaling; 100/250/500/optional 1,000 qualification levels; campaign pre-scaling. The 2M/day claim remains unsupported, procurement remains undecided, and P1 has not started. Preserve both existing adapter boundaries and all required replacement flows.

Subsequent R03 direction defers [Task 04 logging discovery](README.md#task-04--logging-boundary-discovery-deferred). E05 remains sufficient observed-route evidence for the current architecture phase. E06 subsequently supplies [product-search design evidence](GENERALDATA_PRODUCT_CONTRACT.md); the next material task is [catalog identity/update semantics](CATALOG_UPDATE_CONTRACT.md).
