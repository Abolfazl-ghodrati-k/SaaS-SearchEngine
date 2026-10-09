"""Render a regional candidate with explicit image and network admission inputs.

Output is a reviewable manifest, never applied automatically. No secrets are read.
"""

import argparse
import ipaddress
import re
from pathlib import Path

import yaml


def render(image, postgres_cidrs, engine_cidrs, namespace="search-platform", *, trace_cidrs=None):
    if not re.fullmatch(r"[A-Za-z0-9./:_-]+@sha256:[a-f0-9]{64}", image):
        raise ValueError("Immutable image digest required")
    if not postgres_cidrs or not engine_cidrs:
        raise ValueError("Explicit approved private endpoint CIDRs required")
    root = Path(__file__).parent
    documents = []
    for filename in ("workers.yaml", "network.yaml", "api.yaml", "roles.yaml", "migration.yaml"):
        documents.extend(yaml.safe_load_all((root / filename).read_text()))
    for document in documents:
        if document["kind"] == "Namespace":
            document["metadata"]["name"] = namespace
        else:
            document["metadata"]["namespace"] = namespace
        spec = document.get("spec", {}).get("template", {}).get("spec", {})
        for container in spec.get("containers", []):
            container["image"] = image
    endpoints = [
        (
            "postgres-egress",
            postgres_cidrs,
            5432,
            [
                "search-api",
                "search-ingestion-api",
                "search-control-api",
                "search-projection",
                "search-indexer",
                "search-reconciler",
                "search-ingestion",
                "search-migrate",
            ],
        ),
        (
            "engine-egress",
            engine_cidrs,
            9200,
            ["search-api", "search-control-api", "search-indexer", "search-reconciler"],
        ),
    ]
    if trace_cidrs:
        endpoints.append(
            (
                "trace-egress",
                trace_cidrs,
                4318,
                [
                    "search-api",
                    "search-ingestion-api",
                    "search-control-api",
                    "search-projection",
                    "search-indexer",
                    "search-reconciler",
                    "search-ingestion",
                ],
            )
        )
    for name, cidrs, port, apps in endpoints:
        destinations = []
        for cidr in cidrs:
            network = ipaddress.ip_network(cidr, strict=True)
            if (
                not network.is_private
                or network.is_unspecified
                or network.prefixlen == 0
                or network.is_loopback
                or network.is_link_local
                or network.is_multicast
                or network.is_reserved
            ):
                raise ValueError("Only explicit private endpoint CIDRs are admitted")
            destinations.append({"ipBlock": {"cidr": str(network)}})
        documents.append(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {"name": name, "namespace": namespace},
                "spec": {
                    "podSelector": {
                        "matchExpressions": [{"key": "app", "operator": "In", "values": apps}]
                    },
                    "policyTypes": ["Egress"],
                    "egress": [{"to": destinations, "ports": [{"protocol": "TCP", "port": port}]}],
                },
            }
        )
    return documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--postgres-cidr", action="append", required=True)
    parser.add_argument("--engine-cidr", action="append", required=True)
    parser.add_argument("--trace-cidr", action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(
        yaml.safe_dump_all(
            render(args.image, args.postgres_cidr, args.engine_cidr, trace_cidrs=args.trace_cidr),
            sort_keys=False,
        )
    )


if __name__ == "__main__":
    main()
