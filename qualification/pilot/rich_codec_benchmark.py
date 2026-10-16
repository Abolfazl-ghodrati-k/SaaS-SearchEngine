"""Candidate rich-digest codec: byte equivalence before timing; no app changes."""

import argparse
import hashlib
import json
import statistics
import time

from common import ROOT, admin_engine, load_state, save
from pydantic_core import to_json
from sqlalchemy import text

from search_platform.indexing.document import canonical_json, catalog_index_fields


class StandardEncodingNeeded(Exception):
    pass


def ordered(value):
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise StandardEncodingNeeded
        return {key: ordered(value[key]) for key in sorted(value)}
    if type(value) is list:
        return [ordered(v) for v in value]
    if type(value) in (str, int, bool, type(None)):
        return value
    # Floats retain the existing Python canonical exponent/negative-zero form.
    # Unsupported objects also retain the existing encoder's rejection behavior.
    raise StandardEncodingNeeded


def candidate(value):
    try:
        return to_json(ordered(value))
    except StandardEncodingNeeded:
        return canonical_json(value).encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    output = f"rich-codec-{args.label}.json"
    assert not (ROOT / output).exists()
    report = {
        "scope": "Encoding/hash microbenchmark, admin-read owned catalogs; excludes all public search/proof costs. No production codec changed.",
        "tenants": [],
        "completed": False,
    }
    engine = admin_engine()
    try:
        for customer in load_state()["customers"]:
            with engine.connect() as connection:
                rows = (
                    connection.execute(
                        text("""SELECT c.item_id,c.source_id,m.document->'catalog' AS catalog
                      FROM platform.canonical_item c JOIN platform.item_materialization m
                      USING(placement_bucket,tenant_id,item_id)
                      WHERE c.tenant_id=:tenant AND c.source_id=:source AND c.lifecycle='active'
                        AND c.incarnation=m.incarnation AND c.head_revision=m.source_head_revision
                      ORDER BY c.item_id COLLATE "C"
                      """),
                        {"tenant": customer["tenant"], "source": customer["source"]},
                    )
                    .mappings()
                    .all()
                )
            assert len(rows) == args.count
            values = [
                catalog_index_fields(
                    row["catalog"],
                    customer["tenant"],
                    row["item_id"],
                    row["source_id"],
                    "catalog-index-v2",
                )
                for row in rows
            ]
            for value in values:
                assert candidate(value) == canonical_json(value).encode()
            # Controlled uncommon strings and floating values test exact fallback.
            for value in (
                {"keys": {"\u2028": "\u2029", "کالا": '😀\n\t\b\\"/'}, "n": 2**80},
                {"numbers": [0.0, -0.0, 1e-6, 1e-7, 1e20, 1.234567891234567e22]},
                {"controls": "".join(map(chr, range(32))) + chr(127)},
            ):
                assert candidate(value) == canonical_json(value).encode()
            timings = {"standard": [], "candidate": []}
            baseline = None
            for repeat in range(args.repeats):
                order = ("standard", "candidate") if repeat % 2 == 0 else ("candidate", "standard")
                for name in order:
                    began = time.perf_counter()
                    hashes = [
                        hashlib.sha256(
                            candidate(value)
                            if name == "candidate"
                            else canonical_json(value).encode()
                        ).hexdigest()
                        for value in values
                    ]
                    timings[name].append((time.perf_counter() - began) * 1000)
                    baseline = baseline or hashes
                    assert hashes == baseline
            report["tenants"].append(
                {
                    "tenant": customer["tenant"],
                    "byte_equivalent_rows": len(values),
                    "timings_ms": timings,
                    "median_ms": {
                        name: statistics.median(samples) for name, samples in timings.items()
                    },
                }
            )
            save(output, report)
        report["completed"] = True
        save(output, report)
        print(json.dumps(report), flush=True)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
