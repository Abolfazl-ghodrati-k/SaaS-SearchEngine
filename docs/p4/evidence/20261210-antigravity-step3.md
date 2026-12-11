# P4 Step 3 (`VECTOR_RETRIEVAL.md`) — Independent Antigravity QA & Deployment-Version Verification

**Date:** 2026-12-10  
**Target Spec:** [`docs/p4/VECTOR_RETRIEVAL.md`](/home/babi/Documents/Codes/jooya/SaasSearchEngine/docs/p4/VECTOR_RETRIEVAL.md) (`schema 0106`, extending Steps 1–2 on `main` @ `e175b22c069a271fe5cc9c7fe1f97ff53512c2a1` + uncommitted P4 Step 1–3 working tree)  
**Overall QA Verdict:** **PASS WITH ONE STEP 2 TEST DEFECT (`test_hybrid_jobs.py`)**  
- **Step 3 real-engine (`OpenSearch 3.8.0` + `PostgreSQL 17.9`):** **PASS** (`42/42` in `tests/test_hybrid_vectors.py`, `0` skips; live Step 1->2->3->ANN E2E + migration `0106` checks passed).  
- **Step 2 worker CLI subprocess test on password-authenticated `PostgreSQL 17.9`:** **FAIL (`1/32`)** — `tests/test_hybrid_jobs.py::test_separate_cli_process_recovers_binding_and_completion` fails with `FATAL: password authentication failed for user "search_worker"` (see Section 4).  
- **Live serving status:** **Remains disabled & unauthorized** until Step 4 query encoding, RRF/hybrid serving proofs, capacity qualification, and `test_hybrid_jobs.py` fix are completed.

---

## 1. Deployment-Version Environment & Isolation

Executed in a disposable loopback Compose lane (`p4-step3-qa`) using the exact pinned images in [`compose.yaml`](/home/babi/Documents/Codes/jooya/SaasSearchEngine/compose.yaml):
- **PostgreSQL:** `postgres:17.9-bookworm` (`PostgreSQL 17.9 (Debian 17.9-1.pgdg12+1)`, `scram-sha-256` password auth enforced on `127.0.0.1:25449`)
- **OpenSearch:** `opensearchproject/opensearch:3.8.0` (`OpenSearch 3.8.0`, Lucene `10.5.0`, `-Xms1g -Xmx1g` on `127.0.0.1:29219`)
- **Encoder (for E2E qualification only):** Isolated local loopback `/v1/embeddings` server backed by cached CPU `intfloat/multilingual-e5-small` (`rev 614241f622f53c4eeff9890bdc4f31cfecc418b3`, `384d`) on `127.0.0.1:28099`
- **Cleanup verified:** Containers and volumes removed (`down -v --remove-orphans`), `docker-desktop` stopped (`inactive`), ports `25449`/`29219`/`28099` closed, `0` test indexes/DBs/tenants leaked, and zero modifications made to `SaasSearchEngine` source.

---

## 2. Static & Compose Gates

| Check | Command | Outcome | Observed Result |
|---|---|---|---|
| Diff whitespace | `git diff --check` | **PASS** | Clean (`exit 0`) |
| Format check | `.venv/bin/ruff format --check src tests migrations` | **PASS** | `582 files already formatted` |
| Lint check | `.venv/bin/ruff check src tests migrations` | **PASS** | `All checks passed!` |
| Strict type check | `.venv/bin/mypy` | **PASS** | `Success: no issues found in 246 source files` |
| Compose defaults | `docker compose --env-file .env.example -f compose.yaml config --quiet` | **PASS** | Valid (`exit 0`) |
| Hybrid overlay | `docker compose --env-file .env.example -f compose.yaml -f compose.hybrid.yaml --profile hybrid config --quiet` | **PASS** | Valid (`exit 0`) |

---

## 3. Pytest Verification on `PostgreSQL 17.9` + `OpenSearch 3.8.0`

