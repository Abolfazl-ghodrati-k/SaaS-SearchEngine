"""Real OTLP wire export, cross-stage receipt correlation and failure privacy."""

import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from sqlalchemy import text
from test_acceptance import body
from test_acceptance import setup as setup
from test_projection import projection as projection

from search_platform.configuration.settings import Settings
from search_platform.infrastructure.tracing import configure, using, workflow
from search_platform.projection.store import claim_work
from search_platform.projection.worker import process_claim


@contextmanager
def collector(*, fail=False, expected_token=None):
    batches = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/v1/traces"
            if expected_token is not None:
                assert self.headers["Authorization"] == "Bearer " + expected_token
            assert self.headers["Content-Type"] == "application/x-protobuf"
            size = int(self.headers["Content-Length"])
            assert 0 < size <= 262144
            batch = ExportTraceServiceRequest()
            batch.ParseFromString(self.rfile.read(size))
            batches.append(batch)
            self.send_response(503 if fail else 200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.end_headers()
            if fail:
                self.wfile.write(b"sensitive exporter body")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1/traces", batches
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def spans(batches):
    return [
        span
        for batch in batches
        for resource in batch.resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]


def attrs(span):
    return {a.key: a.value.string_value or a.value.int_value for a in span.attributes}


def test_actual_http_database_and_projection_export_correlate_receipt(projection, monkeypatch):
    f = projection
    export_token = "collector-token-private-" + "x" * 32
    with collector(expected_token=export_token) as (endpoint, batches):
        runtime = configure(
            Settings(
                telemetry_endpoint=endpoint,
                telemetry_export_token=export_token,
                telemetry_sample_ratio=1,
            ),
            "test-api",
        )
        assert runtime is not None
        monkeypatch.setattr(f["client"].app.state, "trace_runtime", runtime)
        parent_trace = "0123456789abcdef0123456789abcdef"
        sensitive = "private payload never export"
        response = f["client"].post(
            "/v1/canonical/mutations",
            json=body(payload={"title": sensitive}),
            headers={
                "Authorization": "Bearer " + f["tokens"][0],
                "traceparent": "00-" + parent_trace + "-0123456789abcdef-01",
            },
        )
        assert response.status_code == 202, response.text
        receipt = response.json()["receipt_id"]
        with using(runtime):
            claim = claim_work(f["worker"], f["tenants"][0], "trace-export-test")
            assert claim is not None
            assert process_claim(f["worker"], claim, f["worker_settings"])
        assert runtime.provider.force_flush(timeout_millis=5000)
        values = spans(batches)
        http = next(s for s in values if s.name == "http.request")
        projected = next(s for s in values if s.name == "projection.process")
        assert http.trace_id.hex() == parent_trace
        assert attrs(http)["workflow.receipt_id"] == receipt
        assert attrs(projected)["workflow.receipt_id"] == receipt
        assert any(s.name == "db.query" and s.parent_span_id == http.span_id for s in values)
        wire = b"".join(b.SerializeToString() for b in batches)
        assert sensitive.encode() not in wire and f["tokens"][0].encode() not in wire
        assert export_token.encode() not in wire
        assert b"db.statement" not in wire
        runtime.close()


def test_zero_normal_sampling_retains_error_without_exception_message(setup):
    with collector() as (endpoint, batches):
        runtime = configure(
            Settings(telemetry_endpoint=endpoint, telemetry_sample_ratio=0), "test-worker"
        )
        assert runtime is not None

        @workflow("test.processing")
        def execute(succeed):
            if not succeed:
                raise RuntimeError("sensitive credential and body")
            return True

        with using(runtime):
            assert execute(True)
            with pytest.raises(RuntimeError):
                execute(False)
            # A real SQL error must retain only the operation and status.
            with pytest.raises(Exception), setup["runtime"].connect() as connection:
                connection.execute(text("SELECT secret_nonexistent_column"))
        assert runtime.provider.force_flush(timeout_millis=5000)
        values = spans(batches)
        assert len(values) == 2
        assert all(s.status.code == 2 for s in values)
        wire = b"".join(b.SerializeToString() for b in batches)
        assert b"sensitive" not in wire and b"secret_nonexistent_column" not in wire
        runtime.close()


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://collector/v1/traces",
        "https://user:secret@collector/v1/traces",
        "https://collector/v1/traces?token=secret",
        "https://collector/wrong",
    ],
)
def test_collector_configuration_rejects_embedded_credentials_and_wrong_protocol(endpoint):
    with pytest.raises(ValueError):
        Settings(telemetry_endpoint=endpoint)


def test_export_outage_preserves_canonical_acceptance_and_redacts_backend_body(
    setup, monkeypatch, caplog
):
    f = setup
    with collector(fail=True) as (endpoint, batches):
        runtime = configure(
            Settings(telemetry_endpoint=endpoint, telemetry_sample_ratio=1), "test-api"
        )
        assert runtime is not None
        monkeypatch.setattr(f["client"].app.state, "trace_runtime", runtime)
        response = f["client"].post(
            "/v1/canonical/mutations",
            json=body(),
            headers={"Authorization": "Bearer " + f["tokens"][0]},
        )
        assert response.status_code == 202, response.text
        assert runtime.provider.force_flush(timeout_millis=5000)
        assert batches
        assert "sensitive exporter body" not in caplog.text
        assert f["tokens"][0] not in caplog.text
        runtime.close()


@pytest.mark.parametrize("suffix", ["\n", "\r", "\x00", "é"])
def test_export_token_rejects_invalid_header_bytes_without_echoing_secret(suffix):
    secret = "private-export-credential-" + "x" * 32 + suffix
    with pytest.raises(ValueError) as rejected:
        Settings(telemetry_export_token=secret)
    assert "private-export-credential" not in str(rejected.value)
