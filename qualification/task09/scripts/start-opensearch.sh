#!/usr/bin/env bash
set -euo pipefail
VERSION=3.8.0
ROOT="${OS_RUNTIME_ROOT:-/home/ghodratiabolfazl/.cache/task09-runtime}"
ARCHIVE="$ROOT/opensearch-$VERSION-linux-x64.tar.gz"
INSTALL="$ROOT/opensearch-$VERSION"
URL="https://artifacts.opensearch.org/releases/bundle/opensearch/$VERSION/opensearch-$VERSION-linux-x64.tar.gz"
mkdir -p "$ROOT"
if [[ ! -f "$ARCHIVE" ]]; then curl -fL --retry 6 --retry-all-errors --connect-timeout 20 -o "$ARCHIVE.part" "$URL" && mv "$ARCHIVE.part" "$ARCHIVE"; fi
if [[ ! -x "$INSTALL/bin/opensearch" ]]; then tar -xzf "$ARCHIVE" -C "$ROOT"; fi
if [[ -f "$ROOT/opensearch.pid" ]] && kill -0 "$(cat "$ROOT/opensearch.pid")" 2>/dev/null; then echo "already running"; exit 0; fi
export OPENSEARCH_JAVA_OPTS="${OS_HEAP:--Xms4g -Xmx4g}"
export DISABLE_SECURITY_PLUGIN=true
export OPENSEARCH_PATH_CONF="$INSTALL/config"
cat > "$ROOT/task09.yml" <<EOF
cluster.name: task09-disposable
node.name: task09-node-1
path.data: $ROOT/data
path.logs: $ROOT/logs
network.host: 0.0.0.0
http.port: 9200
discovery.type: single-node
plugins.security.disabled: true
bootstrap.memory_lock: false
action.destructive_requires_name: true
EOF
rm -rf "$ROOT/data" "$ROOT/logs"
mkdir -p "$ROOT/data" "$ROOT/logs"
nohup "$INSTALL/bin/opensearch" -Epath.data="$ROOT/data" -Epath.logs="$ROOT/logs" -Epath.repo="$ROOT/snapshots" -Ehttp.port=9200 -Enetwork.host=0.0.0.0 -Ediscovery.type=single-node -Eplugins.security.disabled=true -Ecluster.name=task09-disposable -Enode.name=task09-node-1 > "$ROOT/stdout.log" 2>&1 &
echo $! > "$ROOT/opensearch.pid"
for _ in $(seq 1 120); do
  if curl -fsS http://127.0.0.1:9200/_cluster/health >/dev/null; then curl -fsS http://127.0.0.1:9200/; exit 0; fi
  sleep 2
done
tail -100 "$ROOT/stdout.log"
exit 1