| Run | Target & Scope | Result | Notes |
|---|---|---|---|
| **Exact `VECTOR_RETRIEVAL.md` real-engine command** | `tests/test_hybrid_vectors.py` (`HYBRID_TEST_ADMIN_URL` PG 17.9 + `HYBRID_TEST_OPENSEARCH_URL` OS 3.8.0) | **42 passed in 10.59s** (`0` failed, **`0` skipped**) | Real `test_optional_real_engine_filtered_ann_same_offer_and_vector_clearance` passed against OpenSearch `3.8.0`. |
| **Step 1 + Step 2 + Step 3 combined** | `test_hybrid_foundation.py` + `test_hybrid_jobs.py` + `test_hybrid_vectors.py` | **133 passed, 1 failed** (`21.78s`) | `foundation` `60/60`, `vectors` `42/42`, `jobs` `31/32` (`test_separate_cli_process_recovers_binding_and_completion` failed). |
| **Step 2 standalone (`PostgreSQL 17.9`)** | `tests/test_hybrid_jobs.py` (`HYBRID_TEST_ADMIN_URL`) | **31 passed, 1 failed** (`11.20s`) | Reproduced isolated PG 17.9 `search_worker` auth failure (Finding 4.1). |
| **13-module real-dependency suite (`PG 17.9` + `OS 3.8.0`)** | `test_hybrid_foundation`, `test_hybrid_vectors`, `test_persian_normalization`, `test_protected_identifier*`, `test_relevance_*`, `test_routing_settings`, `test_text_matching*` with `TEST_ADMIN_URL`, `OPENSEARCH_URL`, `PERSIAN_NORMALIZATION_OPENSEARCH_URL`, `HYBRID_TEST_*` | **473 passed, 1 skipped, 1 session-teardown error** (`255.41s`) | All `33` previously skipped PG/OpenSearch cases ran and passed natively on PG `17.9` + OS `3.8.0`. Remaining skip (`test_text_matching_journeys.py:370`) requires optional `ACCOUNT_TEST_APP_URL`. Session teardown hit `tests/conftest.py:114` (`Surviving fixture children` checks host `/proc` PIDs outside container PID-1 assumption); zero DBs/tenants/indexes leaked (`_cat/indices` and SQL checks confirmed clean). |

---

## 4. Defect & Subtlety Findings

