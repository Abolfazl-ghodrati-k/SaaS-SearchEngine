"""P4-01 settings, real HTTP contract boundary and scoped offline capture journeys."""

import copy
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from search_platform.configuration.hybrid import HybridSettings
from search_platform.configuration.settings import Settings
from search_platform.evaluation.cli import read
from search_platform.evaluation.contracts import Dataset, Run, validate_run
from search_platform.evaluation.metrics import evaluate
from search_platform.hybrid.__main__ import main
from search_platform.hybrid.contracts import EmbeddingCapture, EmbeddingManifest
from search_platform.hybrid.encoder import EmbeddingFailure, HTTPEncoder
from search_platform.hybrid.inputs import passage, prepare
from search_platform.hybrid.workflow import benchmark, capture


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    # A developer's enabled .env must not select a real encoder in unit checks.
    for key in HybridSettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)


def manifest(**overrides):
    return EmbeddingManifest.model_validate(
        {
            "model_id": "test-encoder-at-immutable-revision",
            "artifact_sha256": "sha256:" + "a" * 64,
            "dimensions": 2,
            "pooling": "mean",
            "max_tokens": 512,
            **overrides,
        }
    )


def settings(**overrides):
    return HybridSettings(
        search_hybrid_enabled=True,
        search_hybrid_embedding_url="http://encoder:8080/v1/embeddings",
        **overrides,
    )


def dataset():
    return Dataset.model_validate(
        {
            "schema_version": "1.0",
            "dataset_id": "hybrid-test",
            "version": "1",
            "description": "Synthetic embedding contract journey",
            "origin": "synthetic",
            "catalog_revision": "catalog-v1",
            "evaluation_time": "2026-12-10T00:00:00Z",
            "judgment_guideline_version": "1",
            "tenant_id": "tenant-a",
            "source_id": "source-a",
            "products": [
                {
                    "item_id": "red",
                    "title": "خودکار قرمز",
                    "attributes": {"color": "قرمز", "price_irr": "200"},
                },
                {
                    "item_id": "blue",
                    "title": "خودکار آبی",
                    "attributes": {"color": "آبی", "price_irr": "100"},
                },
            ],
            "queries": [
                {
                    "query_id": "q",
                    "text": "قلم قرمز",
                    "family_id": "f",
                    "split": "dev",
                    "slices": ["persian"],
                    "intent": "discovery",
                    "expected_outcome": "relevant",
                    "filters": {"color": "قرمز", "price_lt_irr": "300"},
                    "judgments": [
                        {
                            "item_id": "red",
                            "grade": 3,
                            "review_status": "reviewed",
                            "assessor": "fixture",
                        }
                    ],
                }
            ],
        }
    )


def payload(count=1, **overrides):
    return {
        "model": manifest().model_id,
        "data": [{"index": i, "embedding": [3.0, 4.0]} for i in range(count)],
        **overrides,
    }


def encoded(catalog=None):
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json=payload(len(body["input"])))

    with HTTPEncoder(settings(), manifest(), transport=httpx.MockTransport(handler)) as encoder:
        return capture(catalog or dataset(), encoder)


def test_default_off_is_inherited_by_application_settings_and_allocates_no_http_client():
    config = Settings(database_url="postgresql+psycopg://unused", auth_signing_key="s" * 32)
    assert config.search_hybrid_enabled is False
    assert config.search_hybrid_embedding_url is None
    with patch("search_platform.hybrid.encoder.httpx.Client") as client:
        with pytest.raises(EmbeddingFailure, match="HYBRID_DISABLED"):
            HTTPEncoder(config, manifest())
        client.assert_not_called()


def test_enable_and_disable_through_environment(monkeypatch):
    monkeypatch.setenv("SEARCH_HYBRID_ENABLED", "true")
    with pytest.raises(ValidationError):
        HybridSettings()
    monkeypatch.setenv("SEARCH_HYBRID_EMBEDDING_URL", "http://encoder:8080/v1/embeddings")
    assert HybridSettings().search_hybrid_enabled
    monkeypatch.setenv("SEARCH_HYBRID_ENABLED", "false")
    assert not HybridSettings().search_hybrid_enabled
    monkeypatch.setenv("SEARCH_HYBRID_EMBEDDING_URL", "")
    assert HybridSettings().search_hybrid_embedding_url is None


