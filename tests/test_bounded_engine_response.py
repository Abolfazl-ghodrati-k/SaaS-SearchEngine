"""Abort an oversized engine body while reading, before JSON allocation."""

import httpx
import pytest

from search_platform.infrastructure.opensearch import EngineFailure, OpenSearch


class Chunks(httpx.SyncByteStream):
    def __init__(self):
        self.read = 0
        self.closed = False

    def __iter__(self):
        for _ in range(100):
            self.read += 1
            yield b"x" * 65536

    def close(self):
        self.closed = True


def test_streaming_response_limit_closes_connection_without_reading_remainder():
    chunks = Chunks()
    adapter = object.__new__(OpenSearch)
    adapter.client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=chunks))
    )
    try:
        with pytest.raises(EngineFailure) as failure:
            adapter.request("GET", "https://engine/search", max_response_bytes=131072)
        assert failure.value.code == "ENGINE_RESPONSE_BYTE_LIMIT"
        assert chunks.read == 3 and chunks.closed
    finally:
        adapter.close()