### 4.1 Test Defect Confirmed on `postgres:17.9-bookworm`: `tests/test_hybrid_jobs.py::test_separate_cli_process_recovers_binding_and_completion`
- **Location:** [`tests/test_hybrid_jobs.py`](/home/babi/Documents/Codes/jooya/SaasSearchEngine/tests/test_hybrid_jobs.py#L111-L115) and [`lines 665-671`](file:///home/babi/Documents/Codes/jooya/SaasSearchEngine/tests/test_hybrid_jobs.py#L665-L671).
- **Observed Error:** `sqlalchemy.exc.OperationalError: FATAL: password authentication failed for user "search_worker"`.
- **Root Cause:** The `pg` fixture runs `command.upgrade(config, "head")` with `WORKER_DB_PASSWORD="hybrid-jobs-synthetic-worker-password"` (creating the cluster-wide `search_worker` role with that password if absent, or keeping an existing cluster password via `IF NOT EXISTS` in `0003_projection.py`). The subprocess test then sets `"DATABASE_URL": env["admin"].url.set(username="search_worker").render_as_string(hide_password=False)`, which keeps `search_admin`'s password instead of `WORKER_DB_PASSWORD`. It also passes `AUTH_SIGNING_KEY` only if already present in outer `os.environ`. This passes on local Postgres instances configured with `trust` auth on `127.0.0.1`, but fails on deployment `postgres:17.9-bookworm` containers enforcing `scram-sha-256`.

### 4.2 Configuration Requirement Note: `SEARCH_HYBRID_EMBEDDING_URL` on `vector_worker`
- Verified as documented in `VECTOR_RETRIEVAL.md`: `vector_worker` calls `Settings()` (`HybridSettings`), which requires `SEARCH_HYBRID_EMBEDDING_URL` whenever `SEARCH_HYBRID_ENABLED=true`, even though `SEARCH_HYBRID_WORKER_ENABLED=false` and `vector_worker` performs zero encoder HTTP requests (`compose.hybrid.yaml` preserves this env var on `hybrid-vector-worker`).

---

## 5. Migration, Security & End-to-End Live ANN Verification (`PG 17.9` + `OS 3.8.0`)

### 5.1 Migration Lifecycle & Least-Privilege / RLS (`PostgreSQL 17.9`, scratch DB `p4_mig_qa`)
- Verified `0104 -> 0105 -> 0106 -> 0105 (empty) -> 0104 (empty) -> 0106 (head)` upgrade/downgrade round-trips exited `0`.
- Verified populated `0106 -> 0105` downgrade raises `DBAPIError` (`Preserve vector resource ownership and progress before downgrade`).
- Verified `relrowsecurity = true` and `relforcerowsecurity = true` on all 5 hybrid tables (`hybrid_generation`, `hybrid_embedding_cache`, `hybrid_embedding_work`, `hybrid_vector_index`, `hybrid_vector_progress`).
- Verified `search_app` holds **zero privileges** on `hybrid_vector_index` and `hybrid_vector_progress`; `search_worker` holds only `SELECT, INSERT` plus `UPDATE(physical_uuid)` on `hybrid_vector_index` and `UPDATE(document_version, document_sha256, state, error_code, recorded_at)` on `hybrid_vector_progress`.

### 5.2 Live Step 1 -> Step 2 -> Step 3 -> Filtered ANN Workflow (`e2e_step3_live.py`)
Exercised real CLI subprocesses (`search_platform.hybrid.{jobs,worker,vector_worker}`) using `search_worker` credentials against `PostgreSQL 17.9`, real `OpenSearch 3.8.0`, and real 384d `intfloat/multilingual-e5-small` embeddings:
1. `jobs bind` initialized binding paused; `vector_worker --once` while paused allocated no index (`vector_resources: []`).
2. `jobs resume` enabled generation; `vector_worker --once` (before embeddings finished) created OpenSearch index `sp-hybrid-v1-3d021469baf14f819851d66ed2673c6c-d7d4b4b0dd350ffdf35d1731` (UUID `V5Nd-5MDTsiW1ECFzdWMjw`), pinned `physical_uuid`, verified mapping (`type="knn_vector"`, `dimension=384`, `method={"engine":"lucene","name":"hnsw","space_type":"cosinesimil","parameters":{"m":16,"ef_construction":128}}`, `_source.excludes=["hybrid_vector"]`), and wrote placeholder docs (`_version=2`, no `hybrid_input_sha256`).
3. Four `worker --once` calls embedded 3 active Persian items via live `POST /v1/embeddings` and marked 1 tombstoned item skipped (`jobs status`: `states={"completed": 3, "skipped": 1}`).
4. Next `vector_worker --once` promoted active docs to `_version=3` (`hybrid_input_sha256` present, `hybrid_vector` still excluded from `_source`).
5. Filtered `ann.candidates` on OpenSearch `3.8.0` (`price <= 100`, `stock = in_stock`, `currency = IRR`, frozen `now`):
   - Nested same-offer filter excluded cross-offer trap `p-perfume-cross-offer` (`cheap out_of_stock` + `stocked 150 > 100`) and tombstone `p-tombstone`.
   - Query `"عطر جیبی مردانه"` ranked `p-perfume-eligible` #1 (`0.934806`) above `p-shoe` (`0.924444`); query `"ادکلن مردانه"` returned `{p-shoe: 0.926994, p-perfume-eligible: 0.914013}` (consistent with `e5-small`'s baseline behavior on `p4q-01`).
   - Request with `protected_identifiers=[{"field": "sku", "value": "DKP-1"}]` bypassed ANN (`()`).
6. Tombstoning `p-perfume-eligible` (`projection_revision=2`) + `vector_worker --once` wrote `_version=4` (`searchable=false`, cleared `hybrid_input_sha256` and vector), and subsequent `ann.candidates` returned `["p-shoe"]` only.
7. `jobs pause` incremented `control_epoch` to `3` and disabled further resource work.

---

## 6. Pending Before Live Hybrid Serving
1. Fix `tests/test_hybrid_jobs.py::test_separate_cli_process_recovers_binding_and_completion` (`password=WORKER_DB_PASSWORD` on the `search_worker` test URL + explicit `AUTH_SIGNING_KEY`).
2. Implement Step 4+: query-time embedding inference, hybrid lexical/ANN execution and RRF fusion within shared deadlines, lexical/exact-identifier protection, freshness/coverage auditing, capacity/load qualification on OpenSearch `3.8.0`, and paid/cursor regression checks.
