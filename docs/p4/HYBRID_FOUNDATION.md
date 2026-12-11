# P4 Step 1: embedding evaluation foundation

Implemented: 2026-12-10. This starts the roadmap's CPU semantic retrieval and
text hybrid phase with replaceable embedding capture and an exact-cosine reference
benchmark. Public search continues to use its existing lexical implementation.
Live ANN retrieval, asynchronous catalog backfill and lexical/vector fusion are
subsequent steps.

[Step 2: asynchronous product embeddings](ASYNCHRONOUS_EMBEDDINGS.md) now adds
generation-bound backfill, durable leases/cache and an independent default-off
worker switch. The Step 1 capture and benchmark commands below retain their scope.

## Enable and disable

`SEARCH_HYBRID_ENABLED=false` is the default in application settings, Compose and
`.env.example`. Disabled capture returns `HYBRID_DISABLED` before creating an HTTP
client. Set it to `true` and configure a trusted self-hosted encoder URL to run
the capture command. Return it to `false` to disable new captures. Settings are
read at process startup; disabling does not cancel an already-running capture.

| Environment setting | Default | Bounds / meaning |
|---|---|---|
| `SEARCH_HYBRID_ENABLED` | `false` | Enables the Step 1 capture workflow; does not switch public search |
| `SEARCH_HYBRID_EMBEDDING_URL` | absent | Trusted HTTP(S) URL ending in `/v1/embeddings`; required when enabled |
| `SEARCH_HYBRID_EMBEDDING_TIMEOUT_SECONDS` | `5` | Greater than 0, at most 30; HTTP operation timeout |
| `SEARCH_HYBRID_EMBEDDING_BATCH_SIZE` | `16` | 1–64 texts per sequential request |
| `SEARCH_HYBRID_EMBEDDING_RESPONSE_BYTES` | `4194304` | 1024–8388608 decoded response bytes per batch |

The timeout applies to HTTP operations, not the whole capture or an absolute
serving deadline. The synchronous client belongs in the offline CLI, outside API
event loops. No new service, model download or heavyweight Python dependency is
started automatically. Redirects, proxy environment settings, retries and
compressed responses are disabled. The endpoint must be reachable directly on a
trusted network; this initial adapter has no bearer credential configuration.

Reading an existing capture and benchmarking it offline does not require the
enable flag, an encoder, database credentials or running application services.
The flag is deployment configuration rather than a customer-controlled request
parameter. Later live retrieval must honor the same disable control while
preserving lexical search and existing paid/cursor behavior.

## Model identity and text inputs

Each capture includes an immutable manifest. Its canonical SHA-256 fingerprint
identifies an embedding space and covers the model ID, deployed artifact digest,
dimensions, pooling, token limit, query/passage prefixes, L2 normalization and
content recipe version. Query and product vectors are captured through the same
manifest. FP32 and INT8 packages require different artifact digests.

Create a manifest JSON file with this shape, replacing the artifact placeholder
with the SHA-256 of the exact deployed package (weights, tokenizer and export):

```json
{
  "schema_version": "1.0",
  "model_id": "intfloat/multilingual-e5-small",
  "artifact_sha256": "sha256:REPLACE_WITH_64_LOWERCASE_HEX_CHARACTERS",
  "dimensions": 384,
  "pooling": "mean",
  "max_tokens": 512,
  "query_prefix": "query: ",
  "passage_prefix": "passage: ",
  "normalization": "l2",
  "recipe_version": "catalog-text-1"
}
```

The placeholder intentionally fails validation. The service must deploy that exact
package under a stable model ID, with the declared pooling, tokenization limit
and right truncation. The client verifies the response's model ID and dimensions
and normalizes nonzero finite vectors. An OpenAI-compatible response cannot prove
the service's actual weights, CPU placement or tokenizer settings: these remain
operator deployment declarations to qualify separately. Do not silently repoint
a model ID during capture.

