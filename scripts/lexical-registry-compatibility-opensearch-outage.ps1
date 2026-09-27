$ErrorActionPreference = 'Stop'
$tenant = "lexical-compatibility-outage-$([guid]::NewGuid())"

function Check-Exit {
    if ($LASTEXITCODE -ne 0) { throw 'Container verification failed' }
}

try {
    docker compose up -d --build --wait
    Check-Exit
    docker compose --profile test build probe
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/lexical_registry_compatibility_opensearch_probe.py $tenant
    Check-Exit
}
finally {
    docker compose up -d --wait opensearch api worker indexer reconciler snapshot-applier
}
