"""Compare decoders on bounded real engine bodies without changing search code."""

import argparse
import hashlib
import json
import statistics
import time
from contextlib import closing

from common import ROOT, load_state, save, token
from pydantic_core import from_json
from sqlalchemy import text

from search_platform.configuration import compiled_index_construction
from search_platform.configuration.settings import Settings
from search_platform.contracts.profile_search import ProfileSearchRequest
from search_platform.infrastructure.database import build_engine
from search_platform.infrastructure.opensearch import OpenSearch
from search_platform.search.candidates import CandidatePages, freeze_time
from search_platform.search.profile import _same_json, compile_query
from search_platform.tenancy.authentication import authenticated_transaction, verify_bearer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--repeats", type=int, default=15)
    args = parser.parse_args()
    assert args.repeats > 0
    output = f"candidate-codec-{args.label}.json"
    assert not (ROOT / output).exists()
    settings = Settings()
    engine, adapter = build_engine(settings), OpenSearch(settings)
    customer = load_state()["customers"][0]
    claims = verify_bearer("Bearer " + token(customer), settings)
    packets = []
    original = adapter.request

    def capture(method, path, **kwargs):
        response = original(method, path, **kwargs)
        if method == "POST" and path == "/_search" and response.status_code == 200:
            packets.append(response.content)
        return response

    adapter.request = capture
    try:
        with authenticated_transaction(engine, claims, compact=True) as (c, _):
            generation = (
                c.execute(
                    text(
                        "SELECT * FROM platform.search_generation WHERE tenant_id=:tenant AND state='active'"
                    ),
                    {"tenant": customer["tenant"]},
                )
                .mappings()
                .one()
            )
            compiled_index_construction._verify_plan_binding(c, generation)
            artifact = compiled_index_construction._load_artifact(c, generation)
            body, size, _ = compile_query(
                artifact, ProfileSearchRequest(q="کالای", size=50), customer["tenant"]
            )
            now = c.execute(text("SELECT clock_timestamp()")).scalar_one()
            pages = CandidatePages(
                adapter,
                generation["physical_index"],
                freeze_time(body, now.isoformat()),
                customer["tenant"],
                settings,
                size,
                rich=True,
            )
            candidates = 0
            with closing(iter(pages)) as batches:
                for hits in batches:
                    candidates += len(hits)
                    pages.observe(len(hits), len(hits))
        equivalence = []
        for packet in packets:
            same = _same_json(json.loads(packet), from_json(packet, allow_inf_nan=False))
            equivalence.append(same)
        # Finite decimal parsing must preserve deterministic score/sort values,
        # including their exact float bits. A decoder mismatch disqualifies it.
        probes = [
            b"[0,-0.0,1.0,1.2345678901234567,2.2250738585072014e-308,1.7976931348623157e308]",
            b"[9223372036854775807,9007199254740993,123456789012345678901234567890]",
            json.dumps(
                ["فارسی", "ی\\nک", "\u200c", True, False, None], ensure_ascii=False
            ).encode(),
        ]
        precision = [_same_json(json.loads(p), from_json(p, allow_inf_nan=False)) for p in probes]
        samples = {"standard": [], "candidate": []}
        decoders = {
            "standard": json.loads,
            "candidate": lambda p: from_json(p, allow_inf_nan=False),
        }
        for repeat in range(args.repeats):
            for name in list(decoders) if repeat % 2 == 0 else list(reversed(decoders)):
                began = time.perf_counter()
                for packet in packets:
                    value = decoders[name](packet)
                    assert isinstance(value, dict)
                samples[name].append((time.perf_counter() - began) * 1000)
        report = {
            "scope": "codec-only microbenchmark on captured bounded engine bodies; excludes HTTP, proofs, aggregation and cursor work; normal generation workers active",
            "tenant": customer["tenant"],
            "generation_id": str(generation["generation_id"]),
            "candidate_count": candidates,
            "packets": [
                {
                    "bytes": len(p),
                    "sha256": hashlib.sha256(p).hexdigest(),
                    "typed_value_equivalent": same,
                }
                for p, same in zip(packets, equivalence, strict=True)
            ],
            "precision_probes_equivalent": precision,
            "eligible_for_further_qualification": all(equivalence) and all(precision),
            "samples_ms": samples,
            "median_ms": {k: statistics.median(v) for k, v in samples.items()},
        }
        save(output, report)
        print({k: v for k, v in report.items() if k not in ("packets", "samples_ms")}, flush=True)
    finally:
        adapter.close()
        engine.dispose()


if __name__ == "__main__":
    main()
