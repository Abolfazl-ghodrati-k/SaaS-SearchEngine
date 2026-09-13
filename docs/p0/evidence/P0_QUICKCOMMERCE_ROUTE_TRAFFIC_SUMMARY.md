# P0 QuickCommerce Searchia-backed ingress traffic

## Measurement boundary

- Ingress: `qcommercegw.tapsi.shop`
- Interval: `2026-08-31T00:00:00Z` inclusive → `2026-09-07T00:00:00Z` exclusive
- Bucket size: 1 aligned UTC minute
- Elasticsearch source: `nginxlogs-production-*`
- CSV coverage value: `observed`

## Route totals and maximum aligned minute

| Method | Route | 7-day total | Max aligned-minute requests | Max minute UTC |
|---|---|---:|---:|---|
| GET | `/View/SearchView` | 0 | 0 | N/A — no requests observed in interval |
| GET | `/View/v2/SearchView` | 0 | 0 | N/A — no requests observed in interval |
| GET | `/View/SearchView-Store` | 0 | 0 | N/A — no requests observed in interval |
| GET | `/View/StoreView-Search` | 0 | 0 | N/A — no requests observed in interval |
| POST | `/View/v2/StoreView-Search` | 0 | 0 | N/A — no requests observed in interval |
| POST | `/View/v3/SearchView` | 490,548 | 173 | 2026-09-01T09:41:00Z |
| GET | `/Product/Search/Suggestion` | 476,841 | 152 | 2026-09-05T15:01:00Z |

Combined total for the two active control routes: **967,389 requests / 7 days**.

The five additional QuickCommerce routes requested by Astra had a separately measured total of **0** over the same ingress and interval. Therefore their per-minute request counts are 0 for every minute in the supplied CSV.

## Validation

- Elasticsearch query execution: `timed_out=false`.
- Shards: 260 successful, 0 failed, 182 skipped, 260 total.
- `POST /View/v3/SearchView`: 10,080 consecutive one-minute buckets; no missing minute in the requested interval.
- `GET /Product/Search/Suggestion`: 10,080 consecutive one-minute buckets; no missing minute in the requested interval.
- Histogram totals equal their route aggregation totals.

The method-constrained control extraction is slightly stricter than the earlier path-only control measurement: `SearchView v3` is 5 lower and `Suggestion` is 13 lower. Use the method-constrained totals in this deliverable because Astra explicitly requested Method + Route.

## Coverage limitations

The requested seven-day interval was queryable and the Elasticsearch query completed without failed shards. `min_doc_count: 0` plus explicit bounds establishes continuous minute buckets for the two active controls.

However, this does **not** independently prove end-to-end completeness of NGINX log production, shipping, ingestion, or retention. For that reason the CSV records `coverage=observed`, rather than asserting `complete`.

The five zero-traffic routes are populated with zero for every minute because their separate route-total query returned zero over the entire same host/time boundary. No ingress count is converted into Searchia calls or multiplied by code-level fan-out.

## Extraction query used for the per-minute control series

```json
GET nginxlogs-production-*/_search
{
  "size": 0,
  "track_total_hits": false,
  "query": {
    "bool": {
      "filter": [
        {
          "range": {
            "@timestamp": {
              "gte": "2026-08-31T00:00:00Z",
              "lt": "2026-09-07T00:00:00Z"
            }
          }
        },
        {
          "term": {
            "host.keyword": "qcommercegw.tapsi.shop"
          }
        }
      ]
    }
  },
  "aggs": {
    "routes": {
      "filters": {
        "filters": {
          "searchview_v3": {
            "bool": {
              "filter": [
                {
                  "term": {
                    "request_method.keyword": "POST"
                  }
                },
                {
                  "bool": {
                    "should": [
                      {
                        "term": {
                          "request_uri.keyword": "/View/v3/SearchView"
                        }
                      },
                      {
                        "prefix": {
                          "request_uri.keyword": "/View/v3/SearchView?"
                        }
                      }
                    ],
                    "minimum_should_match": 1
                  }
                }
              ]
            }
          },
          "suggestion": {
            "bool": {
              "filter": [
                {
                  "term": {
                    "request_method.keyword": "GET"
                  }
                },
                {
                  "prefix": {
                    "request_uri.keyword": "/Product/Search/Suggestion"
                  }
                }
              ]
            }
          }
        }
      },
      "aggs": {
        "per_minute": {
          "date_histogram": {
            "field": "@timestamp",
            "fixed_interval": "1m",
            "min_doc_count": 0,
            "extended_bounds": {
              "min": "2026-08-31T00:00:00Z",
              "max": "2026-09-06T23:59:00Z"
            }
          }
        },
        "max_aligned_minute": {
          "max_bucket": {
            "buckets_path": "per_minute>_count"
          }
        }
      }
    }
  }
}
```

## CSV schema

```text
bucket_start_utc,ingress,http_method,route,requests,coverage
```

Rows: **70,560** = 10,080 minutes × 7 routes.