The initial candidate follows the [E5 model card](https://huggingface.co/intfloat/multilingual-e5-small).
The adapter uses the float-vector `/v1/embeddings` wire contract documented in the
[self-hosted TEI API](https://huggingface.github.io/text-embeddings-inference/).
Alternative compatible self-hosted encoders use the same capture workflow and
their own manifests; no model is approved by this implementation alone.

Recipe `catalog-text-1` uses NFC/trimmed title followed, in priority order, by
explicit `brand`, `model`, `sku`, `category`, `color`, `size`, `material` and
`capacity_gb` attributes from the evaluation catalog. It keeps at most 4096
characters before the model prefix. It preserves mixed scripts and identifiers;
price, stock and behavioral attributes do not enter embedding text. The encoder's
token limit is a separate deployment responsibility. This starter recipe needs
real-catalog evaluation before use for asynchronous production backfill.

Input fingerprints bind the exact prefixed text, role, embedding space, tenant
and source. A capture also pins the existing evaluation retrieval-context digest.
Benchmarking rejects changed query/catalog context, foreign tenant/source,
changed manifests, missing vectors and mismatched input fingerprints. Complete
capture failures remain explicit; they never become successful empty results.

## Capture and compare

Use the existing synthetic collection to check the workflow, then repeat against
an approved catalog and human-reviewed queries. Output files must be new.
Captures contain derived vectors and fingerprints; keep real-query captures
private with the corresponding evaluation inputs.

```bash
SEARCH_HYBRID_ENABLED=true \
SEARCH_HYBRID_EMBEDDING_URL=http://localhost:8080/v1/embeddings \
PYTHONPATH=src .venv/bin/python -m search_platform.hybrid capture \
  qualification/relevance/datasets/persian-commerce-v1.json \
  --manifest /private/e5-small-manifest.json --output /private/e5-capture.json

PYTHONPATH=src .venv/bin/python -m search_platform.hybrid benchmark \
  qualification/relevance/datasets/persian-commerce-v1.json /private/e5-capture.json \
  --run-id e5-fp32-reference --output /private/e5-run.json

PYTHONPATH=src .venv/bin/python -m search_platform.evaluation evaluate \
  /private/reviewed-dataset.json /private/e5-run.json \
  --baseline /private/lexical-run.json --output /private/e5-comparison.json
```

The last command requires reviewed labels and lexical capture of the same frozen
retrieval context. The supplied synthetic collection still has draft judgments;
follow the existing [review workflow](../p2/RELEVANCE_EVALUATION.md) first. Do not
copy judgments into encoder output. Repeat capture with each candidate artifact,
including any quantized export, and compare the resulting runs with the same
lexical baseline.

The benchmark computes exact cosine on at most 10000 products and 1000 queries,
returns up to 200 products and breaks similarity ties by item ID. It creates a
standard evaluation `Run`, including exhaustion status and the manifest identity.
Batch elapsed times are recorded in captures; they include HTTP and decoding
overhead, not isolated model inference time, CPU utilization or peak memory.

Filtering happens before selecting neighbors. Supported filters are literal
equality on the content attributes above plus `in_stock`, and strict
`price_lt_irr` against a finite nonnegative `price_irr` attribute. Missing values
cannot match; unsupported filters and invalid prices fail explicitly. This flat,
frozen evaluation catalog does not reproduce live same-offer eligibility,
freshness, grouping, authorization or protected-identifier query planning.

## Verification and next boundary

Focused checks cover default-off behavior and environment toggling, configuration
bounds, HTTP failures and redaction, invalid/different model outputs, dimensions
and normalization, scoped fingerprints, deterministic filtered ranking, the
existing scorer, starter-collection compatibility and exclusive output files.
No live model or CPU/relevance benefit is claimed by mocked contract checks.

Verification on 2026-12-10: the combined foundation, relevance evaluation,
routing-settings, text-matching, protected-identifier and Persian-normalization
selection passed **255 tests**, including **60 new foundation cases**; **33
dependency-backed cases were skipped** by their existing guards. The new cases
include a subprocess CLI journey through a real loopback HTTP server with a
synthetic encoder, followed by benchmarking after the server stops. Strict MyPy
passed all 237 source files. Changed-file Ruff lint/format, `git diff --check`
and `docker compose --env-file .env.example config --quiet` passed. No database
migration, live model benchmark, full dependency suite or deployment was run.

Next: qualify a pinned self-hosted CPU model with reviewed Persian queries and
resource measurements, then implement generation-bound asynchronous embeddings
and filtered OpenSearch ANN. Live hybrid serving also needs bounded parallel
lexical/vector retrieval, RRF, deadline fallback, exact-intent protection and
paid/cursor regression evidence. Keep the feature disabled until that path is
implemented and qualified.
