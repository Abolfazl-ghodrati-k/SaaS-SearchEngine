$ErrorActionPreference = 'Stop'
$tenant = 'visibility-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Visibility restart verification failed' } }
docker compose stop indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/visibility_restart_probe.py before $tenant
    Check-Exit
    docker compose restart postgres opensearch
    Check-Exit
    docker compose up -d --wait postgres opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/visibility_restart_probe.py after $tenant
    Check-Exit
    Write-Output "Visibility storage restart verified for $tenant"
} finally {
    docker compose up -d indexer
}