@pytest.mark.parametrize(
    "value",
    [
        "ftp://host/v1/embeddings",
        "http://user:secret@host/v1/embeddings",
        "http://host/v1/embeddings?token=secret",
        "http://host/v1/embeddings#fragment",
        "http://host:0/v1/embeddings",
        "http://host/wrong",
        "http://host:bad/v1/embeddings",
        "http://host/ v1/embeddings",
        "http:///v1/embeddings",
    ],
)
def test_invalid_embedding_urls_are_rejected(value):
    with pytest.raises(ValidationError):
        HybridSettings(search_hybrid_embedding_url=value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("search_hybrid_embedding_timeout_seconds", 0),
        ("search_hybrid_embedding_timeout_seconds", 31),
        ("search_hybrid_embedding_batch_size", 0),
        ("search_hybrid_embedding_batch_size", 65),
        ("search_hybrid_embedding_response_bytes", 1023),
        ("search_hybrid_embedding_response_bytes", 8388609),
    ],
)
def test_resource_settings_are_bounded(field, value):
    with pytest.raises(ValidationError):
        HybridSettings(**{field: value})


def test_embedding_space_identity_covers_all_model_and_preprocessing_choices():
    original = manifest()
    for changes in [
        {"model_id": "other"},
        {"artifact_sha256": "sha256:" + "b" * 64},
        {"dimensions": 3},
        {"pooling": "cls"},
        {"max_tokens": 256},
        {"query_prefix": ""},
        {"passage_prefix": "document: "},
    ]:
        assert manifest(**changes).space_id != original.space_id
    assert original.space_id == EmbeddingManifest.model_validate(original.model_dump()).space_id
    with pytest.raises(ValidationError):
        original.model_id = "mutable"
    with pytest.raises(ValidationError):
        manifest(unknown=True)


def test_recipe_ignores_inventory_prices_and_behavior_but_preserves_identity_text():
    catalog = dataset()
    product = catalog.products[0]
    product.attributes.update(model="A15s-128", sku="SKU-1", in_stock="true", sales="100")
    before = passage(product)
    product.attributes.update(price_irr="999", in_stock="false", sales="999")
    assert passage(product) == before
    assert "A15s-128" in before and "SKU-1" in before and "999" not in before
    product.title = "a" * 4096
    assert len(passage(product)) == 4096


def test_prepared_hashes_pin_scope_space_and_role_and_use_required_prefixes():
    catalog, profile = dataset(), manifest()
    entries = prepare(catalog, profile)
    assert entries["queries"][0][1] == "query: قلم قرمز"
    assert entries["products"][0][1].startswith("passage: خودکار قرمز")
    assert prepare(catalog, profile) == entries
    catalog.tenant_id = "other"
    assert prepare(catalog, profile)["queries"][0][2] != entries["queries"][0][2]
    catalog.tenant_id = "tenant-a"
    assert prepare(catalog, manifest(pooling="cls"))["queries"][0][2] != entries["queries"][0][2]


def test_http_request_normalizes_vectors_and_restores_input_order_without_retry():
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url == httpx.URL("http://encoder:8080/v1/embeddings")
        assert json.loads(request.content) == {
            "model": manifest().model_id,
            "input": ["query: a", "query: b"],
            "encoding_format": "float",
        }
        return httpx.Response(
            200,
            json=payload(
                data=[
                    {"index": 1, "embedding": [0, 2]},
                    {"index": 0, "embedding": [3, 4]},
                ]
            ),
        )

    with HTTPEncoder(settings(), manifest(), transport=httpx.MockTransport(handler)) as encoder:
        assert encoder.encode(["query: a", "query: b"]) == [[0.6, 0.8], [0.0, 1.0]]
    assert len(calls) == 1
    assert encoder.client.is_closed


@pytest.mark.parametrize(
    "bad",
    [
        {"model": "different"},
        {"data": []},
        {"data": None},
        {"data": [{"index": True, "embedding": [1, 0]}]},
        {"data": [{"index": -1, "embedding": [1, 0]}]},
        {"data": [{"index": 0, "embedding": [1]}]},
        {"data": [{"index": 0, "embedding": [0, 0]}]},
        {"data": [{"index": 0, "embedding": [True, 1]}]},
        {"data": [{"index": 0, "embedding": ["secret", 1]}]},
        {"data": [None]},
    ],
)
def test_bad_encoder_responses_are_rejected_without_leaking_inputs(bad):
    with HTTPEncoder(
        settings(),
        manifest(),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload(**bad))),
    ) as encoder:
        with pytest.raises(EmbeddingFailure) as error:
            encoder.encode(["query: private query"])
        assert "secret" not in str(error.value) and "private" not in str(error.value)


