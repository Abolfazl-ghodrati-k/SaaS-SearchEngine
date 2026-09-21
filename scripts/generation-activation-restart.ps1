$ErrorActionPreference = 'Stop'
$tenant = "activation-restart-$([guid]::NewGuid())"

try {
    docker compose up -d --build --wait
    docker compose --profile test build probe
    docker compose --profile test run --rm probe python tests/generation_activation_restart_probe.py before $tenant
    docker compose restart postgres api
    docker compose up -d --wait postgres api
    docker compose --profile test run --rm probe python tests/generation_activation_restart_probe.py after $tenant
}
finally {
    docker compose up -d worker indexer reconciler snapshot-applier api
}
