"""Read worker heartbeats without importing application workers or dependencies."""

import sys
import time
from pathlib import Path

HEARTBEATS = {
    "projection": ("/tmp/search-worker-heartbeat", 15),
    "indexing": ("/tmp/search-indexer-heartbeat", 60),
    "reconciliation": ("/tmp/search-reconciler-heartbeat", 60),
    "snapshot": ("/tmp/snapshot-apply-worker-heartbeat", 15),
    "ingestion": ("/tmp/search-ingestion-heartbeat", 30),
    "automatic": ("/tmp/search-automatic-index-heartbeat", 60),
}


def healthy(role: str) -> bool:
    name, seconds = HEARTBEATS[role]
    try:
        return time.time() - Path(name).stat().st_mtime <= seconds
    except OSError:
        return False


if __name__ == "__main__":
    raise SystemExit(
        0 if len(sys.argv) == 2 and sys.argv[1] in HEARTBEATS and healthy(sys.argv[1]) else 1
    )