@pytest.mark.parametrize("status", [301, 307, 400, 429, 500])
def test_unavailable_encoder_and_redirects_do_not_retry_or_follow(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, headers={"Location": "http://untrusted/v1/embeddings"})

    with HTTPEncoder(settings(), manifest(), transport=httpx.MockTransport(handler)) as encoder:
        with pytest.raises(EmbeddingFailure, match="EMBEDDING_UNAVAILABLE"):
            encoder.encode(["query: a"])
    assert len(calls) == 1


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"model":"test-encoder-at-immutable-revision","data":[{"index":0,"embedding":[NaN,1]}]}',
    ],
)
def test_invalid_json_and_nonfinite_vectors_are_rejected(body):
    with HTTPEncoder(
        settings(),
        manifest(),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)),
    ) as encoder:
        with pytest.raises(EmbeddingFailure):
            encoder.encode(["query: a"])


def test_response_byte_limit_and_client_timeouts_are_redacted():
    def timeout(request):
        raise httpx.ReadTimeout("sensitive deployment hostname")

    for handler, expected in [
        (lambda request: httpx.Response(200, content=b"x" * 1025), "RESPONSE_TOO_LARGE"),
        (timeout, "UNAVAILABLE"),
    ]:
        with HTTPEncoder(
            settings(search_hybrid_embedding_response_bytes=1024),
            manifest(),
            transport=httpx.MockTransport(handler),
        ) as encoder:
            with pytest.raises(EmbeddingFailure, match=expected) as error:
                encoder.encode(["query: private"])
            assert "sensitive" not in str(error.value)


def test_input_limits_and_duplicate_response_indexes():
    with HTTPEncoder(
        settings(search_hybrid_embedding_batch_size=2),
        manifest(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=payload(
                    2,
                    data=[
                        {"index": 0, "embedding": [1, 0]},
                        {"index": 0, "embedding": [1, 0]},
                    ],
                ),
            )
        ),
    ) as encoder:
        for texts in [[], [" "], ["x" * 4225], ["a", "b", "c"]]:
            with pytest.raises(EmbeddingFailure, match="INPUT_INVALID"):
                encoder.encode(texts)
        with pytest.raises(EmbeddingFailure, match="RESPONSE_INVALID"):
            encoder.encode(["query: a", "query: b"])


def test_capture_batches_and_offline_benchmark_preserve_filters_and_score_with_existing_tool():
    catalog = dataset()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.extend(body["input"])
        # Deliberately make the wrong-color item the nearest neighbor.
        return httpx.Response(
            200,
            json=payload(
                data=[
                    {
                        "index": 0,
                        "embedding": [0, 1]
                        if "passage: خودکار قرمز" in body["input"][0]
                        else [1, 0],
                    }
                ]
            ),
        )

    with HTTPEncoder(
        settings(search_hybrid_embedding_batch_size=1),
        manifest(),
        transport=httpx.MockTransport(handler),
    ) as encoder:
        captured = capture(catalog, encoder)
    assert len(calls) == len(captured.batch_seconds) == 3
    run = benchmark(catalog, captured, run_id="offline-fixture")
    validate_run(catalog, run)
    assert run.queries[0].item_ids == ["red"]
    assert run.queries[0].exhausted
    assert evaluate(catalog, run)["queries"][0]["metrics"]["ndcg@10"] == 1.0
    catalog.queries[0].filters = {"price_lt_irr": "100"}
    empty = benchmark(catalog, encoded(catalog), run_id="empty-fixture")
    assert empty.queries[0].item_ids == []
    assert empty.queries[0].status == "ok"


@pytest.mark.parametrize(
    "change", ["context", "tenant", "source", "hash", "missing", "model", "text"]
)
def test_capture_reuse_rejects_mismatched_scope_models_inputs_and_incomplete_coverage(change):
    catalog, captured = dataset(), encoded()
    altered = captured.model_dump(mode="json")
    if change == "context":
        altered["context_sha256"] = "sha256:" + "0" * 64
    elif change in ("tenant", "source"):
        altered[change + "_id"] = "foreign"
    elif change == "hash":
        altered["queries"][0]["input_sha256"] = "sha256:" + "0" * 64
    elif change == "missing":
        altered["products"].pop()
    elif change == "model":
        altered["manifest"]["artifact_sha256"] = "sha256:" + "b" * 64
    else:
        catalog.queries[0].text = "changed"
    with pytest.raises(ValueError):
        benchmark(catalog, EmbeddingCapture.model_validate(altered), run_id="bad")


@pytest.mark.parametrize("vector", [[1.0], [0.0, 0.0], [3.0, 4.0], [float("inf"), 0.0]])
def test_invalid_capture_vectors_are_rejected(vector):
    altered = encoded().model_dump(mode="json")
    altered["products"][0]["vector"] = vector
    with pytest.raises(ValidationError):
        EmbeddingCapture.model_validate(altered)


