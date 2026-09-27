$ErrorActionPreference = 'Stop'
$probeTenant = "serving-baseline-outage-$([guid]::NewGuid())"
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Serving baseline qualification failed' } }
try {
    docker compose up -d --build --wait
    Check-Exit
    docker compose --profile test build probe
    Check-Exit
    docker compose stop worker indexer reconciler snapshot-applier
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py prepare $probeTenant
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py offline $probeTenant
    Check-Exit
}
finally {
    docker compose up -d --wait postgres opensearch api worker indexer reconciler snapshot-applier
    Check-Exit
}
