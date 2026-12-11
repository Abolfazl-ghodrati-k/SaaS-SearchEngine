"""Bounded synchronous client for an operator-owned embedding service.

Used by offline capture and the product worker; never run on an API event loop.
"""

import json
import math
from time import perf_counter
from types import TracebackType
from typing import Self

import httpx

from search_platform.configuration.hybrid import HybridSettings
from search_platform.hybrid.contracts import EmbeddingManifest


class EmbeddingFailure(ValueError):
    """Redacted failure; callers must retain lexical availability."""


class HTTPEncoder:
    def __init__(
        self,
        settings: HybridSettings,
        manifest: EmbeddingManifest,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        # Check before allocating an HTTP client or touching an endpoint.
        if not settings.search_hybrid_enabled:
            raise EmbeddingFailure("HYBRID_DISABLED")
        if settings.search_hybrid_embedding_url is None:
            raise EmbeddingFailure("EMBEDDING_NOT_CONFIGURED")
        self.url = settings.search_hybrid_embedding_url
        self.manifest = manifest
        self.batch_size = settings.search_hybrid_embedding_batch_size
        self.response_bytes = settings.search_hybrid_embedding_response_bytes
        self.client = httpx.Client(
            timeout=settings.search_hybrid_embedding_timeout_seconds,
            headers={"Accept-Encoding": "identity"},
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.client.close()

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not 1 <= len(texts) <= self.batch_size or any(
            not text.strip() or len(text) > 4224 for text in texts
        ):
            raise EmbeddingFailure("EMBEDDING_INPUT_INVALID")
        try:
            with self.client.stream(
                "POST",
                self.url,
                json={"model": self.manifest.model_id, "input": texts, "encoding_format": "float"},
            ) as response:
                if response.status_code != 200:
                    raise EmbeddingFailure("EMBEDDING_UNAVAILABLE")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID")
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if len(body) + len(chunk) > self.response_bytes:
                        raise EmbeddingFailure("EMBEDDING_RESPONSE_TOO_LARGE")
                    body.extend(chunk)
            payload = json.loads(body)
            if not isinstance(payload, dict) or payload.get("model") != self.manifest.model_id:
                raise EmbeddingFailure("EMBEDDING_MODEL_MISMATCH")
            rows = payload.get("data")
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID")
            vectors: dict[int, list[float]] = {}
            for row in rows:
                if not isinstance(row, dict):
                    raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID")
                index, values = row.get("index"), row.get("embedding")
                if (
                    type(index) is not int
                    or index in vectors
                    or not 0 <= index < len(texts)
                    or not isinstance(values, list)
                    or len(values) != self.manifest.dimensions
                    or any(type(v) not in (float, int) or not math.isfinite(v) for v in values)
                ):
                    raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID")
                norm = math.hypot(*values)
                if not math.isfinite(norm) or norm == 0:
                    raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID")
                vectors[index] = [v / norm for v in values]
            return [vectors[index] for index in range(len(texts))]
        except (httpx.HTTPError, ValueError, OverflowError) as exc:
            if isinstance(exc, EmbeddingFailure):
                raise
            raise EmbeddingFailure("EMBEDDING_UNAVAILABLE") from None


def encode_batches(
    encoder: HTTPEncoder, entries: list[tuple[str, str, str]], timings: list[float]
) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for start in range(0, len(entries), encoder.batch_size):
        batch = entries[start : start + encoder.batch_size]
        began = perf_counter()
        vectors = encoder.encode([text for _, text, _ in batch])
        timings.append(perf_counter() - began)
        result.extend(
            {"id": identity, "input_sha256": fingerprint, "vector": vector}
            for (identity, _, fingerprint), vector in zip(batch, vectors, strict=True)
        )
    return result
