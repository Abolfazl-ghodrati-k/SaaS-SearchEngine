#!/usr/bin/env bash
set -euo pipefail
ROOT="${OS_RUNTIME_ROOT:-/home/ghodratiabolfazl/.cache/task09-runtime}"
if [[ -f "$ROOT/opensearch.pid" ]]; then
  PID=$(cat "$ROOT/opensearch.pid")
  kill "$PID" 2>/dev/null || true
  for _ in $(seq 1 30); do kill -0 "$PID" 2>/dev/null || break; sleep 1; done
  kill -9 "$PID" 2>/dev/null || true
  rm -f "$ROOT/opensearch.pid"
fi
