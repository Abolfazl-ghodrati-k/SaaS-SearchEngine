"""Regression coverage for the paid-search benchmark's arrival scheduler."""

import asyncio
from pathlib import Path

import httpx


def test_window_offers_every_arrival_past_48_concurrent_requests_and_errors(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from qualification.relevance.load_public_pilot import MIX, Probe, window

    async def exercise():
        active = 0
        peak = 0
        received = 0
        first_batch = asyncio.Event()

        async def reject(request):
            nonlocal active, peak, received
            assert request.url.path == "/v2/search"
            active += 1
            received += 1
            peak = max(peak, active)
            try:
                if received == 50:
                    first_batch.set()
                await asyncio.wait_for(first_batch.wait(), timeout=5)
                return httpx.Response(503, json={"error": {"code": "SEARCH_BUSY"}})
            finally:
                active -= 1

        workload = {
            kind: [Probe(kind, {"q": "test", "size": 20, "facet_groups": []})] for kind in MIX
        }
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:40000",
            transport=httpx.MockTransport(reject),
        ) as client:
            report, records = await window(
                client, [("local-token", "fixture-generation")], workload, set(), 50, 2, 0
            )

        assert peak >= 50
        assert report["peak_pending_journeys"] >= peak
        assert received == report["offered"] == report["planned"] == 100
        assert report["errors"] == {"http_error": 100}
        assert report["statuses"] == {"503": 100}
        assert [record["slot"] for record in records] == list(range(100))

    asyncio.run(exercise())