def test_unsupported_and_invalid_filters_fail_before_inference():
    catalog = dataset()
    for filters in [{"seller_id": "unknown"}, {"price_lt_irr": "NaN"}, {"price_lt_irr": "-1"}]:
        catalog.queries[0].filters = filters
        with HTTPEncoder(
            settings(),
            manifest(),
            transport=httpx.MockTransport(
                lambda request: pytest.fail("must validate before inference")
            ),
        ) as encoder:
            with pytest.raises(ValueError):
                capture(catalog, encoder)


def test_ties_are_deterministic_and_unknown_attributes_never_broaden_filters():
    catalog = dataset()
    catalog.queries[0].filters = {}
    captured = encoded(catalog)
    assert benchmark(catalog, captured, run_id="ties").queries[0].item_ids == ["blue", "red"]
    catalog.queries[0].filters = {"size": "M"}
    assert benchmark(catalog, encoded(catalog), run_id="missing").queries[0].item_ids == []


def test_file_workflow_is_default_off_and_keeps_outputs_exclusive(tmp_path, capsys):
    source, profile, target = (
        tmp_path / name for name in ("dataset.json", "manifest.json", "output.json")
    )
    source.write_text(dataset().model_dump_json())
    profile.write_text(manifest().model_dump_json())
    args = ["capture", str(source), "--manifest", str(profile), "--output", str(target)]
    assert main(args) == 2 and not target.exists()
    assert "HYBRID_DISABLED" in capsys.readouterr().err
    captured = tmp_path / "capture.json"
    captured.write_text(encoded().model_dump_json())
    args = [
        "benchmark",
        str(source),
        str(captured),
        "--run-id",
        "file-fixture",
        "--output",
        str(target),
    ]
    assert main(args) == 0
    assert read(str(target), Run).queries[0].item_ids == ["red"]
    before = target.read_bytes()
    assert main(args) == 2 and target.read_bytes() == before


def test_starter_dataset_recipe_and_filters_are_supported():
    catalog = read("qualification/relevance/datasets/persian-commerce-v1.json", Dataset)
    run = benchmark(catalog, encoded(catalog), run_id="synthetic-contract-check-only")
    validate_run(catalog, run)
    assert len(run.queries) == 32


def test_subset_limits_are_enforced_before_inference():
    catalog = dataset()
    catalog.products = [copy.deepcopy(catalog.products[0])] * 10001
    with pytest.raises(ValueError, match="limited"):
        prepare(catalog, manifest())


def test_offline_reference_respects_depth_and_reports_unexhausted_catalog():
    catalog = dataset()
    catalog.queries[0].filters = {}
    for index in range(201):
        product = copy.deepcopy(catalog.products[0])
        product.item_id = f"item-{index:03d}"
        catalog.products.append(product)
    run = benchmark(catalog, encoded(catalog), run_id="depth-check")
    validate_run(catalog, run)
    assert len(run.queries[0].item_ids) == run.depth == 200
    assert not run.queries[0].exhausted


def test_cli_capture_uses_real_http_and_environment_then_benchmarks_without_encoder(tmp_path):
    """A synthetic HTTP encoder tests transport, never model quality."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append(self.path)
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps(payload(len(request["input"]))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    source, profile, target, ranked = (
        tmp_path / name for name in ("dataset.json", "manifest.json", "capture.json", "run.json")
    )
    source.write_text(dataset().model_dump_json())
    profile.write_text(manifest().model_dump_json())
    environment = {
        **os.environ,
        "PYTHONPATH": "src",
        "SEARCH_HYBRID_ENABLED": "true",
        "SEARCH_HYBRID_EMBEDDING_BATCH_SIZE": "1",
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    environment["SEARCH_HYBRID_EMBEDDING_URL"] = (
        f"http://127.0.0.1:{server.server_port}/v1/embeddings"
    )
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "search_platform.hybrid",
                "capture",
                str(source),
                "--manifest",
                str(profile),
                "--output",
                str(target),
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode == 0, result.stderr
        assert calls == ["/v1/embeddings"] * 3
        assert len(read(str(target), EmbeddingCapture).batch_seconds) == 3
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    # A stopped encoder and a disabled switch still permit file-only qualification.
    environment["SEARCH_HYBRID_ENABLED"] = "false"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "search_platform.hybrid",
            "benchmark",
            str(source),
            str(target),
            "--run-id",
            "transport-fixture",
            "--output",
            str(ranked),
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert read(str(ranked), Run).queries[0].item_ids == ["red"]
