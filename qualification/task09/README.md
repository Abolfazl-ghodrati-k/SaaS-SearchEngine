# Task 09 executable qualification spike

Disposable P0 harness for the frozen Task 08 index contract. It is not production code and does not add a P1 service.

Pinned runtime: OpenSearch 3.8.0 Linux x64 tarball, security plugin disabled, one local node, 4 GiB heap. Runtime files live under `/home/ghodratiabolfazl/.cache/task09-runtime` in WSL and raw evidence under `results/<run-id>/`.

Run from PowerShell in this directory:

1. `wsl -d Ubuntu-24.04 -- bash scripts/start-opensearch.sh`
2. `node correctness.mjs`
3. `node generate-dataset.mjs --items 100000 --seed 20260912 --bulk 500`
4. `node api-server.mjs` in a separate terminal.
5. `node benchmark.mjs --duration 30 --warmup 10 --rates 50,100,250,500`
6. `node report.mjs`
7. `wsl -d Ubuntu-24.04 -- bash scripts/stop-opensearch.sh`

Environment overrides: `OPENSEARCH_URL` (default `http://127.0.0.1:9200`), `SEARCH_API_URL` (default `http://127.0.0.1:8090`), `TASK09_RUN_DIR`, `TASK09_INDEX`, `OS_HEAP` and `OS_RUNTIME_ROOT`. The harness uses Node built-ins only.

Correctness runs before dataset generation and writes one JSON result per test plus a summary. Any failed case exits nonzero. The same-offer negative case is a hard gate. Load generation is open-loop; scheduled requests that cannot start on time remain counted, as do timeouts and HTTP failures.

The 100k/seed defaults are a representative synthetic shape for this local spike, not proof of production catalog equivalence. Dataset metadata records distributions and hashes. A valid capacity claim must state the exact host, WSL, OpenSearch, shard, JVM, API and workload settings captured by the scripts.
